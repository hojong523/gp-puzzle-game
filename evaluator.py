"""
evaluator.py
- OpenAI Structured Outputs 기반 LLM 공간 평가
- Coordinate Injection: LLM이 선택한 regionId에 대응하는 Unity centroid 좌표를 서버에서 주입
- TargetZone 경계 검증 (XZ 평면)
- Unity ScenePayload(SpatialContext + ObjectSemantic[] + Region[])를 Pydantic으로 검증하고 LLM 프롬프트에 반영
"""
import asyncio
import contextvars
import datetime
import hashlib
import json
import math
import os
import re
import time

from dotenv import load_dotenv
from openai import AsyncOpenAI

from collections import Counter

import ontology

from schemas import (
    LLMPlacementEvaluation,
    LLMPlacementEvaluationCandidateNoDistance,
    LLMPlacementEvaluationLegacy,
    LLMPlacementEvaluationNoCandidate,
    LLMPlacementEvaluationNoDistance,
    LLMObjectJudgment,
    LLMContextJudgment,
    LLMAffordanceJudgment,
    LLMContextFitJudgment,
    LLMContextFitOnly,
    LLMContextFitWork,
    LLMWorkAreaOnly,
    ObjectContextFitJudgment,
    AiJudgmentDto,
    ObjectClearanceJudgment,
    LLMPlacementEvaluationPlainCandidates,
    LLMPlacementEvaluationPlainCandidatesNoDistance,
    JudgedCandidateEvaluation,
    ObjectSemanticDto,
    ScenePayload,
    SceneObjectDto,
    StageEvaluationResult,
    StageMetrics,
    Vector3Dto,
)

load_dotenv()

MODEL_NAME = "gpt-4o-mini"          # 기본 모델 (현재 프로젝트 기술 스택)
TEMPERATURE = 0.0                   # 기본 temperature (LLM 샘플링). 0.2 대비 판단 흔들림이 적었다 (Stage 3: 4/6 -> 1/6)

# 규칙 기반 baseline 평가식의 상수. main.py의 폴백 평가식(150.0, 0.5)과 같은 값이며,
# LLM 프롬프트에는 사용하지 않고 진단 로그(참고 지표)에서 LLM 판단과 비교하는 용도로만 쓴다.
CENTER_SCORE_PER_M = 150.0      # (이전 근접도 식) max(0, 100 - 거리(m) * 150). 현재는 proximity_score() 사용
# 근접도 점수 (proximity_score): 목표 구역을 기준으로 한 기하 점수
#   구역 안 : 100(구역 중심) ~ PROXIMITY_INSIDE_MIN(구역 모서리)
#   구역 밖 : PROXIMITY_OUTSIDE_MAX(구역 경계 바로 밖) ~ 0(경계에서 PROXIMITY_OUTSIDE_RANGE_M 이상)
#   구역 밖 값은 이전 식(100 - 거리 * 150)과 거의 같게 맞췄다. 구역 안 대표점이 중심에서 0.1~0.2m 떨어져
#   있어도 90점 이상이 되므로, 안전 점수가 충분히 높으면 3성(총점 85 이상)에 도달할 수 있다.
PROXIMITY_INSIDE_MIN = 90.0
PROXIMITY_OUTSIDE_MAX = 30.0      # 구역 밖은 낮게: 구역을 벗어날 때 '구역에 붙은 자리'보다 실제로 안전한 자리가 이기도록
PROXIMITY_OUTSIDE_RANGE_M = 0.5

# 총점 가중치 (프롬프트로 LLM에 주는 총점 공식, 진단 baseline, 규칙 기반 대체 평가에 공통)
#   현재 방식(후보 채점 + 서버 근접도): 근접도 0.3 + 안전 0.7  -> 위험물을 구역에서 떼어 놓아야 높은 점수
#   이전 방식(변형으로 재현할 때): 근접도 0.4 + 안전 0.6
SCORE_WEIGHTS = (0.3, 0.7)
LEGACY_SCORE_WEIGHTS = (0.4, 0.6)
SAFETY_FULL_DISTANCE_M = 0.5    # baseline: obstacleSafetyScore = min(100, 가장 가까운 객체 거리(m) / 0.5 * 100)


# -------------------------------------------------------------
# 연구용 ablation 스위치 (LLM 입력 조건 비교용)
#   환경변수 PLACEMENT_ABLATION=semantic,context  (쉼표 구분, 비우면 전체 입력)
#   semantic: ObjectSemantic(목표 물체/주변 객체 속성, objectType)을 LLM 입력에서 제외
#   context : SpatialContext(공간 유형/활동)를 LLM 입력에서 제외
#   좌표, Region, 거리 등 기하 정보와 좌표 주입 흐름은 영향을 받지 않는다.
# -------------------------------------------------------------
ABLATION_KEYS = frozenset({"semantic", "context"})


def _ablation_tokens() -> set:
    raw = os.getenv("PLACEMENT_ABLATION", "")
    return {t.strip().lower() for t in raw.replace(" ", ",").split(",") if t.strip()}


def active_ablations() -> frozenset:
    return frozenset(_ablation_tokens() & ABLATION_KEYS)


def describe_ablation(ablation=None) -> str:
    unknown = sorted(_ablation_tokens() - ABLATION_KEYS) if ablation is None else []
    ablation = active_ablations() if ablation is None else ablation
    text = f"semantic={'off' if 'semantic' in ablation else 'on'}, context={'off' if 'context' in ablation else 'on'}"
    return text + (f" (알 수 없는 값 무시: {', '.join(unknown)})" if unknown else "")


# -------------------------------------------------------------
# 프롬프트 변형 스위치 (연구용 실험. 기본값은 변형 없음 = 기존 프롬프트 그대로)
#   환경변수 PLACEMENT_PROMPT_VARIANT=no-electronic-rule,attribute-line  (쉼표 구분)
#   no-electronic-rule: "전자기기와 거리가 멀수록 안전" 규칙 문장과 전자기기 판별 문장을 제거한다.
#                       (객체 유형에 대한 지식을 프롬프트로 주지 않고, 제공된 데이터로만 판단하게 한다)
#   attribute-line    : 이유 형식에 '속성·맥락 근거' 행을 추가한다.
#                       (제공된 속성/공간 맥락에 근거한 위험 판단을 이유에 쓰도록 요청한다)
#   no-risk-step      : riskAssessment(선택 전 객체별 위험 평가) 단계를 끄고 이전 응답 스키마/프롬프트를 사용한다.
#                       (기본값은 riskAssessment 사용. 이전 조건과 비교하기 위한 스위치)
#   ablation(semantic/context)과 독립적으로 조합할 수 있다.
# -------------------------------------------------------------
#   no-distance-step  : distanceAssessment(선택 후 점수 전 거리의 정성적 판단) 단계를 끄고 riskAssessment만 사용한다.
#                       (no-risk-step이면 이 단계도 함께 없다)
#   no-relative-distance: 거리 항목에 붙는 상대 거리(지지면 긴 변 대비 비율, 목표 물체 폭 대비 배수)를 제거한다.
#                       (기본값은 크기 데이터가 있을 때 제공. 이전 조건과 비교하기 위한 스위치)
#   no-scale-note     : 지지면 위에서만 배치된다는 안내와 지지면 위 최대 거리(대각선) 문장을 제거한다.
#   no-candidate-scoring: 모든 후보를 채점한 뒤 최고점을 선정하는 단계를 끄고 이전 선정 방식(종합 판단으로 한 곳 선정)을 쓴다.
#                       (기본값은 후보 채점 사용. no-risk-step이면 이 단계도 함께 없다)
#   no-candidate-judgment: 후보 채점에서 핵심 객체·거리 단계를 먼저 쓰는 판단을 빼고 점수만 쓴다 (이전 형식).
#   llm-selection     : LLM 채점 최고점을 서버가 집행하지 않고 LLM이 고른 후보를 그대로 쓴다 (이전 동작).
#   distance-only     : 물건별 판단 방식에서 이전 판단(위험 정도·필요 거리만, 가장자리·작업 공간 없음)을 쓴다.
#   affordance        : 다요인 판단에 '함께 쓰는 관계'(relation: none / nearby)를 더한다. 진행 중인 활동에서 목표 물체를 함께 쓰는
#                       물건(예: 식사 중 식기 트레이)은 필요 거리 바깥의 가까운 범위에 두지 않으면 서버가 감점한다 (맥락적 어포던스).
#   safety-first      : 안전 우선 (이 브랜치의 기본). 전자기기 위험은 정책 거리 D(기본 1.0 m)로 후보를 ALLOWED/RISKY/FORBIDDEN으로 나누고,
#                       ALLOWED 후보 안에서만 근접도·다른 안전·맥락 적합도로 고른다. ALLOWED가 없으면 컵을 놓지 않는다.
#   multi-factor      : 다요인 판단 + 총점 0.3/0.7 (hojong 브랜치의 기본, 이 브랜치에서는 비교 조건)
#   context-score     : 다요인 판단에 '맥락 적합도'(contextFit: attract_close / attract_reach / neutral / avoid)를 더하고,
#                       총점을 근접도·안전·맥락 적합도의 가중합으로 바꾼다 (기본 0.3/0.5/0.2, PLACEMENT_SCORE_WEIGHTS).
#                       위험 높음 물건의 필요 거리 절반 이내 후보는 선택에서 제외한다 (하드 제약). affordance보다 우선한다.
#                       (기본값은 다요인 판단: 위험 종류·작업 공간·목표 물체의 가장자리 민감도까지. 이전 기록과 비교하기 위한 스위치)
#   llm-proximity     : 후보 채점에서 근접도 점수도 LLM이 매기게 한다 (서버 계산값 proximityScore를 주지 않음).
#                       기본값은 근접도만 서버가 거리로 계산해 제공하고, 안전 점수와 위험 판단·선정은 LLM이 한다.
PROMPT_VARIANT_KEYS = frozenset({"no-electronic-rule", "attribute-line", "no-risk-step", "no-distance-step",
                                 "no-relative-distance", "no-scale-note", "no-candidate-scoring", "llm-proximity",
                                 "llm-selection", "no-candidate-judgment", "per-candidate-scoring", "distance-only",
                                 "affordance", "context-score", "multi-factor", "safety-first", "additive-score",
                                 "ontology-facts", "ontology-floor", "usage-separate", "risk-no-context",
                                 "work-separate"})

# 기본 평가 (PLACEMENT_PROMPT_VARIANT가 비었을 때, 2026-11-15부터, docs/ontology.md 6-6절 V3):
#   안전 우선(정책 거리 필터) + 점수 쌓기 + 구조 분리(위험 판단은 활동 문장 없이) + 지식 하한(종이류) + 작업 공간 분리(세 번째 호출),
#   맥락·작업 공간 판단은 다수결 5회 (context_votes). 비교 조건:
#     이전 기본(안전 우선 + 점수 쌓기, 위험 판단에 맥락 포함): PLACEMENT_PROMPT_VARIANT=safety-first,additive-score
#     곱해서 깎는 안전 우선: safety-first, 다요인 판단(총점 0.3/0.7, hojong 기본): multi-factor
DEFAULT_PROMPT_VARIANTS = frozenset({"safety-first", "additive-score", "risk-no-context", "ontology-floor", "work-separate"})
DEFAULT_CONTEXT_VOTES_SEPARATE = 5      # 작업 공간 분리(work-separate)일 때 맥락·작업 공간 판단의 다수결 횟수
SCORING_VARIANTS = frozenset({"multi-factor", "distance-only", "affordance", "context-score", "safety-first"})

# 물건별 판단 방식 (기본) 대신 이전 방식(후보별 LLM 채점 등)을 쓰게 하는 변형들
#   per-candidate-scoring: 직전 기본 방식(후보마다 LLM이 핵심 객체·거리 판단과 안전 점수를 매김)을 그대로 쓴다.
CANDIDATE_MODE_VARIANTS = frozenset({"per-candidate-scoring", "no-candidate-scoring", "llm-proximity", "llm-selection",
                                     "no-candidate-judgment", "no-distance-step", "no-risk-step"})


def object_mode_enabled(variant: frozenset) -> bool:
    """기본 방식: LLM은 물건마다 위험 정도와 필요한 거리를 판단하고, 서버가 그 판단을 후보마다 적용한다."""
    return not (frozenset(variant) & CANDIDATE_MODE_VARIANTS)


def context_judgment_enabled(variant: frozenset) -> bool:
    """물건별 판단 방식의 기본(다요인 판단)인지. 'distance-only'이면 이전 판단(위험 정도·필요 거리만)."""
    return object_mode_enabled(variant) and "distance-only" not in variant


def affordance_enabled(variant: frozenset) -> bool:
    """다요인 판단에 함께 쓰는 관계(relation)를 더하는지 (PLACEMENT_PROMPT_VARIANT=affordance). context-score가 있으면 그쪽을 쓴다."""
    return (context_judgment_enabled(variant) and "affordance" in variant
            and not ({"context-score", "safety-first"} & set(variant)))


def context_score_enabled(variant: frozenset) -> bool:
    """맥락 적합도(contextFit)를 판단하는 방식인지: context-score 또는 safety-first."""
    return context_judgment_enabled(variant) and bool({"context-score", "safety-first"} & set(variant))


def safety_first_enabled(variant: frozenset) -> bool:
    """안전 우선 방식 (PLACEMENT_PROMPT_VARIANT=safety-first, 이 브랜치의 기본)."""
    return context_judgment_enabled(variant) and "safety-first" in variant


def candidate_judgment_enabled(variant: frozenset) -> bool:
    """후보마다 핵심 객체와 거리 단계를 점수보다 먼저 쓰게 하는지 ('no-candidate-judgment'이면 점수만, 이전 형식)."""
    return candidate_step_enabled(variant) and "no-candidate-judgment" not in variant


def server_proximity_enabled(variant: frozenset) -> bool:
    """후보 채점 단계에서 근접도 점수를 서버가 계산해 제공하는지 (목표 구역 정보가 있을 때만 실제로 제공된다)."""
    return candidate_step_enabled(variant) and "llm-proximity" not in variant


def proximity_score(centroid, zone) -> float:
    """목표 구역 기준 근접도 점수 (기하 정보만 사용). affordance·맥락 판단(위험, 안전)은 포함하지 않는다.
    구역 안이면 중심에서 모서리로 갈수록 100 -> PROXIMITY_INSIDE_MIN,
    구역 밖이면 구역 경계에서 멀어질수록 PROXIMITY_OUTSIDE_MAX -> 0 (경계에서 PROXIMITY_OUTSIDE_RANGE_M 떨어지면 0)."""
    half_x, half_z = zone.sizeX / 2.0, zone.sizeZ / 2.0
    dx, dz = abs(centroid.x - zone.centerX), abs(centroid.z - zone.centerZ)
    if dx <= half_x + 1e-9 and dz <= half_z + 1e-9:     # 경계 위의 점은 구역 안 (부동소수 오차 허용)
        half_diag = math.hypot(half_x, half_z) or 1.0
        score = 100.0 - (100.0 - PROXIMITY_INSIDE_MIN) * min(1.0, math.hypot(dx, dz) / half_diag)
    else:
        edge = math.hypot(max(0.0, dx - half_x), max(0.0, dz - half_z))
        score = PROXIMITY_OUTSIDE_MAX * max(0.0, 1.0 - edge / PROXIMITY_OUTSIDE_RANGE_M)
    return round(score, 1)


def score_weights(variant: frozenset = frozenset()) -> tuple:
    """(근접도 가중치, 안전 가중치). 서버 근접도를 쓰는 현재 방식이면 SCORE_WEIGHTS, 이전 방식 변형이면 LEGACY_SCORE_WEIGHTS."""
    return SCORE_WEIGHTS if server_proximity_enabled(variant) else LEGACY_SCORE_WEIGHTS


def total_formula_text(variant: frozenset, parenthesized: bool = False) -> str:
    wc, ws = score_weights(variant)
    if parenthesized:
        return f"totalScore = (centerProximityScore * {wc}) + (obstacleSafetyScore * {ws})"
    return f"totalScore = centerProximityScore * {wc} + obstacleSafetyScore * {ws}"


def best_enforcement_enabled(variant: frozenset) -> bool:
    """후보 채점이 있을 때 LLM 자신의 최고점 후보를 서버가 선택하는지 (기본 사용, 'llm-selection'이면 LLM 선택 그대로)."""
    return candidate_step_enabled(variant) and "llm-selection" not in variant


def describe_selection_rule(variant: frozenset = None) -> str:
    variant = active_prompt_variants() if variant is None else variant
    if safety_first_enabled(variant):
        wp, ws, wc = context_score_weights()
        if additive_enabled(variant):
            p = ADDITIVE_POINTS
            return (f"안전 우선 + 점수 쌓기 | 정책 표 물건에서 {safety_distance():g} m 미만 후보 제외 (없으면 배치하지 않음) | "
                    f"허용 후보 안에서 총점 = 근접도 {p['proximity']:g} + 주변 물건 거리(위험 가중 충족도) {p['distance']:g} + "
                    f"작업 공간 {p['work']:g} + 가장자리 {p['edge']:g} + 맥락 {p['context']:g}점의 합, 별은 기준표(85/60, 구역 밖 0)")
        return (f"안전 우선 | 정책 표의 액체 노출 취약 물건(물건 종류로 판정)에서 {safety_distance():g} m 이상 = 허용, 미만 = 위험, "
                f"{safety_distance() * SAFETY_FORBID_RATIO:g} m 미만 = 금지 → 허용 후보만 선택 (없으면 배치하지 않음) | "
                f"허용 후보 안에서 총점 = 근접도 x {wp} + 안전(정책 물건 제외) x {ws} + 맥락 적합도 x {wc}, 별은 기준표(85/60, 구역 밖 0)")
    if context_score_enabled(variant):
        wp, ws, wc = context_score_weights()
        return (f"하드 제약(위험 높음 물건의 필요 거리 {HARD_EXCLUDE_RATIO:g}배 안쪽 후보 제외) 후 총점 최고 후보 | "
                f"안전 = 100 x 물건별 거리 감점 x 작업 공간 감점 x 가장자리 감점, 맥락 적합도 = 100 x 끌림 최고 x 피함 최저, "
                f"총점 = 근접도 x {wp} + 안전 x {ws} + 맥락 적합도 x {wc}, 별은 기준표(85/60, 구역 밖 0)")
    if context_judgment_enabled(variant):
        wc, ws = SCORE_WEIGHTS
        return (f"총점 최고 후보 | 안전 = 100 x 물건별 거리 감점 x 작업 공간 감점 x 가장자리 감점 (각 (1 - 감점/100)의 곱, "
                f"LLM 위험·필요 거리·작업 공간·가장자리 민감도 판단 적용), "
                f"총점 = 근접도 x {wc} + 안전 x {ws}, 별은 기준표(85/60, 구역 밖 0)")
    if object_mode_enabled(variant):
        wc, ws = SCORE_WEIGHTS
        return (f"총점 최고 후보 | 안전 = 100 x 물건별 (1 - 감점/100)의 곱 (LLM 위험·필요 거리 판단 적용), "
                f"총점 = 근접도 x {wc} + 안전 x {ws}, 별은 기준표(85/60, 구역 밖 0)")
    if server_proximity_enabled(variant):
        wc, ws = SCORE_WEIGHTS
        pick = "총점 최고 후보" if best_enforcement_enabled(variant) else "LLM이 고른 후보"
        return f"{pick} | 총점 = 근접도(서버) x {wc} + 안전(LLM) x {ws}, 별은 기준표(85/60, 구역 밖 0)"
    if best_enforcement_enabled(variant):
        return "LLM 채점 최고점 후보 (서버가 집행, 점수는 모두 LLM 값)"
    return "LLM이 고른 후보 그대로"


def candidate_step_enabled(variant: frozenset) -> bool:
    """모든 후보를 채점한 뒤 최고점을 선정하는 단계 사용 여부 (위험 평가 단계가 있을 때만 사용)."""
    return "no-risk-step" not in variant and "no-candidate-scoring" not in variant


# -------------------------------------------------------------
# LLM 설정 스위치 (연구용 비교 실험. 기본값은 위의 MODEL_NAME / TEMPERATURE 그대로)
#   환경변수 PLACEMENT_MODEL=gpt-4.1-mini        : 모델 비교 실험용 (기본: gpt-4o-mini)
#   환경변수 PLACEMENT_TEMPERATURE=0.2           : 0~2 범위의 숫자. 응답 흔들림 확인용 (기본: 0)
#   잘못된 값은 무시하고 기본값을 쓴다. 서버 시작 시 접속 로그에 사용 중인 값이 출력된다.
# -------------------------------------------------------------
def active_model() -> str:
    return os.getenv("PLACEMENT_MODEL", "").strip() or MODEL_NAME


def active_temperature() -> float:
    raw = os.getenv("PLACEMENT_TEMPERATURE", "").strip()
    if not raw:
        return TEMPERATURE
    try:
        value = float(raw)
    except ValueError:
        return TEMPERATURE
    return value if 0.0 <= value <= 2.0 else TEMPERATURE


def _invalid_temperature(raw: str) -> bool:
    try:
        return not 0.0 <= float(raw) <= 2.0
    except ValueError:
        return True


def describe_llm_settings() -> str:
    raw_t = os.getenv("PLACEMENT_TEMPERATURE", "").strip()
    note = f" (PLACEMENT_TEMPERATURE='{raw_t}'는 유효하지 않아 기본값 사용)" if raw_t and _invalid_temperature(raw_t) else ""
    return f"model={active_model()}, temperature={active_temperature()}{note}"


def _variant_tokens() -> set:
    raw = os.getenv("PLACEMENT_PROMPT_VARIANT", "")
    return {t.strip().lower() for t in raw.replace(" ", ",").split(",") if t.strip()}


def active_prompt_variants() -> frozenset:
    """지정한 변형. 평가 방식(SCORING_VARIANTS)이나 이전 방식(CANDIDATE_MODE_VARIANTS)을 지정하지 않으면 기본 변형을 더한다."""
    tokens = frozenset(_variant_tokens() & PROMPT_VARIANT_KEYS)
    if not tokens & (SCORING_VARIANTS | CANDIDATE_MODE_VARIANTS):
        tokens |= DEFAULT_PROMPT_VARIANTS
    return tokens


def describe_prompt_variant(variant=None) -> str:
    unknown = sorted(_variant_tokens() - PROMPT_VARIANT_KEYS) if variant is None else []
    variant = active_prompt_variants() if variant is None else variant
    text = ", ".join(sorted(variant)) if variant else "none"
    return text + (f" (알 수 없는 값 무시: {', '.join(unknown)})" if unknown else "")

client = AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY"))


# -------------------------------------------------------------
# 공통 유틸
# -------------------------------------------------------------
def parse_target_zone(target_zone: dict) -> tuple:
    """TargetZone 중심(X, Z)과 크기(X, Z)를 반환한다."""
    return (
        float(target_zone.get("centerX", 0.0)),
        float(target_zone.get("centerZ", 0.0)),
        float(target_zone.get("sizeX", 0.4)),
        float(target_zone.get("sizeZ", 0.4)),
    )


def get_region_centroid(region: dict) -> Vector3Dto:
    """Unity가 산출하여 전송한 Region의 centroid(Representative Point)를 반환한다."""
    c = region.get("centroid", {})
    return Vector3Dto(
        x=float(c.get("x", 0.0)),
        y=float(c.get("y", 0.0)),
        z=float(c.get("z", 0.0)),
    )


def inject_coordinates(regions: list, region_id: str) -> tuple:
    """
    Coordinate Injection.
    regionId에 해당하는 Region을 찾아 Unity가 산출한 centroid 좌표를 반환한다.
    일치하는 Region이 없으면 첫 번째 Region으로 대체한다.
    반환: (선택된 region dict, Vector3Dto)
    """
    selected_region = next((r for r in regions if r.get("regionId") == region_id), None)
    if not selected_region:
        selected_region = regions[0]

    return selected_region, get_region_centroid(selected_region)


def is_inside_target_zone(pos: Vector3Dto, target_cx: float, target_cz: float,
                          target_sx: float, target_sz: float) -> bool:
    """XZ 평면에서 좌표가 TargetZone 사각 경계 내부인지 검사한다."""
    in_x = (target_cx - target_sx / 2) <= pos.x <= (target_cx + target_sx / 2)
    in_z = (target_cz - target_sz / 2) <= pos.z <= (target_cz + target_sz / 2)
    return in_x and in_z


# -------------------------------------------------------------
# ScenePayload 파싱 / ObjectSemantic 조회
# -------------------------------------------------------------
# 전자기기로 취급하는 objectType (Unity ObjectType enum 이름). 규칙 기반 폴백 평가에서만 사용한다.
# 힌트 분류·폴백 평가용. LLM 프롬프트의 전자기기 예시 문장("Laptop, Phone, ... 등")은 실험 비교를 위해 바꾸지 않는다.
ELECTRONIC_OBJECT_TYPES = frozenset({"Laptop", "Phone", "OfficePhone", "Headphones", "Mouse", "Tablet", "PowerStrip"})


def parse_scene_payload(data: dict) -> ScenePayload:
    """Unity가 보낸 메시지(최상위 또는 data["payload"])를 ScenePayload로 검증한다. 형식이 잘못되면 ValidationError."""
    payload = data.get("payload", data)
    return ScenePayload.model_validate(payload)


def build_semantic_index(scene: ScenePayload) -> dict:
    """objectName -> ObjectSemanticDto. 같은 이름이 여러 개면 먼저 나온 것을 사용한다. targetObject도 포함한다."""
    index = {}
    candidates = list(scene.objects)
    if scene.targetObject is not None and scene.targetObject.objectName:
        candidates.append(scene.targetObject)
    for obj in candidates:
        if obj.objectName and obj.objectName not in index:
            index[obj.objectName] = obj.semantic
    return index


def is_electronic_object(object_name: str, semantic_index: dict) -> bool:
    """
    ObjectSemantic.objectType 기준으로 전자기기 여부를 판단한다.
    semantic 정보가 없는 객체(구버전 payload 등)는 기존 이름 기반 판정(laptop/phone)으로 대체한다.
    """
    semantic = semantic_index.get(object_name)
    if semantic is not None:
        return semantic.objectType in ELECTRONIC_OBJECT_TYPES
    lowered = object_name.lower()
    return "laptop" in lowered or "phone" in lowered


# -------------------------------------------------------------
# 프롬프트 구성
# -------------------------------------------------------------
def describe_target_object(target: SceneObjectDto) -> str:
    s = target.semantic
    return (
        f"- 종류(objectType): {s.objectType}\n"
        f"- 재질(material): {s.material}\n"
        f"- 온도(temperature): {s.temperature}\n"
        f"- 액체 포함(containsLiquid): {'예' if s.containsLiquid else '아니오'}\n"
        f"- 파손 위험(isFragile): {'예' if s.isFragile else '아니오'}\n"
        f"- 무게(weightKg): {s.weightKg}"
    )


def describe_scale(scene: ScenePayload, variant: frozenset = frozenset()) -> str:
    """Unity가 측정한 지지면·물체의 크기(m)를 사실로 제공한다. 임계값이나 판단 기준은 주지 않는다.
    크기 데이터가 payload에 없으면 빈 문자열(이전 payload와 프롬프트 동일)."""
    known = _known_size         # Unity JsonUtility는 측정하지 못한 크기를 0,0,0 객체로 직렬화한다

    lines = []
    for sup in scene.supports:
        sz = sup.sizeMeters
        if not known(sz):
            continue
        lines.append(f"- 지지면 '{sup.supportName}': 가로(X) {sz.x:.2f}m × 세로(Z) {sz.z:.2f}m")
    target = scene.targetObject
    if target is not None and target.objectName and known(target.sizeMeters):
        sz = target.sizeMeters
        lines.append(f"- 목표 물체: 가로(X) {sz.x:.2f}m × 높이(Y) {sz.y:.2f}m × 세로(Z) {sz.z:.2f}m")
    for obj in scene.objects:
        if known(obj.sizeMeters) and obj.objectName:
            sz = obj.sizeMeters
            lines.append(f"- {obj.objectName}: 가로(X) {sz.x:.2f}m × 높이(Y) {sz.y:.2f}m × 세로(Z) {sz.z:.2f}m")
    if not lines:
        return ""
    text = ("\n[공간 규모 (Unity가 측정한 크기)]\n" + "\n".join(lines) +
            "\n- distancesToObjects의 거리는 지지면 대표점에서 해당 객체 중심까지의 직선거리(m)이며, 위 크기와 같은 단위입니다.\n")
    if "no-scale-note" not in variant:
        diagonals = [math.hypot(sup.sizeMeters.x, sup.sizeMeters.z) for sup in scene.supports if known(sup.sizeMeters)]
        if diagonals:
            text += (f"- 목표 물체와 모든 객체는 위 지지면 위에서만 배치됩니다. 지지면 위의 두 지점 사이 거리는 "
                     f"최대 약 {max(diagonals):.2f}m(지지면 대각선)를 넘을 수 없으므로, 거리의 크고 작음은 이 범위에 비추어 해석합니다.\n")
    if "no-relative-distance" not in variant:
        text += ("- 각 거리 항목의 relativeDistance는 같은 거리를 지지면 긴 변에 대한 비율(supportLongSideRatio)과 "
                 "목표 물체 폭의 배수(targetObjectWidths)로 환산한 값입니다. 단위 환산일 뿐 위험 정도를 뜻하지 않습니다.\n")
    return text


def _candidate_steps(variant: frozenset, has_zone: bool) -> str:
    """후보 채점 단계를 포함한 [응답 작성 순서] 2) 이후 부분. 1) 위험 평가 부분은 기존과 같다."""
    proximity_basis = ("그 지지면의 distanceToTargetCenter(목표 구역 중심까지의 거리)" if has_zone
                       else "그 지지면의 대표점(centroid)과 목표 구역 중심 사이의 거리")
    if has_zone and server_proximity_enabled(variant):
        proximity_line = ("각 지지면에 제공된 proximityScore(서버가 목표 구역 중심까지의 거리로 계산한 값)를 그대로 씁니다. "
                          "직접 다시 매기지 않습니다.")
    else:
        proximity_line = f"{proximity_basis}에 따라 매깁니다. 목표 구역 안이라는 사실 자체로 점수를 더하지 않습니다."
    judgment = ""
    if candidate_judgment_enabled(variant):
        judgment = """   - 점수를 쓰기 전에 후보마다 먼저 판단합니다.
     keyObjectName: 그 지지면의 distancesToObjects에서, 1)의 위험 정도와 거리를 함께 고려할 때 안전에 가장 큰 영향을 주는 객체 (목록이 비어 있으면 빈 문자열)
     keyObjectDistanceLevel: 그 객체까지의 거리 단계 very_close/close/moderate/far ([공간 규모]의 크기에 비추어 판단, 객체가 없으면 none)
   - obstacleSafetyScore는 위 판단과 일치해야 합니다. 위험이 높은 객체가 very_close나 close이면 안전 점수는 낮아야 하고,
     위험이 낮은 객체이거나 충분히 멀면(far) 높을 수 있습니다. 판단과 다른 점수를 쓰지 마십시오.
"""
    fields = ("regionId, keyObjectName, keyObjectDistanceLevel, centerProximityScore, obstacleSafetyScore, totalScore"
              if judgment else "regionId, centerProximityScore, obstacleSafetyScore, totalScore")
    text = f"""2) candidateEvaluations: 모든 후보 지지면(regions)마다 한 항목씩, 빠짐없이 같은 기준으로 채점합니다. ({fields})
{judgment}   - obstacleSafetyScore: 1)의 위험 평가와 그 지지면의 distancesToObjects를 함께 반영합니다.
     같은 객체라도 멀수록 위험은 줄어들고 가까울수록 커지며, 거리의 크고 작음은 [공간 규모]의 지지면·물체 크기에 비추어 판단합니다.
     위험이 높은 객체라도 충분히 멀리 있으면 안전 점수는 높아질 수 있습니다.
   - centerProximityScore: {proximity_line}
   - {total_formula_text(variant)}
3) selectedRegionId: candidateEvaluations에서 totalScore가 가장 높은 지지면을 선정합니다. 동점이면 obstacleSafetyScore가 높은 지지면을 선정합니다.
   - 목표 구역 안인지 여부는 선정 기준이 아닙니다. 구역 밖 지지면의 totalScore가 더 높으면 구역 밖 지지면을 선정합니다.
"""
    if "no-distance-step" not in variant:
        text += """4) distanceAssessment: 선정한 지지면의 거리 목록(distancesToObjects)에 등장하는 객체마다
   제공된 거리 값을 목표 물체와 해당 객체의 속성에 비추어 정성적으로 판단합니다. (객체 이름, 거리 단계 very_close/close/moderate/far, 효과)
   - 같은 객체라도 거리가 멀수록 1)에서 평가한 위험은 줄어들고, 가까울수록 커진다는 점을 효과에 반영합니다.
   - 효과는 한국어로 작성하고, 제공된 데이터만 근거로 삼습니다.
   - 선정한 지지면의 거리 목록이 비어 있으면 거리 판단은 빈 목록으로 둡니다. 지지면 자체(테이블 등)는 평가 대상이 아닙니다.
   - 거리 단계는 [공간 규모]의 지지면·물체 크기에 비추어 판단합니다. 크기가 제공되지 않으면 거리 값만으로 판단합니다.
5) 최종 점수(centerProximityScore, obstacleSafetyScore, totalScore)는 선정한 지지면의 candidateEvaluations 값을 그대로 씁니다.
"""
    else:
        text += "4) 최종 점수(centerProximityScore, obstacleSafetyScore, totalScore)는 선정한 지지면의 candidateEvaluations 값을 그대로 씁니다.\n"
    return text


def build_system_prompt(target_cx: float, target_cz: float, target_sx: float, target_sz: float,
                        scene: ScenePayload = None, ablation: frozenset = frozenset(),
                        variant: frozenset = frozenset()) -> str:
    use_semantic = "semantic" not in ablation
    use_context = "context" not in ablation
    has_target = scene is not None and scene.targetObject is not None and bool(scene.targetObject.objectName)
    has_context = use_context and scene is not None and bool(scene.meta.spatialContext or scene.meta.activityContext)
    has_zone = scene is not None and "targetZone" in scene.model_fields_set

    # 목표 물체 정보가 있으면 데이터로 설명하고, 없으면(구버전 payload) 기존 문구를 유지한다.
    # semantic ablation에서는 문구로 속성이 새어 나가지 않도록 항상 일반 표현을 쓴다.
    target_sentence = "목표 물체" if (has_target or not use_semantic) else "목표 물체(뜨거운 음료가 담긴 컵)"

    context_section = ""
    if has_context:
        context_section += f"""
[공간 맥락 (SpatialContext)]
- 공간 유형: {scene.meta.spatialContext or '미지정'}
- 진행 중인 활동: {scene.meta.activityContext or '미지정'}
"""
    if has_target and use_semantic:
        context_section += f"""
[목표 물체 속성 (ObjectSemantic)]
{describe_target_object(scene.targetObject)}
"""

    # 판단 기준 (정성적). 거리를 점수로 환산하는 고정 공식이나 특정 속성 조합에 대한 정답 예시는 주지 않는다.
    basis = []
    if use_semantic:
        basis.append("목표 물체의 속성과 주변 객체의 종류·속성이 맞닿았을 때 생길 수 있는 위험")
    if use_context:
        basis.append("공간 맥락에서의 적절성")
    judge_basis = " 및 ".join(basis) if basis else "제공된 거리와 위치 정보에 따른 위험과 적절성"

    scale_section = describe_scale(scene, variant)

    guidance = ""
    if use_semantic:
        # 객체 유형(전자기기)에 대한 지식을 담은 문장이므로 semantic ablation 또는 no-electronic-rule 변형에서는 제외한다.
        if "no-electronic-rule" not in variant:
            guidance += "   - 노트북(laptop), 스마트폰(phone) 등 전자기기와 거리가 멀수록 안전성 점수(obstacleSafetyScore, 0~100)가 높아집니다.\n"
            guidance += "   - 전자기기 여부는 객체의 objectType(Laptop, Phone, OfficePhone, Headphones, Mouse 등)을 근거로 판단합니다.\n"
        guidance += ("   - 공간 맥락, 목표 물체와 주변 객체의 속성(재질, 무게, 온도, 액체 포함 여부, 파손 위험)이 제공되면\n"
                     "     이를 참고하여 주변 객체와의 위험 관계를 종합적으로 추론합니다. 제공되지 않은 속성은 추측하지 마십시오.\n")
    guidance += f"   - {judge_basis}을 지지면마다 비교하여 판단합니다.\n"
    guidance += ("   - 거리는 판단 재료로 제공됩니다. 가까울수록 위험 가능성이 커지지만, 거리를 점수로 바꾸는 고정 기준은 없으며\n"
                 "     객체의 종류와 속성(제공된 경우)을 함께 고려하여 판단합니다.\n")
    if has_zone:
        guidance += ("   - 각 지지면에는 서버가 계산한 사실값이 함께 제공됩니다.\n"
                     "     insideTargetZone: 지지면의 대표점이 목표 구역 안인지 여부, distanceToTargetCenter: 대표점에서 목표 구역 중심까지의 거리(m).\n"
                     "     이 값들은 선택을 강제하지 않으며, 목표 구역과의 근접도와 안전성을 함께 고려하여 종합적으로 선정합니다.\n"
                     "   - distanceToTargetCenter는 목표 구역 중심까지의 거리일 뿐 주변 객체와의 안전 거리와 무관합니다.\n")
    guidance += ("   - 안전 거리는 각 지지면의 distancesToObjects(주변 객체까지의 거리)를 기준으로 판단합니다.\n"
                 "     이 목록이 비어 있으면 그 지지면 주변에 위험 물체가 없다는 뜻입니다.\n")

    # 선택 전 위험 평가 단계 (기본 사용). 거리는 이 단계에서 고려하지 않고 선택·점수 단계에서 위험 평가와 함께 사용한다.
    risk_section = ""
    if "no-risk-step" not in variant:
        if use_semantic and use_context:
            risk_basis = "목표 물체의 속성, 객체의 종류·속성, 공간 맥락"
        elif use_semantic:
            risk_basis = "목표 물체의 속성, 객체의 종류·속성"
        elif use_context:
            risk_basis = "공간 맥락"
        else:
            risk_basis = "객체 이름과 위치"
        risk_section = f"""
[응답 작성 순서]
1) riskAssessment: 지지면을 선택하기 전에, 지지면 후보의 거리 목록(distancesToObjects)에 등장하는 객체마다
   목표 물체에 줄 수 있는 위험의 종류와 정도를 평가합니다. (객체 이름, 위험 정도 low/medium/high, 근거)
   - 이 단계에서는 거리와 무관하게 객체 자체가 줄 수 있는 위험을 평가합니다. 거리는 다음 단계에서 이 평가와 함께 사용합니다.
   - 근거에는 제공된 데이터({risk_basis})만 사용하고, 제공되지 않은 정보는 추측하지 마십시오.
   - 평가 대상은 거리 목록에 나온 객체뿐입니다. 거리 목록에 없는 객체(목표 물체 자신, 지지면 등)는 평가하지 않으며,
     객체 이름 항목에는 거리 목록에 나온 이름을 그대로 씁니다.
   - 근거는 한국어로 작성하고, 목표 물체와 객체는 영문 이름이 아니라 한국어 일반 명칭으로 지칭합니다.
   - 거리 목록에 등장하는 객체가 없으면 빈 목록으로 둡니다.
2) 이어서 위 평가와 각 지지면의 거리 정보를 함께 고려하여 지지면을 선정하고 점수를 산출합니다.
"""
        if "no-distance-step" not in variant:
            risk_section = risk_section.replace(
                "2) 이어서 위 평가와 각 지지면의 거리 정보를 함께 고려하여 지지면을 선정하고 점수를 산출합니다.\n",
                """2) selectedRegionId: 위 평가와 각 지지면의 거리 정보를 함께 고려하여 지지면을 선정합니다.
3) distanceAssessment: 선정한 지지면의 거리 목록(distancesToObjects)에 등장하는 객체마다
   제공된 거리 값을 목표 물체와 해당 객체의 속성에 비추어 정성적으로 판단합니다. (객체 이름, 거리 단계 very_close/close/moderate/far, 효과)
   - 같은 객체라도 거리가 멀수록 1)에서 평가한 위험은 줄어들고, 가까울수록 커진다는 점을 효과에 반영합니다.
   - 효과는 한국어로 작성하고, 제공된 데이터만 근거로 삼습니다.
   - 거리 목록에 등장하는 객체가 없으면 빈 목록으로 둡니다.
   - 선정한 지지면의 거리 목록이 비어 있으면 거리 판단은 빈 목록으로 둡니다. 지지면 자체(테이블 등)는 평가 대상이 아닙니다.
   - 거리 단계는 [공간 규모]의 지지면·물체 크기에 비추어 판단합니다. 크기가 제공되지 않으면 거리 값만으로 판단합니다.
4) 이후 1)의 위험 평가와 3)의 거리 판단을 함께 반영하여 점수를 산출합니다. 위험이 높은 객체라도 충분히 멀리 있으면 안전 점수는 높아질 수 있습니다.
""")
    candidate_step = candidate_step_enabled(variant)
    if candidate_step:
        risk_section = risk_section.split("2) ")[0] + _candidate_steps(variant, has_zone)

    # 위험 평가 단계에서는 객체 이름이 응답 앞부분에 영문으로 나오므로 이유 문장에도 영문 이름이 새기 쉽다.
    reasoning_language_rule = ""
    if "no-risk-step" not in variant:
        reasoning_language_rule = "- 목표 물체와 주변 객체는 영문 이름이 아니라 한국어 일반 명칭으로 지칭하십시오.\n"

    # reasoning 형식: 기본 3개 행. attribute-line 변형은 제공된 속성/맥락이 있을 때 '속성·맥락 근거' 행을 추가한다.
    reasoning_rows = ["  • 목표 위치: (목표 구역 안착 여부 설명)",
                      "  • 안전 거리: (주변 위험 물체와의 거리 및 안전성 설명)"]
    if "attribute-line" in variant:
        if use_semantic and use_context:
            row_basis = "목표 물체와 주변 객체의 속성, 공간 맥락"
        elif use_semantic:
            row_basis = "목표 물체와 주변 객체의 속성"
        elif use_context:
            row_basis = "공간 맥락"
        else:
            row_basis = ""          # 제공된 속성/맥락이 없으면 행을 추가하지 않는다
        if row_basis:
            reasoning_rows.append(f"  • 속성·맥락 근거: ({row_basis}에 근거한 위험 판단 설명)")
    reasoning_rows.append("  • 종합 판정: (최종 별점 획득 또는 실패 사유)")

    intro = ("목표 구역(TargetZone)이 목표 위치이며, 지지면은 제공된 데이터에 근거한 종합 판단으로 선정합니다.\n"
             "선정한 지지면이 목표 구역 밖이면 목표 구역 도달에 실패한 것으로 처리됩니다.")
    first_guideline = "1. 후보 지지면(regions) 중 목표 물체를 놓기에 가장 적절한 지지면(selectedRegionId)을 선정합니다."
    third_guideline = "3. 목표 중심점과의 거리를 평가하여 centerProximityScore(0~100)를 산출합니다."
    if candidate_step:
        # 목표 구역을 '도달해야 할 목표'로 제시하면 LLM이 위험과 무관하게 구역 안 후보를 고른다 (관찰된 편향).
        # 모든 후보를 같은 기준으로 채점하고 최고점을 고르게 하며, 구역 도달 여부는 선정 이후의 결과로만 다룬다.
        intro = ("모든 후보 지지면을 같은 기준(주변 객체로부터의 안전성, 목표 구역 중심과의 근접도)으로 채점하고,\n"
                 "종합 점수(totalScore)가 가장 높은 지지면을 선정합니다. 목표 구역 도달 여부는 선정한 뒤에 판정되는 결과이며 선정 기준이 아닙니다.")
        first_guideline = "1. 후보 지지면(regions)을 모두 채점하고, 종합 점수가 가장 높은 지지면(selectedRegionId)을 선정합니다."
        if server_proximity_enabled(variant):
            zone_facts = ("     proximityScore: 서버가 distanceToTargetCenter로 계산한 근접도 점수이며, centerProximityScore로 그대로 씁니다.\n"
                          "     insideTargetZone은 도달 여부 판정에만 사용합니다.\n")
            third_guideline = "3. centerProximityScore는 선정한 지지면의 proximityScore를 그대로 씁니다."
        else:
            zone_facts = "     distanceToTargetCenter는 근접도 점수를 매기는 데에만, insideTargetZone은 도달 여부 판정에만 사용합니다.\n"
        guidance = guidance.replace(
            "     이 값들은 선택을 강제하지 않으며, 목표 구역과의 근접도와 안전성을 함께 고려하여 종합적으로 선정합니다.\n",
            zone_facts + "     목표 구역 안이라는 사실 자체를 점수에 더하거나 선정 이유로 삼지 않습니다.\n")

    return f"""
당신은 실내 환경에서의 물리적 객체 배치 타당성을 평가하는 공간 추론 AI입니다.
플레이어는 {target_sentence}를 후보 지지면(regions) 중 한 곳에 배치합니다.
{intro}
{context_section}{scale_section}
[목표 구역 (TargetZone) 정보]
- 중심 좌표: X = {target_cx}, Z = {target_cz}
- 구역 크기: 가로(X) = {target_sx}, 세로(Z) = {target_sz}
{risk_section}
[평가 지침]
{first_guideline}
{guidance}2. 선정한 지지면의 중심점(centroid)이 TargetZone 경계 범위 내에 존재하는지 검토하여 isTargetReached(True/False)를 결정합니다.
{third_guideline}
4. {total_formula_text(variant, parenthesized=True)} 공식을 적용합니다.
5. 별점(stars) 부여 기준:
   - isTargetReached가 True인 경우: totalScore >= 85.0 (3개), >= 60.0 (2개), 그 외 (1개)
   - isTargetReached가 False인 경우: 0개

[reasoning 출력 형식 규칙 - 필수 준수]
- 영문 식별자 및 코드 변수명(Table_01, TargetZone, isTargetReached 등)을 절대 문장에 포함하지 마십시오.
{reasoning_language_rule}- 반드시 아래와 같이 {len(reasoning_rows)}개의 행으로 나누어 각 줄마다 줄바꿈(\\n)을 넣어 작성하십시오:
""" + "\n".join(reasoning_rows) + "\n"


def _size_view(sz) -> dict:
    """LLM 입력용 크기 (mm 단위로 반올림). 회전한 물건의 크기 계산에서 생기는 소수점 끝자리 차이
    (0.35000002 / 0.3499999)로 같은 물건 구성의 입력이 달라져 판단 캐시가 빗나가지 않게 한다."""
    return {"x": round(sz.x, 3), "y": round(sz.y, 3), "z": round(sz.z, 3)}


def _known_size(sz) -> bool:
    return sz is not None and (sz.x > 0 or sz.y > 0 or sz.z > 0)


def relative_distance(scene: ScenePayload, region, distance: float) -> dict:
    """같은 거리를 지지면·목표 물체의 크기 단위로 환산한 사실값 (단위 변환일 뿐 위험·안전 판단이 아니다).
    supportLongSideRatio: 거리 / 지지면 긴 변, targetObjectWidths: 거리 / 목표 물체 폭(X,Z 중 큰 값).
    필요한 크기 데이터가 없으면 해당 키를 만들지 않는다."""
    result = {}
    supports = [s for s in scene.supports if _known_size(s.sizeMeters)]
    support = next((s for s in supports if s.supportName and s.supportName in (region.regionId, region.supportType)), None)
    if support is None and len(supports) == 1:
        support = supports[0]
    if support is not None:
        long_side = max(support.sizeMeters.x, support.sizeMeters.z)
        if long_side > 0:
            result["supportLongSideRatio"] = round(distance / long_side, 2)
    target = scene.targetObject
    if target is not None and target.objectName and _known_size(target.sizeMeters):
        width = max(target.sizeMeters.x, target.sizeMeters.z)
        if width > 0:
            result["targetObjectWidths"] = round(distance / width, 1)
    return result


def build_scene_view(scene: ScenePayload, ablation: frozenset = frozenset(), variant: frozenset = frozenset()) -> dict:
    """LLM에 전달할 씬 데이터. 각 지지면의 거리 항목에 해당 객체의 objectType을 연결해 준다.
    ablation: 'semantic'이면 ObjectSemantic 관련 필드를, 'context'이면 SpatialContext(meta)를 제외한다."""
    use_semantic = "semantic" not in ablation
    use_context = "context" not in ablation
    semantic_index = build_semantic_index(scene)

    zone = scene.targetZone
    has_zone = "targetZone" in scene.model_fields_set
    obj_dump = (lambda o: o.model_dump()) if use_semantic else (lambda o: o.model_dump(exclude={"semantic"}))

    regions = []
    for region in scene.regions:
        region_view = region.model_dump()
        if "no-relative-distance" not in variant:
            for dist in region_view["distancesToObjects"]:
                rel = relative_distance(scene, region, dist["distance"])
                if rel:
                    dist["relativeDistance"] = rel
        if use_semantic:
            for dist in region_view["distancesToObjects"]:
                semantic = semantic_index.get(dist["objectName"])
                if semantic is not None:
                    dist["objectType"] = semantic.objectType
        if has_zone:
            # 서버 계산 사실값 (LLM이 좌표 연산을 직접 하지 않도록 한다). 좌표 자체는 수정/생성하지 않는다.
            inside = is_inside_target_zone(region.centroid, zone.centerX, zone.centerZ, zone.sizeX, zone.sizeZ)
            region_view["insideTargetZone"] = inside
            region_view["distanceToTargetCenter"] = round(
                math.hypot(region.centroid.x - zone.centerX, region.centroid.z - zone.centerZ), 3)
            if server_proximity_enabled(variant):
                region_view["proximityScore"] = proximity_score(region.centroid, zone)
        regions.append(region_view)

    view = {"stageId": scene.stageId}
    if use_context:
        view["spatialContext"] = scene.meta.model_dump()
    view["targetZone"] = scene.targetZone.model_dump()
    view["objects"] = [obj_dump(o) for o in scene.objects]
    view["regions"] = regions
    if scene.targetObject is not None and scene.targetObject.objectName:
        view["targetObject"] = obj_dump(scene.targetObject)
    return view


def build_user_prompt(scene: ScenePayload, ablation: frozenset = frozenset(), variant: frozenset = frozenset()) -> str:
    return f"""
다음은 유니티에서 전송된 실시간 씬 상태 데이터입니다:
{json.dumps(build_scene_view(scene, ablation, variant), indent=2, ensure_ascii=False)}

위 씬 데이터를 바탕으로 공간 평가를 수행해 주십시오.
"""


# -------------------------------------------------------------
# 진단 로그 (참고 지표, 출력 전용 - 동작에는 영향 없음)
#  - LLM의 선택/점수를 규칙 기반 baseline(거리 공식)과 비교한다. baseline은 정답이 아니라 비교 기준이다.
#  - 이유 문장이 제공된 속성(ObjectSemantic/SpatialContext)을 언급하는지 키워드로 추정한다.
#  - 끄려면 환경변수 PLACEMENT_DIAGNOSTICS=0
# -------------------------------------------------------------
DIAGNOSTICS_ENABLED = os.getenv("PLACEMENT_DIAGNOSTICS", "1") != "0"

# 이유 문장 분석용 키워드 (간단한 휴리스틱이며 정확한 판정이 아니다)
#  - 목표 물체 속성: 온도/액체 키워드는 그 자체로 목표 물체(음료)를 가리키므로 언급으로 본다.
#    파손/재질/무게는 이웃 객체에도 쓸 수 있으므로, 같은 문장에 목표 물체 지칭 표현이 있어야 목표 물체 속성 언급으로 본다.
#    (없으면 "대상 불명"으로 따로 표시한다)
#  - 주변 객체 이름/유형 언급은 속성 근거가 아니므로 속성 언급과 분리해서 표시한다.
TARGET_ATTRIBUTE_KEYWORDS = {
    "온도": ("뜨거", "뜨겁", "온도", "차갑", "차가", "따뜻"),
    "액체": ("액체", "음료", "엎질", "쏟", "커피"),
    "파손": ("파손", "깨지", "깨질", "부서", "취약"),
    "재질": ("재질", "도자기", "세라믹", "플라스틱", "유리", "금속", "종이", "나무", "원목", "섬유"),
    "무게": ("무게", "무거", "가벼"),
}
TARGET_ONLY_CATEGORIES = ("온도", "액체")
TARGET_REFERENCE_KEYWORDS = ("컵", "목표 물체", "음료", "커피")
NEIGHBOR_KEYWORDS = {
    "전자기기": ("전자기기", "노트북", "스마트폰", "휴대폰", "핸드폰", "전화", "phone", "laptop", "headphone", "mouse"),
    "책": ("책", "book"),
    "식물": ("식물", "화분", "plant"),
}
ENGLISH_WORD_PATTERN = re.compile(r"[A-Za-z]{3,}(?:_[A-Za-z0-9]+)*(?:\(Clone\))?")
CONTEXT_KEYWORDS = ("식사", "식탁", "다이닝", "활동", "공간")


def prompt_fingerprint() -> str:
    """현재 서버가 로드한 시스템 프롬프트의 지문. 서버가 최신 코드로 실행 중인지 확인하는 용도."""
    scene = ScenePayload.model_validate({
        "targetZone": {"centerX": 0.0, "centerZ": 0.0},
        "meta": {"spatialContext": "x", "activityContext": "x"},
        "targetObject": {"objectName": "x"},
    })
    variant = active_prompt_variants()
    if object_mode_enabled(variant):
        prompt = build_object_judgment_prompt(scene, risk_judgment_ablation(active_ablations(), variant), variant)
        if safety_first_enabled(variant):         # 맥락 판단 프롬프트도 지문에 넣는다
            prompt += "\n" + build_context_fit_prompt(variant)
            if work_separate_enabled(variant):
                prompt += "\n" + WORK_AREA_PROMPT
        digest = hashlib.sha1(prompt.encode("utf-8")).hexdigest()[:8]
        factors = "hazard+clearance+workArea+edge" if context_judgment_enabled(variant) else "clearance"
        if affordance_enabled(variant):
            factors += "+relation"
        weights = f"{SCORE_WEIGHTS[0]}/{SCORE_WEIGHTS[1]}"
        if safety_first_enabled(variant):
            factors += "+contextFit(separate)"
            weights = "/".join(str(w) for w in context_score_weights()) + f", safety-first D={safety_distance():g}m"
            if additive_enabled(variant):
                weights = "additive " + "/".join(f"{v:g}" for v in ADDITIVE_POINTS.values()) + f", safety-first D={safety_distance():g}m"
        elif context_score_enabled(variant):
            factors += "+contextFit"
            weights = "/".join(str(w) for w in context_score_weights()) + ", hard-constraint"
        if "ontology-floor" in variant:
            weights += ", ontology-floor"
        if context_votes() != judgment_votes():
            weights += f", context-votes={context_votes()}"
        if "risk-no-context" in variant:
            weights += ", risk-no-context"
        if work_separate_enabled(variant):
            weights += ", work-separate"
        return f"{digest} (mode=object-judgment, factors={factors}, scoring=server, weights={weights})"
    prompt = build_system_prompt(0.0, 0.0, 0.4, 0.4, scene, active_ablations(), active_prompt_variants())
    digest = hashlib.sha1(prompt.encode("utf-8")).hexdigest()[:8]
    formula = "yes" if "obstacleSafetyScore = min(100" in prompt else "no"
    zone_priority = "yes" if "우선적으로" in prompt else "no"
    risk_step = "yes" if "riskAssessment" in prompt else "no"
    distance_step = "yes" if "distanceAssessment" in prompt else "no"
    candidate_step = "yes" if "candidateEvaluations" in prompt else "no"
    server_proximity = "yes" if "proximityScore(" in prompt else "no"
    candidate_judgment = "yes" if "keyObjectDistanceLevel" in prompt else "no"
    return (f"{digest} (score-formula={formula}, in-zone-priority={zone_priority}, "
            f"risk-step={risk_step}, distance-step={distance_step}, candidate-step={candidate_step}, "
            f"server-proximity={server_proximity}, candidate-judgment={candidate_judgment})")


def _baseline_stars(inside_zone: bool, total: float) -> int:
    if not inside_zone:
        return 0
    return 3 if total >= 85.0 else 2 if total >= 60.0 else 1


def _baseline_scores(region, scene: ScenePayload, semantic_index: dict, variant: frozenset = frozenset()) -> dict:
    """지지면 하나의 baseline(거리 공식) 점수와 가장 가까운 객체 목록."""
    zone = scene.targetZone
    nearest = sorted(region.distancesToObjects, key=lambda d: d.distance)
    safety = 100.0 if not nearest else min(100.0, nearest[0].distance / SAFETY_FULL_DISTANCE_M * 100.0)
    dist_center = math.hypot(region.centroid.x - zone.centerX, region.centroid.z - zone.centerZ)
    center = proximity_score(region.centroid, zone)
    inside = is_inside_target_zone(region.centroid, zone.centerX, zone.centerZ, zone.sizeX, zone.sizeZ)
    wc, ws = score_weights(variant)
    total = center * wc + safety * ws

    def label(d):
        sem = semantic_index.get(d.objectName)
        return f"{d.objectName}[{sem.objectType}] {d.distance:.2f}m" if sem is not None else f"{d.objectName} {d.distance:.2f}m"

    return {
        "id": region.regionId, "inside": inside, "dist_center": dist_center,
        "center": center, "safety": safety, "total": total, "stars": _baseline_stars(inside, total),
        "nearest": [label(d) for d in nearest[:3]],
    }


def analyze_reasoning(reasoning: str, ablation: frozenset = frozenset()) -> dict:
    """이유 문장을 키워드로 분석한다 (추정).
    target_mentioned/target_missing: 목표 물체 속성 범주별 언급 여부 (semantic 제외 시 비어 있음)
    ambiguous: 파손/재질/무게 표현이 있으나 대상이 목표 물체인지 알 수 없는 범주
    context: 공간 맥락 언급 여부 (context 제외 시 None)
    neighbors: 언급된 주변 객체 이름/유형 (속성 근거가 아님)"""
    text = reasoning or ""
    sentences = [x.strip() for x in re.split(r"[\n•·.!?。]+", text) if x.strip()]
    result = {"target_mentioned": [], "target_missing": [], "ambiguous": [], "context": None, "neighbors": []}

    if "semantic" not in ablation:
        for name, keywords in TARGET_ATTRIBUTE_KEYWORDS.items():
            hits = [sent for sent in sentences if any(k in sent for k in keywords)]
            if not hits:
                result["target_missing"].append(name)
            elif name in TARGET_ONLY_CATEGORIES or any(any(r in sent for r in TARGET_REFERENCE_KEYWORDS) for sent in hits):
                result["target_mentioned"].append(name)
            else:
                result["ambiguous"].append(name)
    if "context" not in ablation:
        result["context"] = any(k in text for k in CONTEXT_KEYWORDS)
    lowered = text.lower()
    result["neighbors"] = [label for label, keywords in NEIGHBOR_KEYWORDS.items() if any(k in lowered for k in keywords)]
    return result


def english_words(text: str) -> list:
    """이유 문장 등에 노출된 영어 단어 (중복 제거, 등장 순서 유지). 한국어로 쓰라는 지침의 준수 여부를 보는 지표."""
    seen = []
    for w in ENGLISH_WORD_PATTERN.findall(text or ""):
        if w not in seen:
            seen.append(w)
    return seen


RISK_LABEL = {"low": "낮음", "medium": "중간", "high": "높음"}
DISTANCE_LABEL = {"very_close": "매우 가까움", "close": "가까움", "moderate": "보통", "far": "충분히 멂"}
RISK_BASIS_PREVIEW_CHARS = 70


SELECTION_CORRECTED_NOTE = "• 선택 조정: AI가 매긴 총점이 가장 높은 지지면으로 배치했습니다."


def corrected_reasoning(best, inside: bool, stars: int, total: float = None) -> str:
    """선택이 보정된 경우 화면에 보일 설명. LLM이 처음 고른 자리 기준의 설명은 결과와 어긋나므로,
    실제 배치 결과와 그 자리에 대한 LLM 채점(점수, 핵심 객체 거리 판단)만으로 쓴다."""
    lines = [SELECTION_CORRECTED_NOTE, _position_line(inside)]
    level = getattr(best, "keyObjectDistanceLevel", None)
    safety = f"• 안전 거리: 이 자리에 대한 AI 안전 점수는 {best.obstacleSafetyScore:.0f}점입니다."
    if level and level != "none":
        safety += f" 가장 영향이 큰 주변 물체까지의 거리는 '{DISTANCE_LABEL.get(level, level)}'으로 판단했습니다."
    lines.append(safety)
    lines.append(_verdict_line(inside, stars, best.totalScore if total is None else total))
    return "\n".join(lines)


def _position_line(inside: bool) -> str:
    return ("• 목표 위치: 목표 구역 안에 배치되었습니다." if inside
            else "• 목표 위치: 목표 구역 밖에 배치되어 목표에 도달하지 못했습니다.")


def _verdict_line(inside: bool, stars: int, total: float) -> str:
    return (f"• 종합 판정: 총점 {total:.1f}점으로 {stars}개 별점을 획득했습니다." if inside
            else "• 종합 판정: 목표 구역에 도달하지 못해 별점을 획득하지 못했습니다.")


def server_reasoning(llm_reasoning: str, inside: bool, stars: int, total: float) -> str:
    """선택이 바뀌지 않은 경우의 화면 설명. 결과 사실(목표 위치, 종합 판정 줄)은 서버가 실제 결과로 쓰고,
    LLM의 판단 줄(안전 거리, 속성·맥락 근거 등)은 그대로 둔다. LLM이 별 기준을 잘못 읽어 '별점 획득 실패'라고
    쓰는 경우처럼 결과와 어긋나는 문장이 화면에 나가지 않게 한다."""
    kept = [line for line in (llm_reasoning or "").split("\n")
            if line.strip() and not line.strip().lstrip("•").strip().startswith(("목표 위치", "종합 판정"))]
    return "\n".join([_position_line(inside)] + kept + [_verdict_line(inside, stars, total)])


def enforce_llm_best_candidate(scene: ScenePayload, parsed):
    """LLM이 고른 후보가 LLM 자신의 채점 최고점이 아니면 최고점 후보로 바꾼다.
    점수(근접도·안전·총점)는 그 후보에 대한 LLM 채점값을 그대로 쓰고, 별은 프롬프트의 별 기준을 그대로 적용한다.
    구역 도달 여부는 그 후보 대표점의 기하 판정으로 정한다 (Unity가 다시 확인한다).
    화면 설명은 실제 결과 기준으로 다시 쓴다 (LLM의 원래 설명은 실험 기록의 llmReasoning에 남는다)."""
    best = llm_best_candidate(scene, parsed)
    if best is None or best.regionId == parsed.selectedRegionId:
        return parsed
    region = next(r for r in scene.regions if r.regionId == best.regionId)
    zone = scene.targetZone
    inside = is_inside_target_zone(region.centroid, zone.centerX, zone.centerZ, zone.sizeX, zone.sizeZ)
    return parsed.model_copy(update={
        "selectedRegionId": best.regionId,
        "centerProximityScore": best.centerProximityScore,
        "obstacleSafetyScore": best.obstacleSafetyScore,
        "totalScore": best.totalScore,
        "isTargetReached": inside,
        "stars": _baseline_stars(inside, best.totalScore),
        "reasoning": corrected_reasoning(best, inside, _baseline_stars(inside, best.totalScore)),
    })


def server_scoring_enabled(variant: frozenset, scene: ScenePayload) -> bool:
    """현재 방식: 서버가 근접도·총점·별을 정하고, LLM은 위험 평가·후보별 판단·안전 점수를 맡는다."""
    return server_proximity_enabled(variant) and "targetZone" in scene.model_fields_set


def server_total(proximity: float, safety: float) -> float:
    wc, ws = SCORE_WEIGHTS
    return round(proximity * wc + safety * ws, 1)


def apply_server_scoring(scene: ScenePayload, parsed, enforce_best: bool = True):
    """총점 = 근접도(서버 계산) * 0.3 + 안전(LLM 점수) * 0.7 을 서버가 계산하고, 별은 기준표로 정한다.
    enforce_best이면 이 총점이 가장 높은 후보(동점이면 LLM 안전 점수가 높은 쪽)를 쓴다.
    위험 평가, 후보별 핵심 객체·거리 판단, 안전 점수는 모두 LLM 값 그대로다."""
    zone = scene.targetZone
    regions = {r.regionId: r for r in scene.regions}
    items = [it for it in (getattr(parsed, "candidateEvaluations", None) or []) if it.regionId in regions]
    prox = {rid: proximity_score(r.centroid, zone) for rid, r in regions.items()}

    chosen_id = parsed.selectedRegionId
    if enforce_best and items:
        chosen_id = max(items, key=lambda it: (server_total(prox[it.regionId], it.obstacleSafetyScore),
                                               it.obstacleSafetyScore)).regionId
    if chosen_id not in regions:
        return parsed                                   # 알 수 없는 regionId: 기존 대체 규칙(첫 후보)에 맡긴다
    chosen = next((it for it in items if it.regionId == chosen_id), None)
    safety = chosen.obstacleSafetyScore if chosen is not None else parsed.obstacleSafetyScore
    total = server_total(prox[chosen_id], safety)
    region = regions[chosen_id]
    inside = is_inside_target_zone(region.centroid, zone.centerX, zone.centerZ, zone.sizeX, zone.sizeZ)
    stars = _baseline_stars(inside, total)
    if chosen_id != parsed.selectedRegionId and chosen is not None:
        reasoning = corrected_reasoning(chosen, inside, stars, total)
    else:
        reasoning = server_reasoning(parsed.reasoning, inside, stars, total)
    return parsed.model_copy(update={
        "selectedRegionId": chosen_id, "centerProximityScore": prox[chosen_id], "obstacleSafetyScore": safety,
        "totalScore": total, "isTargetReached": inside, "stars": stars, "reasoning": reasoning,
    })


def llm_best_candidate(scene: ScenePayload, parsed):
    """LLM이 채점한 후보 중 최고점(동점이면 안전 점수가 높은 쪽). 입력에 없는 regionId는 제외. 없으면 None."""
    items = getattr(parsed, "candidateEvaluations", None) or []
    ids = {r.regionId for r in scene.regions}
    valid = [it for it in items if it.regionId in ids]
    return max(valid, key=lambda it: (it.totalScore, it.obstacleSafetyScore)) if valid else None


def _region_inside(scene: ScenePayload) -> dict:
    if "targetZone" not in scene.model_fields_set:
        return {}
    zone = scene.targetZone
    return {r.regionId: is_inside_target_zone(r.centroid, zone.centerX, zone.centerZ, zone.sizeX, zone.sizeZ)
            for r in scene.regions}


CONTRADICTION_SAFETY_MIN = 60.0    # 진단용: 고위험 객체가 가까운데 이 이상의 안전 점수면 판단-점수 모순으로 본다


def judgment_contradiction_lines(scene: ScenePayload, parsed, used_region_id: str) -> list:
    """LLM 자신의 판단과 안전 점수가 어긋나는 경우를 찾는다 (진단 전용, 결과에는 영향 없음).
    - 후보 채점: 핵심 객체 위험 '높음' + 거리 very_close/close 인데 안전 점수가 CONTRADICTION_SAFETY_MIN 이상
    - 선택한 지지면: 거리 판단에서 위험 '높음' 객체가 very_close/close 인데 최종 안전 점수가 그 이상"""
    risks = {it.objectName: it.risk for it in (getattr(parsed, "riskAssessment", None) or [])}
    region_names = {r.regionId: {d.objectName for d in r.distancesToObjects} for r in scene.regions}
    lines, bad, unknown = [], [], []
    for it in getattr(parsed, "candidateEvaluations", None) or []:
        key = getattr(it, "keyObjectName", None)
        level = getattr(it, "keyObjectDistanceLevel", None)
        if key is None:
            continue                                    # 판단 없는 이전 형식
        if key and it.regionId in region_names and key not in region_names[it.regionId]:
            unknown.append(f"{it.regionId}:{key}")
        if risks.get(key) == "high" and level in ("very_close", "close") and it.obstacleSafetyScore >= CONTRADICTION_SAFETY_MIN:
            bad.append(f"{it.regionId}({key} 높음·{DISTANCE_LABEL.get(level, level)} -> 안전 {it.obstacleSafetyScore:.0f})")
    if bad:
        lines.append(f"[Diag] 후보 판단-점수 모순 {len(bad)}개: {', '.join(bad[:4])}{' …' if len(bad) > 4 else ''}")
    if unknown:
        lines.append(f"[Diag] 거리 목록에 없는 핵심 객체: {', '.join(unknown[:4])}{' …' if len(unknown) > 4 else ''}")
    near_high = [it.objectName for it in (getattr(parsed, "distanceAssessment", None) or [])
                 if it.distanceLevel in ("very_close", "close") and risks.get(it.objectName) == "high"]
    if near_high and parsed.obstacleSafetyScore >= CONTRADICTION_SAFETY_MIN:
        lines.append(f"[Diag] 선택 지지면 판단-점수 모순: {', '.join(near_high)} 위험 높음·가까움인데 안전 점수 {parsed.obstacleSafetyScore:.0f}")
    return lines


def candidate_evaluation_lines(scene: ScenePayload, parsed, used_region_id: str, variant: frozenset = frozenset()) -> list:
    """모든 후보에 대한 LLM 채점(candidateEvaluations)을 요약한다. 선정이 LLM 자신의 최고점과 일치하는지,
    구역 안 후보와 구역 밖 후보의 LLM 점수를 비교한다. 후보 채점이 없는 응답이면 빈 목록."""
    items = getattr(parsed, "candidateEvaluations", None)
    if items is None:
        return []
    if not items:
        return ["[Diag] LLM 후보 채점: (항목 없음)"]

    ids = [r.regionId for r in scene.regions]
    inside = _region_inside(scene)
    zone_txt = lambda rid: "" if rid not in inside else (" 구역 안" if inside[rid] else " 구역 밖")
    scored_ids = {it.regionId for it in items}
    best = llm_best_candidate(scene, parsed)
    by_id = {it.regionId: it for it in items}

    lines = []
    if best is not None:
        same = "일치" if best.regionId == used_region_id else "불일치"
        lines.append(f"[Diag] LLM 후보 채점: {len(scored_ids & set(ids))}/{len(ids)}개 | LLM 최고점: {best.regionId}{zone_txt(best.regionId)} "
                     f"총점 {best.totalScore:.1f} | 선택: {used_region_id}{zone_txt(used_region_id)} -> 최고점과 {same}")
    fmt = lambda it: (f"{it.regionId} 근접 {it.centerProximityScore:.0f}/안전 {it.obstacleSafetyScore:.0f}/총 {it.totalScore:.1f}"
                      if it is not None else "(없음)")
    if inside:
        in_items = [by_id[r] for r in ids if inside.get(r) and r in by_id]
        out_items = [by_id[r] for r in ids if inside.get(r) is False and r in by_id]
        top = lambda xs: max(xs, key=lambda it: (it.totalScore, it.obstacleSafetyScore)) if xs else None
        lines.append(f"[Diag] 구역 안 최고: {fmt(top(in_items))} || 구역 밖 최고: {fmt(top(out_items))}")
    missing = [r for r in ids if r not in scored_ids]
    unknown = sorted(scored_ids - set(ids))
    if missing:
        lines.append(f"[Diag] 채점 누락 후보 {len(missing)}개: {', '.join(missing[:6])}{' …' if len(missing) > 6 else ''}")
    if unknown:
        lines.append(f"[Diag] 입력에 없는 regionId 채점: {', '.join(unknown)}")
    off = [it.regionId for it in items
           if abs(it.totalScore - (it.centerProximityScore * score_weights(variant)[0]
                                   + it.obstacleSafetyScore * score_weights(variant)[1])) > 1.0]
    if off:
        lines.append(f"[Diag] 후보 총점 산술 불일치(±1 초과) {len(off)}/{len(items)}개")
    if inside:
        zone = scene.targetZone
        expected = {r.regionId: proximity_score(r.centroid, zone) for r in scene.regions}
        deviated = [it for it in items if it.regionId in expected and abs(it.centerProximityScore - expected[it.regionId]) > 1.0]
        if deviated:
            sample = ", ".join(f"{it.regionId} {it.centerProximityScore:.0f}(계산 {expected[it.regionId]:.0f})" for it in deviated[:4])
            lines.append(f"[Diag] 근접도가 거리 계산값과 다른 후보 {len(deviated)}/{len(items)}개: {sample}{' …' if len(deviated) > 4 else ''}")
    lines += judgment_contradiction_lines(scene, parsed, used_region_id)
    chosen = by_id.get(used_region_id)
    if chosen is not None and (abs(chosen.totalScore - parsed.totalScore) > 0.5
                               or abs(chosen.obstacleSafetyScore - parsed.obstacleSafetyScore) > 0.5
                               or abs(chosen.centerProximityScore - parsed.centerProximityScore) > 0.5):
        lines.append(f"[Diag] 최종 점수가 선택 후보의 채점과 다름: 채점 {fmt(chosen)} | 최종 근접 {parsed.centerProximityScore:.0f}/"
                     f"안전 {parsed.obstacleSafetyScore:.0f}/총 {parsed.totalScore:.1f}")
    return lines


def distance_assessment_lines(scene: ScenePayload, parsed, sel: dict) -> list:
    """선택 후 작성된 LLM의 거리 판단(distanceAssessment)을 실측 거리와 함께 보여주는 참고 지표.
    distanceAssessment가 없는 응답이면 빈 목록을 반환한다."""
    items = getattr(parsed, "distanceAssessment", None)
    if items is None:
        return []
    region = next((r for r in scene.regions if r.regionId == sel["id"]), None)
    actual = {d.objectName: d.distance for d in region.distancesToObjects} if region is not None else {}
    if not items:
        return ["[Diag] LLM 거리 판단(선택 후 작성): (평가 항목 없음)"]

    def part(it):
        dist = f"{actual[it.objectName]:.2f}m" if it.objectName in actual else "목록에 없음"
        return f"{it.objectName}({dist})={DISTANCE_LABEL.get(it.distanceLevel, it.distanceLevel)}"

    lines = ["[Diag] LLM 거리 판단(선택 후 작성): " + ", ".join(part(it) for it in items)]
    for it in items:
        effect = it.effect.replace("\n", " ").strip()
        if len(effect) > RISK_BASIS_PREVIEW_CHARS:
            effect = effect[:RISK_BASIS_PREVIEW_CHARS] + "…"
        lines.append(f"[Diag]   - {it.objectName}[{DISTANCE_LABEL.get(it.distanceLevel, it.distanceLevel)}]: {effect}")
    missing = [n for n in actual if n not in {it.objectName for it in items}]
    if missing:
        lines.append(f"[Diag] 거리 판단 누락 객체: {', '.join(missing)}")
    return lines


def risk_assessment_lines(scene: ScenePayload, parsed, sel: dict) -> list:
    """선택 전에 작성된 LLM의 객체별 위험 평가(riskAssessment)를 거리/점수와 함께 보여주는 참고 지표.
    riskAssessment가 없는 응답(no-risk-step)이면 빈 목록을 반환한다."""
    items = getattr(parsed, "riskAssessment", None)
    if items is None:
        return []

    assessed = {it.objectName: it for it in items}
    expected = []                                   # 거리 목록에 등장하는 객체 (평가 대상)
    for r in scene.regions:
        for d in r.distancesToObjects:
            if d.objectName not in expected:
                expected.append(d.objectName)

    if not items:
        head = "[Diag] LLM 위험 평가(선택 전 작성): (평가 항목 없음)"
    else:
        head = "[Diag] LLM 위험 평가(선택 전 작성): " + ", ".join(
            f"{it.objectName}={RISK_LABEL.get(it.risk, it.risk)}" for it in items)
    lines = [head]
    for it in items:
        basis = it.basis.replace("\n", " ").strip()
        if len(basis) > RISK_BASIS_PREVIEW_CHARS:
            basis = basis[:RISK_BASIS_PREVIEW_CHARS] + "…"
        lines.append(f"[Diag]   - {it.objectName}[{RISK_LABEL.get(it.risk, it.risk)}]: {basis}")

    # 선택한 지지면의 가까운 객체별 LLM 위험도 + LLM 안전 점수 (위험 평가가 점수에 반영되는지 확인용)
    region = next((r for r in scene.regions if r.regionId == sel["id"]), None)
    if region is not None and region.distancesToObjects:
        nearest = sorted(region.distancesToObjects, key=lambda d: d.distance)[:3]
        parts = []
        for d in nearest:
            it = assessed.get(d.objectName)
            parts.append(f"{d.objectName} {d.distance:.2f}m({RISK_LABEL.get(it.risk, it.risk) if it else '평가 없음'})")
        lines.append(f"[Diag] 선택 지지면의 가까운 객체별 LLM 위험도: {', '.join(parts)} | LLM 안전 점수 {parsed.obstacleSafetyScore:.1f}")

    non_korean = [it.objectName for it in items if not re.search(r"[가-힣]", it.basis)]
    if non_korean:
        lines.append(f"[Diag] 근거가 한국어가 아닌 위험 평가: {', '.join(non_korean)}")

    missing = [n for n in expected if n not in assessed]
    in_scene = set(expected) | {o.objectName for o in scene.objects}
    unknown = [n for n in assessed if n not in in_scene]
    if missing:
        lines.append(f"[Diag] 위험 평가 누락 객체: {', '.join(missing)}")
    if unknown:
        lines.append(f"[Diag] 씬에 없는 이름의 위험 평가: {', '.join(unknown)}")
    return lines


def build_diagnostics(scene: ScenePayload, parsed: LLMPlacementEvaluation, used_region_id: str,
                      ablation: frozenset = frozenset(), variant: frozenset = frozenset()) -> list:
    """LLM의 선택/보고 점수를 baseline과 비교한 참고 지표 문장 목록을 만든다."""
    if not scene.regions:
        return []
    condition = f"[Diag] 입력 조건: {describe_ablation(ablation)}, prompt-variant={describe_prompt_variant(variant)}"
    if "targetZone" not in scene.model_fields_set:
        return [condition, "[Diag] payload에 targetZone이 없어 baseline 비교를 생략합니다."]

    semantic_index = build_semantic_index(scene)
    scored = [_baseline_scores(r, scene, semantic_index, variant) for r in scene.regions]
    by_id = {sc["id"]: sc for sc in scored}
    ranking = sorted(scored, key=lambda sc: sc["total"], reverse=True)
    best = ranking[0]
    sel = by_id[used_region_id]
    rank = ranking.index(sel) + 1
    n_inside = sum(sc["inside"] for sc in scored)
    zone_txt = lambda sc: "구역 안" if sc["inside"] else "구역 밖"

    sized_objects = sum(1 for o in scene.objects if _known_size(o.sizeMeters))
    target_sized = scene.targetObject is not None and _known_size(scene.targetObject.sizeMeters)
    scale_txt = (f"지지면 {sum(1 for sup in scene.supports if _known_size(sup.sizeMeters))}개, "
                 f"객체 크기 {sized_objects}/{len(scene.objects)}개, 목표 물체 크기 {'있음' if target_sized else '없음'}")
    lines = [
        condition,
        f"[Diag] 공간 규모 데이터(Unity 전송): {scale_txt}" + (" -> 프롬프트의 [공간 규모] 섹션 포함" if describe_scale(scene, variant) else " -> 섹션 생략(크기 데이터 없음)"),
        f"[Diag] 후보 {len(scored)}개 (구역 안 {n_inside}개) | 선택: {sel['id']} ({zone_txt(sel)}, baseline 순위 {rank}/{len(scored)}, 구역 중심까지 {sel['dist_center']:.2f}m)",
        f"[Diag] 선택 지지면의 가까운 객체: {', '.join(sel['nearest']) if sel['nearest'] else '(거리 목록 없음)'}",
        f"[Diag] baseline(거리 공식, 참고) -> 근접도 {sel['center']:.1f} / 안전 {sel['safety']:.1f} / 총점 {sel['total']:.1f} / 별 {sel['stars']}"
        f"  ||  LLM 보고 -> 근접도 {parsed.centerProximityScore:.1f} / 안전 {parsed.obstacleSafetyScore:.1f} / 총점 {parsed.totalScore:.1f} / 별 {parsed.stars}",
        f"[Diag] baseline 대비 차이(LLM-baseline): 근접도 {parsed.centerProximityScore - sel['center']:+.1f}"
        f" / 안전 {parsed.obstacleSafetyScore - sel['safety']:+.1f} / 총점 {parsed.totalScore - sel['total']:+.1f}",
        f"[Diag] baseline 최고점: {best['id']} ({zone_txt(best)}) 총점 {best['total']:.1f} | 선택과 {'동일' if best['id'] == sel['id'] else '다름'}",
    ]

    analysis = analyze_reasoning(parsed.reasoning, ablation)
    if "semantic" in ablation:
        target_txt = "제공 안 함"
    else:
        target_txt = f"언급 [{', '.join(analysis['target_mentioned'])}] / 미언급 [{', '.join(analysis['target_missing'])}]"
        if analysis["ambiguous"]:
            target_txt += f" / 대상 불명 [{', '.join(analysis['ambiguous'])}]"
    context_txt = "제공 안 함" if analysis["context"] is None else ("예" if analysis["context"] else "아니오")
    lines.append(f"[Diag] 이유 문장 분석(키워드 기반 추정) - 목표 물체 속성: {target_txt}")
    lines.append(f"[Diag] 이유 문장 분석(키워드 기반 추정) - 공간 맥락 언급: {context_txt} | 주변 객체 이름/유형 언급: [{', '.join(analysis['neighbors'])}]")
    leaked = english_words(parsed.reasoning)
    if leaked:
        lines.append(f"[Diag] 이유 문장에 노출된 영어 단어: {', '.join(leaked)}")

    lines += risk_assessment_lines(scene, parsed, sel)
    lines += candidate_evaluation_lines(scene, parsed, used_region_id, variant)
    lines += distance_assessment_lines(scene, parsed, sel)

    # 시스템 오류: 존재하지 않는 regionId (경고가 아니라 실제 오류)
    if parsed.selectedRegionId not in by_id:
        lines.append(f"[Diag] 오류: LLM이 존재하지 않는 regionId('{parsed.selectedRegionId}')를 반환하여 '{used_region_id}'로 대체되었습니다")
    return lines


def log_diagnostics(scene: ScenePayload, parsed: LLMPlacementEvaluation, used_region_id: str,
                    ablation: frozenset = frozenset(), variant: frozenset = frozenset()) -> None:
    """진단 로그를 출력한다. 어떤 경우에도 평가 흐름에 영향을 주지 않는다."""
    if not DIAGNOSTICS_ENABLED:
        return
    try:
        for line in build_diagnostics(scene, parsed, used_region_id, ablation, variant):
            print(line)
    except Exception as e:  # noqa: BLE001 - 진단 실패가 평가를 막으면 안 된다
        print(f"[Diag] 진단 로그 생성 실패: {e}")


# -------------------------------------------------------------
# 실험 기록 (연구용. 기본은 꺼짐)
#   환경변수 PLACEMENT_LOG_FILE=experiment_logs/run1.jsonl : 평가 1회마다 JSON 한 줄을 이 파일에 추가한다.
#   출력 전용이며 평가 결과에는 영향이 없다. 쓰기에 실패해도 평가는 계속된다.
#   tools/summarize_experiments.py로 거리별 요약표를 만들 수 있다.
# -------------------------------------------------------------
def experiment_log_path() -> str:
    return os.getenv("PLACEMENT_LOG_FILE", "").strip()


def log_scene_enabled() -> bool:
    """PLACEMENT_LOG_SCENE=1: 실험 기록에 장면 데이터(Unity payload)를 함께 남긴다.
    tools/replay_experiments.py가 같은 장면을 다른 조건(이전 판단, 맥락·속성 제거 등)으로 다시 평가할 때 쓴다."""
    return os.getenv("PLACEMENT_LOG_SCENE", "").strip().lower() in ("1", "true", "yes", "on")


REPLAY_TAG = {}     # 재평가 도구가 설정: 기록에 원본 장면의 출처를 남긴다 (게임 플레이 중에는 비어 있음)


def build_experiment_record(scene: ScenePayload, parsed, used_region_id: str,
                            ablation: frozenset = frozenset(), variant: frozenset = frozenset(),
                            llm_selected_id: str = None, llm_reasoning: str = None,
                            llm_reported: tuple = None) -> dict:
    """평가 1회의 입력 조건, 선택, 점수, 위험·거리 판단을 한 개의 dict로 정리한다."""
    semantic_index = build_semantic_index(scene)
    region = next((r for r in scene.regions if r.regionId == used_region_id), None)
    nearest = sorted(region.distancesToObjects, key=lambda d: d.distance)[:3] if region is not None else []
    risks = {it.objectName: it for it in (getattr(parsed, "riskAssessment", None) or [])}
    levels = {it.objectName: it for it in (getattr(parsed, "distanceAssessment", None) or [])}

    def nearby(d):
        sem = semantic_index.get(d.objectName)
        risk, level = risks.get(d.objectName), levels.get(d.objectName)
        item = {"name": d.objectName, "objectType": sem.objectType if sem is not None else None,
                "distance": round(d.distance, 3), "risk": risk.risk if risk else None,
                "distanceLevel": level.distanceLevel if level else None}
        item.update(relative_distance(scene, region, d.distance))
        return item

    record = {
        "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
        "model": active_model(), "temperature": active_temperature(),
        "fingerprint": prompt_fingerprint(),
        "ablation": sorted(ablation), "variant": sorted(variant),
        "stageId": scene.stageId, "regionCount": len(scene.regions),
        "context": {"spatialContext": scene.meta.spatialContext, "activityContext": scene.meta.activityContext},
        "selectedRegionId": used_region_id,
        "nearest": [nearby(d) for d in nearest],
        "riskAssessment": [{"name": it.objectName, "risk": it.risk} for it in risks.values()],
        "distanceAssessment": [{"name": it.objectName, "level": it.distanceLevel} for it in levels.values()],
        "centerProximityScore": parsed.centerProximityScore, "obstacleSafetyScore": parsed.obstacleSafetyScore,
        "totalScore": parsed.totalScore, "stars": parsed.stars, "isTargetReached": parsed.isTargetReached,
        "reasoning": parsed.reasoning,
        "englishWordsInReasoning": english_words(parsed.reasoning),
    }
    candidates = getattr(parsed, "candidateEvaluations", None)
    if candidates is not None:
        inside = _region_inside(scene)
        best = llm_best_candidate(scene, parsed)
        record["candidateEvaluations"] = [
            {"regionId": it.regionId, "keyObject": getattr(it, "keyObjectName", None),
             "keyLevel": getattr(it, "keyObjectDistanceLevel", None), "center": it.centerProximityScore,
             "safety": it.obstacleSafetyScore, "total": it.totalScore, "inside": inside.get(it.regionId)} for it in candidates]
        record["judgmentContradictions"] = len(judgment_contradiction_lines(scene, parsed, used_region_id))
        record["llmBestRegionId"] = best.regionId if best is not None else None
        record["selectedIsLLMBest"] = best is not None and best.regionId == used_region_id
    if llm_selected_id is not None:
        record["llmSelectedRegionId"] = llm_selected_id
        record["selectionCorrected"] = llm_selected_id != used_region_id
    if llm_reasoning is not None and llm_reasoning != parsed.reasoning:
        record["llmReasoning"] = llm_reasoning
    if llm_reported is not None:
        record["llmReported"] = {"center": llm_reported[0], "safety": llm_reported[1],
                                 "total": llm_reported[2], "stars": llm_reported[3]}
    if "targetZone" in scene.model_fields_set and region is not None:
        zone = scene.targetZone
        record["insideTargetZone"] = is_inside_target_zone(region.centroid, zone.centerX, zone.centerZ, zone.sizeX, zone.sizeZ)
        scored = [_baseline_scores(r, scene, semantic_index, variant) for r in scene.regions]
        base = next(sc for sc in scored if sc["id"] == used_region_id)
        record["baseline"] = {"center": round(base["center"], 1), "safety": round(base["safety"], 1),
                              "total": round(base["total"], 1), "stars": base["stars"]}
    return record


def write_experiment_record(scene: ScenePayload, parsed, used_region_id: str,
                            ablation: frozenset = frozenset(), variant: frozenset = frozenset(),
                            llm_selected_id: str = None, llm_reasoning: str = None,
                            llm_reported: tuple = None) -> None:
    """PLACEMENT_LOG_FILE이 설정된 경우에만 기록한다. 어떤 경우에도 평가 흐름에 영향을 주지 않는다."""
    path = experiment_log_path()
    if not path:
        return
    try:
        record = build_experiment_record(scene, parsed, used_region_id, ablation, variant, llm_selected_id,
                                         llm_reasoning, llm_reported)
        folder = os.path.dirname(os.path.abspath(path))
        os.makedirs(folder, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception as e:  # noqa: BLE001 - 기록 실패가 평가를 막으면 안 된다
        print(f"[Log] 실험 기록 실패: {e}")


# -------------------------------------------------------------
# LLM 기반 공간 평가
# -------------------------------------------------------------
def response_model():
    """응답 스키마. 기본은 riskAssessment가 맨 앞에 있는 LLMPlacementEvaluation, no-risk-step 변형은 이전 스키마."""
    variant = active_prompt_variants()
    if object_mode_enabled(variant):
        if safety_first_enabled(variant):          # 위험 판단만 (맥락 판단은 따로 묻는다: request_context_fits)
            return LLMContextJudgment
        if context_score_enabled(variant):
            return LLMContextFitJudgment
        if affordance_enabled(variant):
            return LLMAffordanceJudgment
        return LLMContextJudgment if context_judgment_enabled(variant) else LLMObjectJudgment
    if "no-risk-step" in variant:
        return LLMPlacementEvaluationLegacy
    distance = "no-distance-step" not in variant
    if candidate_step_enabled(variant):
        if not candidate_judgment_enabled(variant):
            return LLMPlacementEvaluationPlainCandidates if distance else LLMPlacementEvaluationPlainCandidatesNoDistance
        return LLMPlacementEvaluation if distance else LLMPlacementEvaluationCandidateNoDistance
    return LLMPlacementEvaluationNoCandidate if distance else LLMPlacementEvaluationNoDistance


def describe_response_schema() -> str:
    model = response_model()
    if safety_first_enabled(active_prompt_variants()):
        return ("1) targetJudgment(컵의 가장자리 민감도) + objectJudgments(물건별 위험 종류·정도·필요 거리·작업 공간), "
                "2) 따로 묻는 맥락 판단(물건별 contextFit) -> 서버가 정책 표·정책 거리로 후보를 거른 뒤 허용 후보 안에서 가중합")
    if model is LLMContextFitJudgment:
        return ("targetJudgment(컵의 가장자리 민감도) + objectJudgments(물건별 위험 종류·정도·필요 거리·작업 공간·맥락 적합도) "
                "-> 서버가 후보마다 적용 (하드 제약 + 근접도·안전·맥락 가중합)")
    if model is LLMAffordanceJudgment:
        return ("targetJudgment(컵의 가장자리 민감도) + objectJudgments(물건별 위험 종류·정도·필요 거리·작업 공간·함께 쓰는 관계) "
                "-> 서버가 후보마다 적용")
    if model is LLMContextJudgment:
        return ("targetJudgment(컵의 가장자리 민감도) + objectJudgments(물건별 위험 종류·정도·필요 거리·작업 공간) "
                "-> 서버가 후보마다 적용")
    if model is LLMObjectJudgment:
        return "objectJudgments(물건별 위험 정도·필요 거리 판단) -> 서버가 후보마다 적용"
    if model is LLMPlacementEvaluationLegacy:
        return "legacy (riskAssessment 없음)"
    parts = ["riskAssessment 우선"]
    if "candidateEvaluations" in model.model_fields:
        item_type = getattr(model.model_fields["candidateEvaluations"].annotation, "__args__", (None,))[0]
        judged = item_type is JudgedCandidateEvaluation
        parts.append("candidateEvaluations(전 후보 채점 후 최고점 선정" + (", 후보별 핵심 객체·거리 판단 먼저)" if judged else ")"))
    if "distanceAssessment" in model.model_fields:
        parts.append("distanceAssessment(거리 판단)")
    return " + ".join(parts)


LAST_LLM_STATS = {}     # 직전 LLM 호출의 응답 시간(초)과 토큰 수 (진단·실험 기록용)


async def request_llm_evaluation(system_prompt: str, user_prompt: str) -> LLMPlacementEvaluation:
    """OpenAI Structured Outputs API를 호출하여 LLM 평가 결과를 반환한다. 응답 시간과 토큰 수를 LAST_LLM_STATS에 남긴다."""
    started = time.perf_counter()
    completion = await client.beta.chat.completions.parse(
        model=active_model(),
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ],
        response_format=response_model(),
        temperature=active_temperature()
    )
    usage = getattr(completion, "usage", None)
    LAST_LLM_STATS.clear()
    LAST_LLM_STATS.update({
        "seconds": round(time.perf_counter() - started, 2),
        "inputTokens": getattr(usage, "prompt_tokens", None),
        "outputTokens": getattr(usage, "completion_tokens", None),
    })
    return completion.choices[0].message.parsed


async def evaluate_puzzle_stage_with_llm(data: dict, scene: ScenePayload = None) -> dict:
    """
    1) LLM이 후보 Region 중 하나를 선택하고 점수/설명을 생성 (SpatialContext/ObjectSemantic을 프롬프트에 반영)
    2) 서버가 선택된 Region의 centroid 좌표를 주입 (Coordinate Injection)
    3) 서버가 TargetZone 경계를 재검증하여 isTargetReached 확정
    scene: main에서 이미 검증한 ScenePayload. 없으면 data에서 파싱한다.
    """
    if scene is None:
        scene = parse_scene_payload(data)
    payload = data.get("payload", data)
    regions = payload.get("regions", [])
    target_zone = payload.get("targetZone", {})

    if not regions:
        return {"status": "fail", "reason": "No regions found"}

    target_cx, target_cz, target_sx, target_sz = parse_target_zone(target_zone)

    ablation = active_ablations()      # 연구용: LLM 입력에서 제외할 항목 (기본값: 없음)
    variant = active_prompt_variants()   # 연구용: 프롬프트 변형 (기본값: 없음)
    if object_mode_enabled(variant) and "targetZone" in scene.model_fields_set:
        return await evaluate_with_object_judgment(scene, regions, ablation, variant)
    system_prompt = build_system_prompt(target_cx, target_cz, target_sx, target_sz, scene, ablation, variant)
    user_prompt = build_user_prompt(scene, ablation, variant)

    parsed = await request_llm_evaluation(system_prompt, user_prompt)

    # 선택·점수 확정
    #   현재 방식: 서버가 총점(서버 근접도*0.3 + LLM 안전*0.7)과 별(기준표)을 정하고 총점 최고 후보를 쓴다.
    #   이전 방식 변형(llm-proximity 등): LLM 총점 최고 후보를 쓰고 점수·별은 LLM 값.
    llm_selected_id = parsed.selectedRegionId
    llm_reasoning = parsed.reasoning
    llm_reported = (parsed.centerProximityScore, parsed.obstacleSafetyScore, parsed.totalScore, parsed.stars)
    if server_scoring_enabled(variant, scene):
        parsed = apply_server_scoring(scene, parsed, best_enforcement_enabled(variant))
        if DIAGNOSTICS_ENABLED:
            if parsed.selectedRegionId != llm_selected_id:
                print(f"[Diag] 선택 보정(서버 집행): LLM 선택 {llm_selected_id} -> 서버 총점 최고 {parsed.selectedRegionId}")
            if (abs(llm_reported[2] - parsed.totalScore) > 0.05 or llm_reported[3] != parsed.stars):
                print(f"[Diag] 서버 채점: LLM 보고 총점 {llm_reported[2]:.1f}/별 {llm_reported[3]} -> "
                      f"총점 {parsed.totalScore:.1f}(근접 {parsed.centerProximityScore:.1f} 서버, 안전 {parsed.obstacleSafetyScore:.0f} LLM)/별 {parsed.stars}")
    elif best_enforcement_enabled(variant):
        parsed = enforce_llm_best_candidate(scene, parsed)
        if parsed.selectedRegionId != llm_selected_id and DIAGNOSTICS_ENABLED:
            print(f"[Diag] 선택 보정(서버 집행): LLM 선택 {llm_selected_id} -> LLM 채점 최고점 {parsed.selectedRegionId}")

    # LLM이 선택한 regionId에 해당하는 유니티 실제 중심 좌표(centroid) 주입 (허공 착지 방지)
    selected_region, target_pos = inject_coordinates(regions, parsed.selectedRegionId)
    log_diagnostics(scene, parsed, selected_region.get("regionId", ""), ablation, variant)   # 출력 전용 (동작 영향 없음)
    write_experiment_record(scene, parsed, selected_region.get("regionId", ""), ablation, variant,
                            llm_selected_id=llm_selected_id, llm_reasoning=llm_reasoning,
                            llm_reported=llm_reported)   # 출력 전용 (기본 꺼짐)

    # 물리적 TargetZone 진입 여부 검증 (LLM 판정 AND 서버 경계 검사)
    is_target_reached = (
        is_inside_target_zone(target_pos, target_cx, target_cz, target_sx, target_sz)
        and parsed.isTargetReached
    )

    result = StageEvaluationResult(
        status="success",
        selectedRegionId=selected_region.get("regionId", ""),
        targetPlacementPos=target_pos,
        isTargetReached=is_target_reached,
        metrics=StageMetrics(
            centerProximityScore=round(parsed.centerProximityScore, 1),
            obstacleSafetyScore=round(parsed.obstacleSafetyScore, 1),
        ),
        totalScore=round(parsed.totalScore, 1),
        stars=parsed.stars if is_target_reached else 0,
        reasoning=parsed.reasoning,
    )
    return result.model_dump()



# =============================================================
# 물건별 판단 방식 (기본)
#   LLM: 평가 대상 물건마다 위험 정도(low/medium/high)와 필요한 거리(none/small/medium/large)를 판단한다.
#        장면 전체(목표 물체 속성, 공간 맥락, 다른 물건들)를 보고 판단한다. 위치·점수·좌표는 답하지 않는다.
#   서버: 그 판단을 각 후보 지지면에서 물건까지의 실제 거리(Unity 측정)에 고정 규칙으로 적용한다.
#     물건 하나의 감점 = MAX_PENALTY[위험] * max(0, 1 - 거리 / CLEARANCE_M[필요 거리])
#     안전 = 100 * 곱(1 - 감점/100)          (모든 물건이 함께 반영되고, 위험이 겹칠수록 낮아짐)
#     총점 = 근접도 * 0.3 + 안전 * 0.7, 총점 최고 후보 선택, 별은 기준표
# =============================================================
CLEARANCE_M = {"none": 0.0, "small": 0.3, "medium": 0.6, "large": 1.0}
MAX_PENALTY = {"low": 20.0, "medium": 50.0, "high": 90.0}
CLEARANCE_LABEL = {"none": "필요 없음", "small": "조금", "medium": "보통", "large": "많이"}

# 다요인 판단 (기본)에서 더해지는 서버 규칙. 판단은 LLM, 아래 수치의 적용은 서버가 한다.
#   작업 공간: 물건의 플레이어 쪽(월드 -Z, 물건을 돌려도 바뀌지 않음)에 폭 = 물건 폭(돌린 뒤 X 폭) + 양옆 WORK_AREA_SIDE_M,
#     깊이 = WORK_AREA_DEPTH_M인 직사각형.
#     감점 = WORK_AREA_PENALTY * max(0, 1 - 직사각형 밖 거리 / WORK_AREA_SOFT_M)   (안이면 최대 감점)
#   가장자리: 컵 후보 자리에서 지지면 가장자리까지의 거리.
#     감점 = EDGE_PENALTY * max(0, 1 - 가장자리 거리 / EDGE_MARGIN_M)
#   안전 = 100 * 곱(1 - 물건 거리 감점/100) * 곱(1 - 작업 공간 감점/100) * (1 - 가장자리 감점/100)
WORK_AREA_DEPTH_M = {"none": 0.0, "small": 0.2, "large": 0.35}
WORK_AREA_PENALTY = {"none": 0.0, "small": 30.0, "large": 50.0}
WORK_AREA_SIDE_M = 0.05
WORK_AREA_SOFT_M = 0.1
EDGE_MARGIN_M = {"low": 0.0, "medium": 0.15, "high": 0.25}
EDGE_PENALTY = {"low": 0.0, "medium": 15.0, "high": 25.0}
#   물건 가장자리 감점 (플레이어가 놓은 물건, 2차 테스트 피드백): 물건 바깥면에서 지지면 가장자리까지의 여유 m.
#     m >= OBJECT_EDGE_SAFE_M이면 0, 0 <= m < OBJECT_EDGE_SAFE_M이면 0 ~ OBJECT_EDGE_NEAR_FRAC,
#     밖으로 걸치면(m < 0) OBJECT_EDGE_NEAR_FRAC ~ 1 (물건 중심이 가장자리에 닿으면 1).
#     좁고 높은 물건(높이 >= 바닥 짧은 변 * OBJECT_TALL_RATIO)은 1배, 그 외는 OBJECT_LOW_WEIGHT배.
#     감점 = OBJECT_EDGE_POINTS * 가장 나쁜 물건의 (비율 * 배율). 모든 후보에 같으므로 자리 선택은 바꾸지 않고 총점(별)만 깎는다.
OBJECT_EDGE_SAFE_M = 0.1
OBJECT_EDGE_NEAR_FRAC = 0.3
OBJECT_EDGE_POINTS = 15.0
OBJECT_TALL_RATIO = 1.5
OBJECT_LOW_WEIGHT = 0.6
# 함께 쓰는 관계 (PLACEMENT_PROMPT_VARIANT=affordance). 판단은 LLM, 아래 수치의 적용은 서버가 한다.
#   relation이 nearby인 물건은 목표 물체와 함께 쓰므로 가까이 있어야 자연스럽다.
#   가까운 범위의 끝 = 필요 거리(CLEARANCE_M) + 물건 크기의 절반(긴 변) + NEARBY_RANGE_M  (거리는 물건 중심까지)
#   물건 하나의 감점 = NEARBY_PENALTY * min(1, max(0, 거리 - 범위 끝) / NEARBY_SOFT_M)   (범위 안이면 0, 멀어질수록 최대까지)
#   함께 쓰는 물건이 여럿이면 그중 가장 작은 감점 하나만 쓴다 (하나라도 가까이 있으면 감점 없음. 예: 트레이가 두 개면 한쪽 옆이면 된다)
#   안전 점수에 다른 감점과 같이 곱한다: 안전 *= (1 - 감점/100)
NEARBY_RANGE_M = 0.35
NEARBY_SOFT_M = 0.3
NEARBY_PENALTY = 20.0
RELATION_LABEL = {"none": "관계없음", "nearby": "함께 씀 (가까이)"}
# 맥락 적합도 (PLACEMENT_PROMPT_VARIANT=context-score). 판단은 LLM(위치 없이 관계만), 거리 적용은 서버가 한다.
#   간격 = 물건 중심까지 거리 - 물건 크기의 절반(긴 변)   (물건 가장자리에서 컵 자리까지의 대략적인 빈 거리)
#   attract_close: 간격 0~0.2 m, attract_reach: 0.1~0.45 m 안이면 1, 벗어나면 CONTEXT_FIT_SOFT_M에 걸쳐 0까지
#     위험이 우선이다: 필요 거리(CLEARANCE_M)가 범위 시작보다 멀면 범위를 필요 거리 바깥으로 민다 (폭은 그대로).
#     예: 업무 중 노트북(필요 거리 1.0 m, 끌림)은 '위험 거리 바깥에서 가장 가까운 곳'이 가장 잘 맞는다.
#   avoid: 간격이 CONTEXT_AVOID_M 이상이면 1, 가까울수록 0까지 (간격 / CONTEXT_AVOID_M)
#   맥락 적합도 = 100 x (끌림 물건 중 가장 잘 맞는 값, 없으면 1) x (피함 물건 중 가장 나쁜 값, 없으면 1)
#   총점 = 근접도 x w1 + 안전 x w2 + 맥락 적합도 x w3   (기본 0.3/0.5/0.2, PLACEMENT_SCORE_WEIGHTS="0.3,0.5,0.2")
# 하드 제약: 위험 '높음' 물건까지의 거리가 그 물건 필요 거리의 HARD_EXCLUDE_RATIO 미만인 후보는 선택하지 않는다
#   (가중합에서 맥락 점수가 높은 위험한 자리가 뽑히지 않게). 모든 후보가 제외되면 제약 없이 고른다 (기록에 표시).
CONTEXT_FIT_RANGE_M = {"attract_close": (0.0, 0.2), "attract_reach": (0.1, 0.45)}
CONTEXT_AVOID_M = 0.5
CONTEXT_AVOID_POLICY_M = 0.3   # 정책 물건의 피함: 정책 거리 D 밖에서 이만큼 더 떨어지면 만족 (가운데 목표에서도 닿을 수 있는 거리)
CONTEXT_FIT_SOFT_M = 0.25
CONTEXT_SCORE_WEIGHTS = (0.3, 0.5, 0.2)
HARD_EXCLUDE_RATIO = 0.5
# 안전 우선 (PLACEMENT_PROMPT_VARIANT=safety-first, 이 브랜치의 기본)
#   정책 물건: 서버 지식(ontology.py)의 정책 관계(liquid_exposure)로 물건 종류(ObjectSemantic.objectType)에서 정한다. LLM 판단(hazardType)은 쓰지 않는다
#     (같은 휴대폰이 장면에 따라 파손 위험으로 판단되어 정책에서 빠지는 문제, 재평가 M). 목표 물체에 액체가 있을 때만 적용한다.
#     hazardType은 설명과 정책 밖 물건의 부드러운 감점에만 쓴다.
#   정책 거리 D (기본 0.8 m, PLACEMENT_SAFETY_DISTANCE): 프로젝트가 정한 안전 정책값이다. 실제 사고 확률이 아니다.
#     1.0 m에서는 가운데 목표 스테이지가 풀리지 않고, 0.6 m에서는 고정 노트북 스테이지가 2★까지라 절충값 0.8 m를 쓴다.
#   후보 등급: 모든 정책 물건까지 D 이상 = ALLOWED, 하나라도 D 미만 = RISKY, 하나라도 D x 0.5 미만 = FORBIDDEN.
#   선택: ALLOWED 후보만. RISKY는 위험 완화 조건(뚜껑 등)이 확인될 때만 예외로 검토하는데, 그런 데이터가 아직 없어 예외는 없다.
#   ALLOWED 후보 안에서 총점 = 근접도 x w1 + 안전(정책 물건 제외: 다른 물건 거리·작업 공간·가장자리) x w2 + 맥락 적합도 x w3.
#   ALLOWED 후보가 없으면 컵을 놓지 않는다 (noSafePlacement).
SAFETY_DISTANCE_M = 0.8
SAFETY_FORBID_RATIO = 0.5
# 정책 물건과 같은 용도의 음료 용기는 서버 지식(ontology.py)의 클래스와 관계로 정한다 (docs/ontology.md).
# 점수 쌓기 방식 (PLACEMENT_PROMPT_VARIANT=additive-score, safety-first와 함께, 비교 조건)
#   100에서 감점을 곱해 깎는 대신, 항목마다 배점 안에서 얻은 점수를 더한다 (배점 합 = 100, 따로 정규화하지 않음).
#   주변 물건 거리 (기본 absolute-worst): 물건마다 충족도 1 - (위험 비중 / 3) x (1 - min(1, 실제 거리 / 필요 거리)),
#     위험 비중 낮음 1 / 중간 2 / 높음 3, 그중 가장 낮은 값 (가장 위험한 부족). 다른 합치기는 additive_distance_mode().
#     필요 거리가 0인 물건과 정책 물건(정책 거리 필터로 따로 거름)은 넣지 않는다. 넣을 물건이 없으면 만점.
#   작업 공간: 1 - (가장 많이 침범한 물건의 침범 정도), 가장자리: 1 - (여유 부족 정도). 근접도·맥락은 0~100을 배점 비율로.
#   보상성(한 항목의 부족을 다른 항목이 메움)은 있지만, 액체 취약 물건과의 거리는 정책 거리 필터가 먼저 거른다.
ADDITIVE_POINTS = {"proximity": 30.0, "distance": 30.0, "work": 10.0, "edge": 10.0, "context": 20.0}
RISK_WEIGHT = {"low": 1.0, "medium": 2.0, "high": 3.0}
TIER_LABEL = {"ALLOWED": "허용", "RISKY": "위험", "FORBIDDEN": "금지"}
CONTEXT_FIT_LABEL = {"attract_close": "끌림 (바로 옆)", "attract_reach": "끌림 (손 닿는 곳)", "neutral": "무관", "avoid": "피함"}
HAZARD_LABEL = {"electrical": "침수·전기", "heat": "열", "breakage": "충돌·파손", "spill": "젖음·오염", "none": "없음"}
WORK_AREA_LABEL = {"none": "필요 없음", "small": "조금", "large": "넓게"}
EDGE_LABEL = {"low": "낮음", "medium": "중간", "high": "높음"}


def judged_object_names(scene: ScenePayload) -> list:
    """평가 대상 물건: 후보 지지면의 거리 목록에 나오는 물건 (이름순, 중복 없음).
    거리 목록은 가까운 순이라 등장 순서가 배치마다 바뀐다. 이름순으로 고정해야 같은 물건 구성이면
    LLM 입력(프롬프트)이 같아져 판단이 위치에 흔들리지 않고 판단 캐시도 맞는다."""
    return sorted({d.objectName for r in scene.regions for d in r.distancesToObjects})


def object_penalty(judgment, distance: float) -> float:
    clearance = CLEARANCE_M.get(judgment.requiredClearance, 0.0)
    if clearance <= 0.0:
        return 0.0
    return MAX_PENALTY.get(judgment.risk, 0.0) * max(0.0, 1.0 - distance / clearance)


def region_safety(region, judgments: dict, skip: frozenset = frozenset()) -> tuple:
    """(안전 점수, [(물건 이름, 거리, 감점)]) — 판단이 없는 물건은 감점하지 않는다 (진단에 표시).
    skip의 물건은 감점 내역(details)에는 남기되 안전 점수에는 곱하지 않는다 (safety-first: 정책 거리로 따로 거른 전자기기)."""
    safety, details = 100.0, []
    for d in region.distancesToObjects:
        j = judgments.get(d.objectName)
        if j is None:
            continue
        penalty = object_penalty(j, d.distance)
        details.append((d.objectName, d.distance, penalty))
        if d.objectName not in skip:
            safety *= (1.0 - penalty / 100.0)
    return round(safety, 1), details


def footprint_half(obj) -> tuple:
    """물건 바닥의 월드 X·Z 반폭 (m). 물건 자체 크기를 수직축 회전만큼 돌린 직사각형을 감싸는 축 정렬 상자."""
    yaw = math.radians(obj.yawDegrees or 0.0)
    w, d = obj.sizeMeters.x / 2, obj.sizeMeters.z / 2
    c, s = abs(math.cos(yaw)), abs(math.sin(yaw))
    return w * c + d * s, w * s + d * c


def work_area_penalty(judgment, obj, point) -> float:
    """물건의 플레이어 쪽(월드 -Z) 작업 공간에 컵 후보 자리가 걸리면 감점. 판단이 없거나 물건의 크기를 모르면 0.
    물건을 돌려도 작업 공간은 플레이어 쪽에 있다 (2차 테스트 피드백)."""
    level = getattr(judgment, "workArea", "none")
    depth = WORK_AREA_DEPTH_M.get(level, 0.0)
    if depth <= 0.0 or obj is None or not _known_size(obj.sizeMeters):
        return 0.0
    ex, ez = footprint_half(obj)
    lx, lz = point.x - obj.position.x, point.z - obj.position.z
    half_w = ex + WORK_AREA_SIDE_M
    front = -ez                                            # 물건의 플레이어 쪽 면 (-Z)
    out_x = max(0.0, abs(lx) - half_w)
    out_z = max(0.0, (front - depth) - lz, lz - front)
    outside = math.hypot(out_x, out_z)
    return WORK_AREA_PENALTY.get(level, 0.0) * max(0.0, 1.0 - outside / WORK_AREA_SOFT_M)


def nearby_limit(judgment, obj) -> float:
    """함께 쓰는 물건의 가까운 범위 끝 (물건 중심까지의 거리, m)."""
    half = max(obj.sizeMeters.x, obj.sizeMeters.z) / 2 if obj is not None and _known_size(obj.sizeMeters) else 0.0
    return CLEARANCE_M.get(judgment.requiredClearance, 0.0) + half + NEARBY_RANGE_M


def nearby_penalty(judgment, obj, distance: float) -> float:
    """함께 쓰는 물건(relation=nearby)에서 너무 멀면 감점. 관계를 판단하지 않았거나 관계가 없으면 0."""
    if getattr(judgment, "relation", "none") != "nearby":
        return 0.0
    over = max(0.0, distance - nearby_limit(judgment, obj))
    return NEARBY_PENALTY * min(1.0, over / NEARBY_SOFT_M)


def context_score_weights() -> tuple:
    """맥락 적합도 방식의 (근접도, 안전, 맥락) 가중치. PLACEMENT_SCORE_WEIGHTS로 바꿀 수 있다 (합이 1이 아니면 1로 맞춤)."""
    raw = os.getenv("PLACEMENT_SCORE_WEIGHTS", "").replace(" ", "")
    try:
        values = tuple(float(v) for v in raw.split(",")) if raw else CONTEXT_SCORE_WEIGHTS
        if len(values) != 3 or any(v < 0 for v in values) or sum(values) <= 0:
            raise ValueError
    except ValueError:
        print(f"[Server Warning] PLACEMENT_SCORE_WEIGHTS='{raw}'를 읽을 수 없어 기본값 {CONTEXT_SCORE_WEIGHTS}를 씁니다.")
        values = CONTEXT_SCORE_WEIGHTS
    total = sum(values)
    return tuple(round(v / total, 4) for v in values)


def object_gap(obj, distance: float) -> float:
    """물건 가장자리에서 컵 자리까지의 대략적인 간격 (중심 거리 - 긴 변의 절반). 크기를 모르면 중심 거리."""
    half = max(obj.sizeMeters.x, obj.sizeMeters.z) / 2 if obj is not None and _known_size(obj.sizeMeters) else 0.0
    return max(0.0, distance - half)


def effective_context_fit(judgment, obj, target=None) -> str:
    """서버 규칙으로 거른 맥락 적합도. LLM의 끌림 판단 중 다음은 무관(neutral)으로 본다.
    - 위험 높음인 물건: 위험이 우선이고, 필요 거리(1.0 m) 밖으로 끌어당기면 위험물을 치울수록 감점되는 역효과가 난다.
    - 목표 물체와 같은 용도(둘 다 액체가 든 용기, 예: 커피컵과 텀블러): 함께 쓰는 물건이 아니다
      (프롬프트로 막아도 gpt-4o-mini가 계속 끌림으로 판단했다, 2026-10-29 플레이 기록)."""
    level = getattr(judgment, "contextFit", "neutral")
    if level in CONTEXT_FIT_RANGE_M:
        if judgment.risk == "high":
            return "neutral"
        if (obj is not None and obj.semantic.containsLiquid and target is not None
                and target.semantic.containsLiquid):
            return "neutral"
    return level


def context_fit(judgment, obj, distance: float, level: str = None, clearance: float = None):
    """물건 하나의 맥락 적합도 (0~1). 끌림/피함이 아니면 None (점수에 들어가지 않음). level: 서버 규칙으로 거른 판단.
    clearance: 끌림 범위를 밀어낼 필요 거리 (기본은 LLM의 requiredClearance, safety-first의 정책 물건은 정책 거리 D).
    safety-first의 정책 물건(clearance 지정)은 피함도 D 바깥에서부터 잰다 (D 안쪽은 이미 제외되므로)."""
    level = level or getattr(judgment, "contextFit", "neutral")
    gap = object_gap(obj, distance)
    if level in CONTEXT_FIT_RANGE_M:
        lo, hi = CONTEXT_FIT_RANGE_M[level]
        if clearance is not None:                  # safety-first 정책 물건: 바로 옆에 둘 수 없으므로 끌림은 모두 D 바로 바깥의 손 닿는 범위
            lo, hi = CONTEXT_FIT_RANGE_M["attract_reach"]
        clearance_gap = object_gap(obj, clearance if clearance is not None else CLEARANCE_M.get(judgment.requiredClearance, 0.0))
        if clearance_gap > lo:                     # 위험 거리 안쪽으로 끌어당기지 않는다
            lo, hi = clearance_gap, clearance_gap + (hi - lo)
        outside = max(0.0, lo - gap, gap - hi)
        return max(0.0, 1.0 - outside / CONTEXT_FIT_SOFT_M)
    if level == "avoid":
        if clearance is not None:                  # safety-first 정책 물건: D 바깥에서부터 CONTEXT_AVOID_POLICY_M 더 떨어지면 만족 (2차 테스트 피드백)
            return min(1.0, max(0.0, gap - object_gap(obj, clearance)) / CONTEXT_AVOID_POLICY_M)
        return min(1.0, gap / CONTEXT_AVOID_M)
    return None


def region_context(region, judgments: dict, objects: dict, target=None, policy_distance: dict = None) -> tuple:
    """(맥락 적합도 0~100, [(물건, 간격, 적합도, 판단)]). 끌림은 가장 잘 맞는 물건 하나, 피함은 가장 나쁜 물건 하나를 쓴다.
    판단은 effective_context_fit으로 거른 값이다."""
    attract, avoid, details = [], [], []
    for d in region.distancesToObjects:
        j = judgments.get(d.objectName)
        if j is None:
            continue
        if policy_distance is None:              # context-score: 서버 규칙으로 거른 판단
            level = effective_context_fit(j, objects.get(d.objectName), target)
            fit = context_fit(j, objects.get(d.objectName), d.distance, level)
        else:                                    # safety-first: 물건 분류 표만 적용한 판단, 정책 물건은 정책 거리 바깥에서 끌림
            level = applied_context_fit(j, objects.get(d.objectName), target)
            fit = context_fit(j, objects.get(d.objectName), d.distance, level, policy_distance.get(d.objectName))
        if fit is None:
            continue
        details.append((d.objectName, round(object_gap(objects.get(d.objectName), d.distance), 3), round(fit, 3), level))
        (avoid if level == "avoid" else attract).append(fit)
    score = 100.0 * (max(attract) if attract else 1.0) * (min(avoid) if avoid else 1.0)
    return round(score, 1), details


def safety_distance() -> float:
    raw = os.getenv("PLACEMENT_SAFETY_DISTANCE", "").strip()
    try:
        value = float(raw) if raw else SAFETY_DISTANCE_M
        if value <= 0:
            raise ValueError
        return value
    except ValueError:
        print(f"[Server Warning] PLACEMENT_SAFETY_DISTANCE='{raw}'를 읽을 수 없어 기본값 {SAFETY_DISTANCE_M} m를 씁니다.")
        return SAFETY_DISTANCE_M


def policy_class(obj, target) -> str:
    """서버 정책 판정: 목표 물체와 정책 관계(온톨로지 effect=policy)가 성립하면 그 물건의 클래스 이름, 아니면 "" (일반 물체)."""
    if obj is None or target is None or not ontology.relations_between(target, obj, "policy"):
        return ""
    return ontology.CLASSES[ontology.class_of(obj.semantic.objectType)][1]


def same_use_container(obj, target) -> bool:
    """목표 물체와 같은 용도의 음료 용기이고 둘 다 액체가 담겨 있는지 (온톨로지 관계 same_use)."""
    if obj is None or target is None:
        return False
    return any(r.key == "same_use" for r in ontology.relations_between(target, obj, "context"))


def applied_context_fit(judgment, obj, target) -> str:
    """safety-first에서 서버가 적용하는 맥락 판단: LLM 판단 그대로, 같은 용도의 액체 용기에 대한 끌림만 무관으로."""
    level = getattr(judgment, "contextFit", "neutral")
    if level in CONTEXT_FIT_RANGE_M and same_use_container(obj, target):
        return "neutral"
    return level


def policy_objects(scene: ScenePayload) -> frozenset:
    """안전 정책 거리를 적용할 물건 (LLM 판단과 무관, 장면의 물건 종류로만 정한다)."""
    return frozenset(o.objectName for o in scene.objects if policy_class(o, scene.targetObject))


def mitigated(judgment, obj, target) -> bool:
    """위험을 낮추는 명확한 조건(뚜껑, 물리적 차단 등)이 확인되는지. ObjectSemantic에 그런 정보가 아직 없어 항상 False (C: 향후)."""
    return False


def region_tier(region, policy: frozenset, distance: float) -> tuple:
    """(등급, [(물건, 거리)]) — 정책 물건 중 정책 거리 D보다 가까운 것들."""
    close = [(d.objectName, d.distance) for d in region.distancesToObjects if d.objectName in policy and d.distance < distance]
    if any(dist < distance * SAFETY_FORBID_RATIO for _, dist in close):
        return "FORBIDDEN", close
    return ("RISKY" if close else "ALLOWED"), close


def hard_violations(region, judgments: dict) -> list:
    """하드 제약 위반: 위험 높음 물건이 필요 거리의 절반보다 가까우면 [(물건, 거리, 제한 거리)]."""
    out = []
    for d in region.distancesToObjects:
        j = judgments.get(d.objectName)
        if j is None or j.risk != "high":
            continue
        limit = CLEARANCE_M.get(j.requiredClearance, 0.0) * HARD_EXCLUDE_RATIO
        if d.distance < limit:
            out.append((d.objectName, d.distance, limit))
    return out


def support_for_region(scene: ScenePayload, region):
    """후보가 놓인 지지면 (regionId 'Table_01.R3' -> 'Table_01'). 중심 정보가 없으면 None."""
    support_name = region.regionId.rsplit(".R", 1)[0]
    for s in scene.supports:
        if s.supportName == support_name and s.center is not None:
            return s
    return None


ADDITIVE_DISTANCE_MODES = ("relative", "absolute-average", "absolute-worst")


def additive_distance_mode() -> str:
    """점수 쌓기의 주변 물건 거리 합치기 (PLACEMENT_ADDITIVE_DISTANCE): relative = 위험 비중으로 가중 평균 (상대 가중),
    absolute-average / absolute-worst = 물건마다 부족분에 위험 비중(낮음 1/3, 중간 2/3, 높음 1)을 곱한 충족도의 평균 / 최솟값."""
    mode = os.getenv("PLACEMENT_ADDITIVE_DISTANCE", "").strip() or "absolute-worst"
    return mode if mode in ADDITIVE_DISTANCE_MODES else "absolute-worst"


def additive_enabled(variant) -> bool:
    return "additive-score" in variant and safety_first_enabled(variant)


def additive_points(region, judgments: dict, objects: dict, target, prox: float, context: float,
                    edge_d, skip: frozenset) -> dict:
    """점수 쌓기 방식의 항목별 점수 (배점 ADDITIVE_POINTS 안에서). 합이 총점이다."""
    mode = additive_distance_mode()
    num = den = 0.0
    fits = []
    for d in region.distancesToObjects:
        j = judgments.get(d.objectName)
        clearance = CLEARANCE_M.get(j.requiredClearance, 0.0) if j is not None else 0.0
        if j is None or d.objectName in skip or clearance <= 0.0:
            continue
        w = RISK_WEIGHT.get(j.risk, 1.0)
        sat = min(1.0, d.distance / clearance)
        num += w * sat
        den += w
        fits.append(1.0 - (w / max(RISK_WEIGHT.values())) * (1.0 - sat))   # 절대 가중: 위험 낮음은 부족해도 1/3까지만 깎임
    if mode == "relative":
        distance_fit = num / den if den else 1.0
    elif mode == "absolute-average":
        distance_fit = sum(fits) / len(fits) if fits else 1.0
    else:                                          # absolute-worst: 가장 위험한 부족 하나
        distance_fit = min(fits) if fits else 1.0
    work_frac = 0.0
    for name, j in judgments.items():
        level_max = WORK_AREA_PENALTY.get(getattr(j, "workArea", "none"), 0.0)
        if level_max > 0.0:
            work_frac = max(work_frac, work_area_penalty(j, objects.get(name), region.centroid) / level_max)
    edge_max = EDGE_PENALTY.get(target.edgeSensitivity, 0.0) if target is not None else 0.0
    edge_frac = edge_penalty(target, edge_d) / edge_max if edge_max > 0.0 else 0.0
    p = ADDITIVE_POINTS
    return {"proximity": round(p["proximity"] * prox / 100.0, 1), "distance": round(p["distance"] * distance_fit, 1),
            "work": round(p["work"] * (1.0 - work_frac), 1), "edge": round(p["edge"] * (1.0 - edge_frac), 1),
            "context": round(p["context"] * context / 100.0, 1)}


def edge_distance(scene: ScenePayload, region):
    """후보 대표점에서 지지면 가장자리까지의 수평 거리 (m). 지지면 정보가 없으면 None."""
    s = support_for_region(scene, region)
    if s is None:
        return None
    dx = s.sizeMeters.x / 2 - abs(region.centroid.x - s.center.x)
    dz = s.sizeMeters.z / 2 - abs(region.centroid.z - s.center.z)
    return max(0.0, min(dx, dz))


def edge_penalty(target, distance) -> float:
    if target is None or distance is None:
        return 0.0
    margin = EDGE_MARGIN_M.get(target.edgeSensitivity, 0.0)
    if margin <= 0.0:
        return 0.0
    return EDGE_PENALTY.get(target.edgeSensitivity, 0.0) * max(0.0, 1.0 - distance / margin)


def object_edge_fraction(scene: ScenePayload, obj) -> float:
    """플레이어가 놓은 물건 하나의 가장자리 위험 비율 (0~1, 높이 배율 포함). 지지면·크기를 모르면 0."""
    if not getattr(obj, "playerPlaced", False) or not _known_size(obj.sizeMeters):
        return 0.0
    support = None
    for s in scene.supports:
        if s.center is None:
            continue
        if abs(obj.position.x - s.center.x) <= s.sizeMeters.x / 2 and abs(obj.position.z - s.center.z) <= s.sizeMeters.z / 2:
            support = s
            break
    if support is None:
        return 0.0
    ex, ez = footprint_half(obj)
    mx = support.sizeMeters.x / 2 - (abs(obj.position.x - support.center.x) + ex)
    mz = support.sizeMeters.z / 2 - (abs(obj.position.z - support.center.z) + ez)
    margin, half = (mx, ex) if mx <= mz else (mz, ez)
    if margin >= OBJECT_EDGE_SAFE_M:
        return 0.0
    if margin >= 0.0:
        frac = OBJECT_EDGE_NEAR_FRAC * (1.0 - margin / OBJECT_EDGE_SAFE_M)
    else:
        frac = OBJECT_EDGE_NEAR_FRAC + (1.0 - OBJECT_EDGE_NEAR_FRAC) * min(1.0, -margin / half if half > 0 else 1.0)
    base = min(obj.sizeMeters.x, obj.sizeMeters.z)
    tall = base > 0 and obj.sizeMeters.y >= base * OBJECT_TALL_RATIO
    return frac * (1.0 if tall else OBJECT_LOW_WEIGHT)


def object_edge_deduction(scene: ScenePayload) -> tuple:
    """(감점, 가장 나쁜 물건 이름 또는 ""). 플레이어가 지지면 가장자리에 놓은 물건의 떨어질 위험."""
    worst, name = 0.0, ""
    for o in scene.objects:
        f = object_edge_fraction(scene, o)
        if f > worst:
            worst, name = f, o.objectName
    return round(OBJECT_EDGE_POINTS * worst, 1), name


def score_regions_by_judgment(scene: ScenePayload, judgments: dict, target=None, variant: frozenset = frozenset()) -> list:
    """후보마다 근접도·안전·총점·구역 안 여부를 계산해 총점 높은 순으로 반환한다.
    안전 = 물건 거리 감점(details) x 작업 공간 감점(work) x 함께 쓰는 물건과 먼 감점(near) x 가장자리 감점(edge).
    target은 목표 물체의 가장자리 판단."""
    zone = scene.targetZone
    objects = {o.objectName: o for o in scene.objects}
    safety_first = safety_first_enabled(variant)
    policy = policy_objects(scene) if safety_first else frozenset()
    distance = safety_distance() if safety_first else None
    object_edge = object_edge_deduction(scene)
    scored = []
    for r in scene.regions:
        safety, details = region_safety(r, judgments, policy)
        work = []
        for name in sorted(judgments):
            pen = work_area_penalty(judgments[name], objects.get(name), r.centroid)
            if pen > 0.0:
                work.append((name, pen))
                safety *= (1.0 - pen / 100.0)
        near = []
        candidates = [(d.objectName, d.distance, nearby_penalty(judgments[d.objectName], objects.get(d.objectName), d.distance))
                      for d in r.distancesToObjects
                      if getattr(judgments.get(d.objectName), "relation", "none") == "nearby"]
        if candidates:
            name, dist, pen = min(candidates, key=lambda c: (c[2], c[1]))     # 가장 가까이 둔(감점이 작은) 함께 쓰는 물건
            if pen > 0.0:
                near.append((name, dist, pen))
                safety *= (1.0 - pen / 100.0)
        edge_d = edge_distance(scene, r)
        edge_pen = edge_penalty(target, edge_d)
        safety = round(safety * (1.0 - edge_pen / 100.0), 1)
        prox = proximity_score(r.centroid, zone)
        entry = {
            "id": r.regionId, "region": r, "center": prox, "safety": safety, "total": server_total(prox, safety),
            "inside": is_inside_target_zone(r.centroid, zone.centerX, zone.centerZ, zone.sizeX, zone.sizeZ),
            "details": details, "work": work, "near": near, "edge": (edge_d, edge_pen),
        }
        if safety_first:
            context, context_details = region_context(r, judgments, objects, scene.targetObject,
                                                      {n: distance for n in policy})
            wp, ws, wc = context_score_weights()
            tier, close = region_tier(r, policy, distance)
            entry.update(context=context, contextDetails=context_details, tier=tier, violations=close,
                         total=round(prox * wp + safety * ws + context * wc, 1))
            if additive_enabled(variant):         # 점수 쌓기: 항목별 점수의 합. 안전은 거리·작업 공간·가장자리 점수를 100점으로 환산
                pts = additive_points(r, judgments, objects, target, prox, context, edge_d, policy)
                pts["objectEdge"] = -object_edge[0]           # 플레이어 물건의 가장자리 감점 (모든 후보에 같음)
                entry["objectEdge"] = object_edge
                safe_max = ADDITIVE_POINTS["distance"] + ADDITIVE_POINTS["work"] + ADDITIVE_POINTS["edge"]
                entry.update(points=pts, total=round(max(0.0, sum(pts.values())), 1),
                             safety=round(100.0 * (pts["distance"] + pts["work"] + pts["edge"]) / safe_max, 1))
        elif context_score_enabled(variant):
            context, context_details = region_context(r, judgments, objects, scene.targetObject)
            wp, ws, wc = context_score_weights()
            entry.update(context=context, contextDetails=context_details, violations=hard_violations(r, judgments),
                         total=round(prox * wp + safety * ws + context * wc, 1))
        scored.append(entry)
    if safety_first:                              # ALLOWED만 선택. 위험 완화 조건이 없으므로 예외 없음, ALLOWED가 없으면 놓지 않는다
        for sc in scored:
            sc["excluded"] = sc["tier"] != "ALLOWED" and not mitigated(None, None, None)
    elif context_score_enabled(variant):
        allowed = [sc for sc in scored if not sc["violations"]]
        for sc in scored:                         # 모두 위반이면 제약 없이 고른다 (hardFallback으로 기록)
            sc["excluded"] = bool(sc["violations"]) and bool(allowed)
    scored.sort(key=lambda sc: (sc.get("excluded", False), -sc["total"], -sc["safety"], -sc["center"], sc["id"]))
    return scored


def build_object_judgment_prompt(scene: ScenePayload, ablation: frozenset = frozenset(),
                                 variant: frozenset = frozenset()) -> str:
    if "distance-only" in variant:
        return build_distance_only_prompt(scene, ablation, variant)
    return build_context_judgment_prompt(scene, ablation, variant)


def build_context_judgment_prompt(scene: ScenePayload, ablation: frozenset = frozenset(),
                                  variant: frozenset = frozenset()) -> str:
    """다요인 판단 (기본): 속성 충돌(위험 종류·정도·거리), 활동 맥락(작업 공간), 목표 물체의 가장자리 민감도."""
    use_semantic = "semantic" not in ablation
    use_context = "context" not in ablation
    has_target = scene.targetObject is not None and bool(scene.targetObject.objectName)

    sections = ""
    if use_context and (scene.meta.spatialContext or scene.meta.activityContext):
        sections += (f"\n[공간 맥락 (SpatialContext)]\n- 공간 유형: {scene.meta.spatialContext or '미지정'}\n"
                     f"- 진행 중인 활동: {scene.meta.activityContext or '미지정'}\n")
    if has_target and use_semantic:
        sections += f"\n[목표 물체 속성 (ObjectSemantic)]\n{describe_target_object(scene.targetObject)}\n"
    scale = describe_scale(scene, variant | {"no-relative-distance"})
    scale = "\n".join(l for l in scale.split("\n") if "distancesToObjects" not in l)
    sections += scale

    basis_sources = []
    if use_semantic:
        basis_sources += ["목표 물체의 속성", "물건의 종류·속성"]
    if use_context:
        basis_sources.append("공간 맥락")
    basis_sources.append("장면의 다른 물건들")

    electronic = ""
    if use_semantic and "no-electronic-rule" not in variant:
        electronic = ("- isElectronic: 먼저 그 물건이 전자기기인지 objectType(Laptop, Phone, OfficePhone, Headphones, Mouse, Tablet, PowerStrip 등)으로 정합니다.\n"
                      "- 위험의 우선순위: 액체가 든 목표 물체와 전자기기의 조합(쏟아지면 침수·고장·감전)이 가장 심각합니다. isElectronic이 true이고\n"
                      "  목표 물체에 액체가 있으면, 재질(유리 등)이나 깨지기 쉬운지와 관계없이 hazardType을 electrical로 하고\n"
                      "  위험 정도와 필요 거리도 이 위험을 기준으로 정합니다. 그다음은 열, 충돌·파손, 젖음·오염 순입니다.\n")
    activity = ("  공간 유형과 진행 중인 활동에서 그 물건을 실제로 쓰는지에 따라 판단합니다.\n" if use_context
                else "  공간 맥락이 주어지지 않았으므로 물건의 종류로만 판단합니다.\n")

    rows = ""
    if "attribute-line" in variant:
        rows = "- basis에는 판단에 사용한 목표 물체와 물건의 속성 또는 공간 맥락을 구체적으로 밝힙니다.\n"

    relation = ""
    if affordance_enabled(variant):     # 기본(다요인 판단) 문장은 그대로 두고 관점 4만 덧붙인다 (기본 지문 5670eb88 유지)
        relation = ("4. 함께 쓰는 관계 (물건마다 relation)\n"
                    "- 진행 중인 활동에서 사람이 목표 물체를 그 물건과 함께 쓰는지 판단합니다 (nearby: 함께 씀 / none: 함께 쓰지 않음).\n"
                    "  nearby이면 목표 물체는 그 물건에서 필요 거리만큼은 떨어지되, 손이 닿는 가까운 곳에 두는 것이 자연스럽습니다.\n"
                    "  예: 식사 중 음료와 식기 트레이(식사하며 마심), 업무 중 음료와 노트북(일하며 마시므로 위험 거리 바깥의 손 닿는 곳),\n"
                    "  공부 중 음료와 펼친 노트·책(공부하며 마심). 장식용 화분이나 지금 활동에서 쓰지 않는 물건은 none입니다.\n"
                    "- 지금 활동에서 함께 쓰는 것이 분명할 때만 nearby로 하고, 확실하지 않으면 none으로 합니다.\n"
                    "  basis에는 함께 쓰는 관계의 근거도 함께 씁니다.\n")
    if safety_first_enabled(variant):   # 안전 우선: 위험 판단 원칙만 덧붙인다. 맥락 판단은 따로 묻는다 (build_context_fit_prompt)
        relation = ("4. 위험 판단 원칙 (안전 우선)\n"
                    "- 안전성과 사용성이 충돌하면 안전성을 우선합니다. 실제 배치는 안전 기준을 만족하는 자리 안에서만 편의를 고려해 정해집니다.\n"
                    "- 활동 맥락만으로 명확한 위험을 낮게 판단하지 않습니다. 예: 업무 중이라도 액체가 든 목표 물체와 노트북의 침수 위험은 그대로입니다.\n"
                    + (USAGE_SEPARATE_NOTE if "usage-separate" in variant else "") +
                    "- 위험을 줄이는 조건(뚜껑, 물리적 차단 등)이 데이터에서 확인되지 않으면 위험 정도와 필요 거리를 낮추지 않습니다.\n"
                    "- 안전한 자리가 없으면 목표 물체는 놓이지 않습니다. 배치가 가능하도록 위험을 낮춰 판단하지 않습니다.\n")
        if "ontology-facts" in variant and use_semantic:
            relation += ONTOLOGY_RISK_NOTE
    elif context_score_enabled(variant):  # 기본 문장은 그대로 두고 관점 4만 덧붙인다 (기본 지문 5670eb88 유지)
        relation = ("4. 맥락 적합도 (물건마다 contextFit)\n"
                    "- 위험과 별개로, 진행 중인 활동에서 목표 물체가 그 물건과 어떤 거리 관계에 있으면 자연스러운지 판단합니다.\n"
                    "  위치나 거리 수치는 답하지 않고 관계만 고릅니다.\n"
                    "  attract_close: 함께 써서 바로 옆이 자연스러움 (예: 식사 중 음료와 식기 트레이)\n"
                    "  attract_reach: 함께 쓰며 손이 닿는 정도면 됨 (예: 업무 중 음료와 노트북의 옆쪽, 공부 중 음료와 펼친 노트)\n"
                    "  neutral: 위치 관계가 상관없음 (예: 장식용 화분)\n"
                    "  avoid: 위험과 관계없이 이 활동에서는 떨어져 있는 것이 자연스러움 (예: 식사 중 업무용 물건)\n"
                    "- 위험 때문에 떨어뜨려야 하는 것은 이미 risk와 requiredClearance에 반영되므로, 위험만을 이유로 avoid로 하지 않습니다.\n"
                    "  avoid는 위험과 관계없이 지금 활동에서 함께 있을 이유가 없어 떨어뜨리는 것이 자연스러울 때만 씁니다.\n"
                    "- attract는 사람이 목표 물체를 쓰는 동작(예: 음료를 마시기)과 함께 그 물건을 쓰는 경우에만 씁니다.\n"
                    "  목표 물체와 같은 종류이거나 용도가 겹치는 물건(예: 다른 음료 용기)은 함께 쓰는 물건이 아니므로 attract로 하지 않습니다.\n"
                    "- 지금 활동에서 분명할 때만 attract 또는 avoid로 하고, 확실하지 않으면 neutral로 합니다.\n"
                    "- contextBasis에 먼저 위험 이야기를 빼고 맥락 근거를 한 문장으로 쓴 뒤, 그 문장과 맞게 contextFit을 고릅니다.\n")

    return f"""
당신은 실내 환경에서 물건 배치의 안전성과 적절성을 판단하는 공간 추론 AI입니다.
플레이어가 테이블 위에 물건들을 놓았고, 목표 물체를 이 테이블 위 어딘가에 놓으려 합니다.
아래 관점에서 목표 물체와 각 물건의 관계, 그리고 목표 물체 자체를 판단하십시오.
실제 배치 위치와 점수는 이 판단을 바탕으로 따로 계산되므로, 위치·점수·좌표는 답하지 않습니다.
{sections}
[판단 관점]
1. 속성 충돌 (물건마다 hazardType, risk, requiredClearance)
- 목표 물체와 물건의 속성(액체 포함 여부, 온도, 깨지기 쉬운지, 재질, 종류)이 서로 부딪히는지 봅니다.
  예: 액체가 든 목표 물체와 전자기기(쏟아지면 침수·고장), 뜨거운 목표 물체와 열에 약한 물건,
  깨지기 쉬운 물건끼리의 충돌, 액체에 젖거나 더러워지는 종이·음식.
{electronic}- hazardType: electrical(액체·전기) / heat(열) / breakage(충돌·파손) / spill(젖음·오염) / none 중 가장 큰 위험 하나입니다.
- risk: 목표 물체 가까이에 이 물건이 있을 때 생길 수 있는 위험의 정도 (low / medium / high)
- requiredClearance: 목표 물체를 이 물건으로부터 얼마나 떨어뜨려야 안전한지 (none: 붙어 있어도 됨 / small: 조금 / medium: 보통 / large: 많이).
  [공간 규모]의 테이블과 물건 크기에 비추어 판단합니다.
2. 활동 맥락과 작업 공간 (물건마다 workArea)
- 사람이 그 물건을 쓰려면 물건 앞쪽(사용자 쪽)에 비워 둘 공간이 얼마나 필요한지 판단합니다 (none: 필요 없음 / small: 조금 / large: 넓게).
{activity}  예: 업무 중인 노트북·태블릿, 공부 중인 펼친 노트·책, 식사 중인 식기 트레이처럼 지금 활동에 쓰는 물건은
  사용하는 사람 쪽 앞 공간(손·팔·식기를 쓰는 자리)이 필요하고, 장식용 화분처럼 쓰지 않는 물건은 필요 없습니다.
3. 가장자리 (targetJudgment.edgeSensitivity)
- 목표 물체를 테이블 가장자리 가까이 두었을 때 떨어지거나 넘어질 경우의 위험 정도입니다 (low / medium / high).
  목표 물체의 속성(액체 포함 여부, 온도, 깨지기 쉬운지, 무게)으로 판단합니다.
{relation}
[작성 지침]
- objectJudgments: 사용자 데이터의 judgeTargets에 있는 물건마다 한 항목씩 빠짐없이 작성합니다. 목록에 없는 물건(목표 물체, 테이블 등)은 쓰지 않습니다.
- objectName: 목록의 이름을 그대로 씁니다. displayName: 그 물건의 한국어 일반 명칭입니다 (번호를 붙이지 않습니다).
- basis: 제공된 데이터({', '.join(basis_sources)})에 근거한 한국어 한 문장입니다. 제공되지 않은 정보는 추측하지 않습니다.
- 공간의 용도, 진행 중인 활동, 장면에 함께 있는 물건들을 포함한 장면 전체 맥락을 고려합니다.
{rows}- basis와 displayName은 한국어로 쓰고, 영문 식별자를 문장에 넣지 않습니다.
"""


def build_distance_only_prompt(scene: ScenePayload, ablation: frozenset = frozenset(),
                               variant: frozenset = frozenset()) -> str:
    """이전 판단 (PLACEMENT_PROMPT_VARIANT=distance-only): 위험 정도와 필요 거리만. 문장은 바꾸지 않는다 (지문 a445dd4f)."""
    use_semantic = "semantic" not in ablation
    use_context = "context" not in ablation
    has_target = scene.targetObject is not None and bool(scene.targetObject.objectName)

    sections = ""
    if use_context and (scene.meta.spatialContext or scene.meta.activityContext):
        sections += (f"\n[공간 맥락 (SpatialContext)]\n- 공간 유형: {scene.meta.spatialContext or '미지정'}\n"
                     f"- 진행 중인 활동: {scene.meta.activityContext or '미지정'}\n")
    if has_target and use_semantic:
        sections += f"\n[목표 물체 속성 (ObjectSemantic)]\n{describe_target_object(scene.targetObject)}\n"
    scale = describe_scale(scene, variant | {"no-relative-distance"})
    scale = "\n".join(l for l in scale.split("\n") if "distancesToObjects" not in l)
    sections += scale

    basis_sources = []
    if use_semantic:
        basis_sources += ["목표 물체의 속성", "물건의 종류·속성"]
    if use_context:
        basis_sources.append("공간 맥락")
    basis_sources.append("장면의 다른 물건들")

    guidance = ""
    if use_semantic and "no-electronic-rule" not in variant:
        guidance += ("- 노트북(laptop), 스마트폰(phone) 등 전자기기는 목표 물체와 가까울수록 위험이 커집니다. "
                     "전자기기 여부는 objectType(Laptop, Phone, OfficePhone, Headphones, Mouse 등)을 근거로 판단합니다.\n")

    rows = ""
    if "attribute-line" in variant:
        rows = "- basis에는 판단에 사용한 목표 물체와 물건의 속성 또는 공간 맥락을 구체적으로 밝힙니다.\n"

    return f"""
당신은 실내 환경에서 물건 배치의 안전성을 판단하는 공간 추론 AI입니다.
플레이어가 테이블 위에 물건들을 놓았고, 목표 물체를 이 테이블 위 어딘가에 놓으려 합니다.
평가 대상 물건마다, 목표 물체 가까이에 있을 때의 위험 정도와 목표 물체를 안전하게 두려면 그 물건과 얼마나 떨어져야 하는지를 판단하십시오.
실제 배치 위치와 점수는 이 판단을 바탕으로 따로 계산되므로, 위치·점수·좌표는 답하지 않습니다.
{sections}
[판단 지침]
- objectJudgments: 사용자 데이터의 judgeTargets에 있는 물건마다 한 항목씩 빠짐없이 작성합니다. 목록에 없는 물건(목표 물체, 테이블 등)은 쓰지 않습니다.
- objectName: 목록의 이름을 그대로 씁니다. displayName: 그 물건의 한국어 일반 명칭입니다.
- basis: 제공된 데이터({', '.join(basis_sources)})에 근거한 한국어 한 문장입니다. 제공되지 않은 정보는 추측하지 않습니다.
- risk: 목표 물체 가까이에 이 물건이 있을 때 생길 수 있는 위험의 정도 (low / medium / high)
- requiredClearance: 목표 물체를 이 물건으로부터 얼마나 떨어뜨려야 안전한지 (none: 붙어 있어도 됨 / small: 조금 / medium: 보통 / large: 많이).
  [공간 규모]의 테이블과 물건 크기에 비추어 판단합니다.
- 공간의 용도, 진행 중인 활동, 장면에 함께 있는 물건들을 포함한 장면 전체 맥락을 고려합니다.
{guidance}{rows}- basis와 displayName은 한국어로 쓰고, 영문 식별자를 문장에 넣지 않습니다.
"""


# usage-separate 변형 (비교 조건, 재평가 T): 쓰임과 위험 정도를 분리하라는 문장. 안 쓰는 책을 '위험 없음'으로 보는 판단이
# 실제 장면에서는 그대로였고(28/30), 전기 물건의 위험 종류가 4/108건 바뀌어 기본으로 하지 않았다 (docs/ontology.md 6-3절).
USAGE_SEPARATE_NOTE = ("- 그 물건을 지금 쓰는지는 위험 정도와 별개입니다. 지금 쓰지 않는 물건도 쏟아지면 똑같이 젖거나 망가지므로,\n"
                       "  쓰지 않는다는 이유로 위험 정도나 필요 거리를 낮추지 않습니다. 쓰임은 별도의 맥락 판단에서만 다룹니다.\n"
                       "  (작업 공간 workArea는 지금 쓰는 물건에 필요한 공간이므로 쓰임에 따라 정합니다.)\n")
ONTOLOGY_RISK_NOTE = ("5. 물건 지식 (서버 지식 표)\n"
                      "- 물건마다 category(물건 분류)와 knownRelations(목표 물체와의 알려진 관계)가 함께 주어질 수 있습니다.\n"
                      "  서버 지식 표에서 온 사실이므로 그와 어긋나게 판단하지 않습니다. 예: 침수·고장 관계가 있으면 hazardType은 electrical입니다.\n"
                      "- 위험의 정도와 필요 거리, 작업 공간은 이 사실과 장면·맥락을 함께 보고 정합니다. 관계가 없는 물건도 데이터로 판단합니다.\n")
ONTOLOGY_NO_RELATION = "지식 표에 알려진 위험 관계 없음 (속성과 장면으로 판단)"
ONTOLOGY_CONTEXT_NOTE = ("\n물건마다 category(서버 지식 표의 물건 분류)가 주어집니다. 그 물건이 무엇에 쓰이는지 판단할 때 참고합니다.")


RISK_ORDER = ("low", "medium", "high")
CLEARANCE_ORDER = ("none", "small", "medium", "large")


def apply_ontology_floors(judgments: dict, scene: ScenePayload, physical: bool = False) -> tuple:
    """ontology-floor 변형: 하한(floor)이 있는 관계가 성립하는 물건의 LLM 판단을 최솟값까지 올린다 (낮추지는 않음).
    physical: 위험 판단이 맥락을 보지 않을 때(risk-no-context) 물건 지식 하한(physical_floor)을 쓴다 (docs/ontology.md 6-5절).
    반환: (적용한 판단, [{name, from, to}]). 위험 종류는 위험 정도를 올리거나 LLM이 '없음'으로 봤을 때만 하한의 종류로 바꾼다."""
    objects = {o.objectName: o for o in scene.objects}
    out, raised = dict(judgments), []
    for name, j in judgments.items():
        for r in ontology.relations_between(scene.targetObject, objects.get(name)):
            floor = (r.physical_floor or r.floor) if physical else r.floor
            if not floor:
                continue
            hazard, risk, clearance = floor
            update = {}
            if RISK_ORDER.index(j.risk) < RISK_ORDER.index(risk):
                update.update(risk=risk, hazardType=hazard)
            if CLEARANCE_ORDER.index(j.requiredClearance) < CLEARANCE_ORDER.index(clearance):
                update["requiredClearance"] = clearance
            if update and j.hazardType == "none":       # 위험 없음으로 봤으면 관계의 위험 종류를 붙인다
                update["hazardType"] = hazard
            if update:
                raised.append({"name": name, "relation": r.key,
                               "from": f"{j.hazardType}/{j.risk}/{j.requiredClearance}",
                               "to": f"{update.get('hazardType', j.hazardType)}/{update.get('risk', j.risk)}/"
                                     f"{update.get('requiredClearance', j.requiredClearance)}"})
                j = j.model_copy(update=update)
        out[name] = j
    return out, raised


LAST_ONTOLOGY_FLOORS = []      # 직전 평가에서 하한으로 올린 판단 (기록용)
LAST_WORK_VOTES = {}           # work-separate: 작업 공간 개별 호출 판단 (기록용)


def ontology_view(obj, target, relations: bool = True) -> dict:
    """LLM 입력에 붙일 온톨로지 사실 (ontology-facts 변형): 물건 분류와, 목표 물체와 성립하는 관계 설명."""
    if obj is None:
        return {}
    view = {"category": ontology.class_path(obj.semantic.objectType)}
    if relations and target is not None:          # 위험 판단에는 위험 관계(policy, fact)만. 맥락 관계(same_use)는 서버가 맥락 판단에 적용
        facts = [r.label for r in ontology.relations_between(target, obj) if r.effect in ("policy", "fact")]
        view["knownRelations"] = facts or [ONTOLOGY_NO_RELATION]
    return view


def build_object_judgment_user_prompt(scene: ScenePayload, ablation: frozenset = frozenset(),
                                      variant: frozenset = frozenset()) -> str:
    use_semantic = "semantic" not in ablation
    use_context = "context" not in ablation
    by_name = {o.objectName: o for o in scene.objects}

    def obj_view(name):
        o = by_name.get(name)
        view = {"objectName": name}
        if o is not None:
            if use_semantic:
                view["semantic"] = o.semantic.model_dump()
                if "ontology-facts" in variant:
                    view.update(ontology_view(o, scene.targetObject))
            if _known_size(o.sizeMeters):
                view["sizeMeters"] = _size_view(o.sizeMeters)
        return view

    data = {"judgeTargets": [obj_view(n) for n in judged_object_names(scene)]}
    if use_context:
        data["spatialContext"] = scene.meta.model_dump()
    t = scene.targetObject
    if t is not None and t.objectName:
        target = {"objectName": t.objectName}
        if use_semantic:
            target["semantic"] = t.semantic.model_dump()
        if _known_size(t.sizeMeters):
            target["sizeMeters"] = _size_view(t.sizeMeters)
        data["targetObject"] = target
    return "장면 데이터:\n" + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n위 데이터로 판단해 주십시오."


def risk_judgment_ablation(ablation: frozenset, variant: frozenset) -> frozenset:
    """risk-no-context 변형: 위험 판단 호출에는 공간 맥락(활동 문장)을 보내지 않는다. 맥락 판단 호출은 그대로 받는다."""
    if "risk-no-context" in variant and safety_first_enabled(variant):
        return ablation | {"context"}
    return ablation


RISK_NO_CONTEXT_WORK_NOTE = ("\n작업 공간(workArea)도 물건마다 판단합니다: 진행 중인 활동에서 그 물건을 쓰려면 물건 앞쪽(사용자 쪽)에 비워 둘 공간입니다.\n"
                             "  none: 지금 쓰지 않거나 공간이 필요 없음, small: 조금 (예: 참고하는 책), large: 넓게 (예: 쓰고 있는 노트북, 필기 중인 노트)")


def build_context_fit_prompt(variant: frozenset = frozenset()) -> str:
    """안전 우선의 맥락 판단 (따로 묻는 호출). 위험 판단 항목이 없다: 한 호출에 섞으면 gpt-4o-mini가 위험이 높은 물건을
    맥락과 관계없이 avoid로 판단했다 (실험 N·O, 노트북 12/12). 안전 거리는 서버가 보장한다고 알려 준다."""
    return ("당신은 사람의 활동 맥락을 보고, 목표 물체를 어디에 두면 지금 활동에 편리한지 판단합니다.\n"
            "안전은 이미 해결되어 있습니다: 목표 물체는 액체에 약한 물건과 안전 거리를 지킨 자리에만 놓입니다. 위험은 판단하지 않습니다.\n"
            "평가 대상 물건마다, 안전 거리를 지킨 자리들 가운데 그 물건에 가까운 쪽과 먼 쪽 중 지금 활동에 어느 쪽이 편리한지 고릅니다.\n"
            "진행 중인 활동에서 사람이 목표 물체를 쓰는 동작(예: 음료를 마시기)과 함께 그 물건을 쓰는지를 봅니다. 위치나 거리 수치는 답하지 않습니다.\n"
            "  attract_close: 함께 써서 바로 옆이 편리함 (예: 식사 중 음료와 식기 트레이)\n"
            "  attract_reach: 함께 쓰며 손이 닿는 정도면 됨 (예: 업무 중 음료와 노트북, 공부 중 음료와 펼친 노트)\n"
            "  neutral: 위치 관계가 상관없음 (예: 장식용 화분)\n"
            "  avoid: 이 활동에서는 함께 있을 이유가 없어 떨어져 있는 것이 자연스러움 (예: 식사 중 업무용 물건)\n"
            "판단 순서:\n"
            "1. 상황에서 사람이 지금(이 활동을 하는 동안) 목표 물체를 쓰는지 봅니다. 예: 무언가를 하면서 틈틈이 마심 = 지금 씀.\n"
            "2. 그 물건을 지금 활동에서 쓰는지 봅니다.\n"
            "3. 둘 다 지금 쓰면 함께 쓰는 것이므로 attract입니다. 목표 물체를 지금 쓰지 않는데 그 물건은 지금 쓰고 있으면,\n"
            "   목표 물체가 그 물건 가까이에 있을 이유가 없고 작업 공간만 차지하므로 avoid입니다. 그 물건을 지금 쓰지 않으면 neutral입니다.\n"
            "contextBasis에는 상황 문장을 옮겨 적지 말고, 1·2의 답을 이 물건에 대해 한 문장으로 쓴 뒤 그와 맞게 contextFit을 고릅니다.\n"
            "목표 물체 자신은 답하지 않고, judgeTargets의 물건만 답합니다."
            + (ONTOLOGY_CONTEXT_NOTE if "ontology-facts" in variant else "")
            + (RISK_NO_CONTEXT_WORK_NOTE if "risk-no-context" in variant and "work-separate" not in variant else ""))


def build_context_fit_user_prompt(scene: ScenePayload, ablation: frozenset = frozenset(),
                                  variant: frozenset = frozenset()) -> str:
    """맥락 판단 입력: 물건 이름·종류, 목표 물체, 공간 맥락. 속성 전체(재질·깨짐 등)는 위험 판단 쪽에만 보낸다.
    ontology-facts 변형이면 물건 분류(category)도 붙인다 (관계는 위험 판단 쪽에만)."""
    by_name = {o.objectName: o for o in scene.objects}
    use_facts = "ontology-facts" in variant and "semantic" not in ablation
    data = {"judgeTargets": [{"objectName": n, "objectType": by_name[n].semantic.objectType if n in by_name else "Unknown",
                              **(ontology_view(by_name.get(n), None, relations=False) if use_facts else {})}
                             for n in judged_object_names(scene)]}
    t = scene.targetObject
    if t is not None and t.objectName:
        data["targetObject"] = {"objectName": t.objectName, "objectType": t.semantic.objectType,
                                "containsLiquid": t.semantic.containsLiquid}
    if "context" not in ablation:
        data["spatialContext"] = scene.meta.model_dump()
    return "장면 데이터:\n" + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n위 데이터로 판단해 주십시오."


async def request_context_fit_evaluation(system_prompt: str, user_prompt: str, response_format=LLMContextFitOnly):
    """맥락 판단 한 번 (Structured Outputs). 토큰 수를 돌려준다."""
    started = time.perf_counter()
    completion = await client.beta.chat.completions.parse(
        model=active_model(),
        messages=[{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
        response_format=response_format,
        temperature=active_temperature())
    usage = getattr(completion, "usage", None)
    LAST_LLM_STATS.clear()
    LAST_LLM_STATS.update({"seconds": round(time.perf_counter() - started, 2),
                           "inputTokens": getattr(usage, "prompt_tokens", None),
                           "outputTokens": getattr(usage, "completion_tokens", None)})
    return completion.choices[0].message.parsed


async def request_context_fits(system_prompt: str, user_prompt: str, with_work: bool = False) -> tuple:
    """맥락 판단을 judgment_votes()번 동시에 묻고 물건별 다수결 (과반 없으면 가운데).
    반환: ({이름: (contextFit, contextBasis[, workArea])}, 표, 통계). with_work면 작업 공간도 이 호출에서 판단한다 (risk-no-context)."""
    n = context_votes()

    async def one_call():
        if with_work:
            parsed = await request_context_fit_evaluation(system_prompt, user_prompt, LLMContextFitWork)
        else:
            parsed = await request_context_fit_evaluation(system_prompt, user_prompt)
        return parsed, dict(LAST_LLM_STATS)
    results = await asyncio.gather(*(one_call() for _ in range(n)))
    votes = {}
    for parsed, _ in results:
        for j in parsed.objectJudgments:
            votes.setdefault(j.objectName, []).append(j)
    merged = {}
    for name, js in votes.items():
        fit = _majority_or_median([j.contextFit for j in js], CONTEXT_FIT_RANK)
        merged[name] = (fit, next(j.contextBasis for j in js if j.contextFit == fit))
        if with_work:
            merged[name] += (_majority_or_median([j.workArea for j in js], WORK_AREA_RANK),)
    stats = {k: (sum(s.get(k) or 0 for _, s in results)) for k in ("inputTokens", "outputTokens")}
    return merged, {name: [j.contextFit for j in js] for name, js in votes.items()}, stats


WORK_AREA_PROMPT = ("당신은 사람의 활동 맥락을 보고, 물건마다 그 물건을 쓰는 데 필요한 앞쪽 공간을 판단합니다. 위험은 판단하지 않습니다.\n"
                    "작업 공간(workArea): 진행 중인 활동에서 그 물건을 쓰려면 물건 앞쪽(사용자 쪽)에 비워 둘 공간입니다.\n"
                    "  none: 지금 쓰지 않거나 공간이 필요 없음, small: 조금 (예: 참고하는 책), large: 넓게 (예: 쓰고 있는 노트북, 필기 중인 노트)\n"
                    "workBasis에 상황 문장을 옮겨 적지 말고, 그 물건을 지금 쓰는지와 필요한 공간을 한 문장으로 쓴 뒤 그와 맞게 고릅니다.\n"
                    "목표 물체 자신은 답하지 않고, judgeTargets의 물건만 답합니다.")


async def request_work_areas(system_prompt: str, user_prompt: str) -> tuple:
    """work-separate 변형: 작업 공간만 context_votes()번 동시에 묻고 물건별 다수결. 반환: ({이름: workArea}, 표, 통계)."""
    n = context_votes()

    async def one_call():
        parsed = await request_context_fit_evaluation(system_prompt, user_prompt, LLMWorkAreaOnly)
        return parsed, dict(LAST_LLM_STATS)
    results = await asyncio.gather(*(one_call() for _ in range(n)))
    votes = {}
    for parsed, _ in results:
        for j in parsed.objectJudgments:
            votes.setdefault(j.objectName, []).append(j.workArea)
    merged = {name: _majority_or_median(vs, WORK_AREA_RANK) for name, vs in votes.items()}
    stats = {k: (sum(s.get(k) or 0 for _, s in results)) for k in ("inputTokens", "outputTokens")}
    return merged, votes, stats


def work_separate_enabled(variant) -> bool:
    return "work-separate" in variant and "risk-no-context" in variant and safety_first_enabled(variant)


def merge_context_fits(objects: list, fits: dict) -> list:
    """위험 판단(ObjectContextJudgment)에 따로 받은 맥락 판단을 붙인다. 맥락 판단이 없는 물건은 neutral.
    맥락 판단에 작업 공간이 있으면(risk-no-context) 위험 판단의 작업 공간 대신 그것을 쓴다."""
    out = []
    for j in objects:
        fit = fits.get(j.objectName, ("neutral", ""))
        data = j.model_dump()
        if len(fit) > 2:
            data["workArea"] = fit[2]
        out.append(ObjectContextFitJudgment(**data, contextBasis=fit[1], contextFit=fit[0]))
    return out


def object_mode_reasoning(chosen: dict, judgments: dict, stars: int) -> str:
    """화면 설명: 결과 사실은 서버가, 위험 판단 근거는 LLM의 basis를 인용한다."""
    lines = [_position_line(chosen["inside"])]
    hits = sorted([d for d in chosen["details"] if d[2] > 0.05], key=lambda d: -d[2])
    if hits:
        name, dist, _ = hits[0]
        j = judgments[name]
        line = (f"• 안전 거리: 가장 영향이 큰 물건은 {j.displayName}(위험 {RISK_LABEL.get(j.risk, j.risk)}, {dist:.2f} m)입니다. "
                f"AI 판단: {j.basis.strip()}")
        if len(hits) > 1:
            others = ", ".join(judgments[n].displayName for n, _, _ in hits[1:])
            line += f" 그 밖에 {others}도 안전 점수에 반영되었습니다."
        lines.append(line)
    else:
        lines.append("• 안전 거리: 주변 물건이 모두 AI가 판단한 필요 거리보다 멀리 있어 감점이 없습니다.")
    lines.append(_verdict_line(chosen["inside"], stars, chosen["total"]))
    return "\n".join(lines)


def describe_votes(votes) -> str:
    """개별 호출 판단 요약. 예: ' [투표 높음·많이 2, 중간·보통 1]' (호출이 1번이면 빈 문자열)."""
    if not votes or len(votes) < 2:
        return ""
    parts = []
    for label, count in Counter(votes).most_common():
        risk, clearance = label.split("/")
        parts.append(f"{RISK_LABEL.get(risk, risk)}·{CLEARANCE_LABEL.get(clearance, clearance)} {count}")
    return f" [투표 {', '.join(parts)}]"


def object_mode_diagnostics(scene: ScenePayload, judgments: dict, scored: list, chosen: dict,
                            ablation: frozenset, variant: frozenset, names: list, target=None) -> list:
    stats = LAST_LLM_STATS
    lines = [f"[Diag] 입력 조건: {describe_ablation(ablation)}, prompt-variant={describe_prompt_variant(variant)}, 방식=물건별 판단"]
    if stats.get("cached"):
        lines.append("[Diag] LLM 판단 재사용 (같은 물건 구성의 첫 판단, 캐시) | LLM 호출 없음")
    elif stats:
        calls = stats.get("calls", 1)
        how = f" ({calls}회 동시 호출, 물건별 다수결)" if calls > 1 else ""
        lines.append(f"[Diag] LLM 응답 시간 {stats.get('seconds')}초{how} | 토큰 입력 {stats.get('inputTokens')} / 출력 {stats.get('outputTokens')}")
    elif not names:
        lines.append("[Diag] 평가 대상 물건이 없어 LLM을 호출하지 않았습니다.")
    for n in names:
        j = judgments.get(n)
        if j is None:
            lines.append(f"[Diag]   - {n}: 판단 누락 (감점하지 않음)")
            continue
        extra = ""
        if hasattr(j, "workArea"):
            extra = (f" / {'전자기기' if j.isElectronic else '비전자'} / 종류 {HAZARD_LABEL.get(j.hazardType, j.hazardType)} / 작업 공간 "
                     f"{WORK_AREA_LABEL.get(j.workArea, j.workArea)}({WORK_AREA_DEPTH_M.get(j.workArea, 0):.2f} m)")
            if hasattr(j, "relation"):
                extra += f" / 관계 {RELATION_LABEL.get(j.relation, j.relation)}"
            if hasattr(j, "contextFit"):
                extra += f" / 맥락 {CONTEXT_FIT_LABEL.get(j.contextFit, j.contextFit)} ({j.contextBasis.strip()})"
        lines.append(f"[Diag]   - {n} = {j.displayName}: 위험 {RISK_LABEL.get(j.risk, j.risk)} / 필요 거리 "
                     f"{CLEARANCE_LABEL.get(j.requiredClearance, j.requiredClearance)}({CLEARANCE_M.get(j.requiredClearance, 0):.1f} m)"
                     f"{extra}{describe_votes(LAST_JUDGMENT_VOTES.get(n))} | {j.basis.strip()}")
    target_liquid = scene.targetObject is not None and scene.targetObject.semantic.containsLiquid
    odd = [n for n in names if n in judgments and getattr(judgments[n], "isElectronic", False)
           and target_liquid and judgments[n].hazardType != "electrical"]
    if odd:
        lines.append(f"[Diag] 경고: 전자기기로 판단했지만 위험 종류가 침수·전기가 아님 (프롬프트 우선순위 미준수): {', '.join(odd)}")
    if target is not None:
        lines.append(f"[Diag]   - (컵) 가장자리 민감도 {EDGE_LABEL.get(target.edgeSensitivity, target.edgeSensitivity)} "
                     f"(여유 {EDGE_MARGIN_M.get(target.edgeSensitivity, 0):.2f} m, 최대 감점 {EDGE_PENALTY.get(target.edgeSensitivity, 0):.0f}) "
                     f"| {target.basis.strip()}")
    unknown = [n for n in judgments if n not in names]
    if unknown:
        lines.append(f"[Diag] 평가 대상이 아닌 물건 판단(무시): {', '.join(unknown)}")
    leaks = [w for j in judgments.values() for w in english_words(j.basis)]
    if leaks:
        lines.append(f"[Diag] 근거 문장에 노출된 영어 단어: {', '.join(dict.fromkeys(leaks))}")
    zone_txt = "구역 안" if chosen["inside"] else "구역 밖"
    lines.append(f"[Diag] 후보 {len(scored)}개 (구역 안 {sum(sc['inside'] for sc in scored)}개) | 선택: {chosen['id']} ({zone_txt}) "
                 f"근접 {chosen['center']:.1f} / 안전 {chosen['safety']:.1f} / 총점 {chosen['total']:.1f}")
    if not any(sc["inside"] for sc in scored):
        z = scene.targetZone
        lines.append(f"[Diag] 경고: 목표 구역(중심 {z.centerX:.2f}, {z.centerZ:.2f}) 안에 후보 대표점이 없어 이 배치로는 성공할 수 없습니다. "
                     "StageData의 Target Zone 위치(targetZoneCenterXZ)를 대표점 격자에 맞게 옮기세요.")
    fmt = lambda sc: f"{sc['id']} 근접 {sc['center']:.0f}/안전 {sc['safety']:.0f}/총 {sc['total']:.1f}" if sc else "(없음)"
    best_in = next((sc for sc in scored if sc["inside"]), None)
    best_out = next((sc for sc in scored if not sc["inside"]), None)
    lines.append(f"[Diag] 구역 안 최고: {fmt(best_in)} || 구역 밖 최고: {fmt(best_out)}")
    parts = [f"{n} {d:.2f}m -{p:.0f}" for n, d, p in sorted(chosen["details"], key=lambda x: -x[2]) if p > 0.05]
    parts += [f"{n} 작업 공간 -{p:.0f}" for n, p in sorted(chosen.get("work", []), key=lambda x: -x[1]) if p > 0.05]
    parts += [f"{n} 함께 쓰는데 멂 {d:.2f}m -{p:.0f}" for n, d, p in sorted(chosen.get("near", []), key=lambda x: -x[2]) if p > 0.05]
    edge_d, edge_p = chosen.get("edge", (None, 0.0))
    if edge_p > 0.05:
        parts.append(f"가장자리 {edge_d:.2f}m -{edge_p:.0f}")
    lines.append(f"[Diag] 선택 지지면 감점 내역: {', '.join(parts) or '없음'}")
    if "context" in chosen:
        fits = ", ".join(f"{n} 간격 {g:.2f}m 적합 {f:.2f}({CONTEXT_FIT_LABEL.get(c, c)})" for n, g, f, c in chosen["contextDetails"])
        excluded = sum(1 for sc in scored if sc.get("excluded"))
        lines.append(f"[Diag] 맥락 적합도 {chosen['context']:.0f} ({fits or '끌림·피함 물건 없음'}) | 가중치 "
                     + "/".join(str(w) for w in context_score_weights())
                     + f" | 하드 제약 제외 {excluded}/{len(scored)}"
                     + (" | 경고: 모든 후보가 하드 제약 위반 -> 제약 없이 선택" if chosen.get("violations") and not chosen.get("excluded") else ""))
    return lines


# -------------------------------------------------------------
# 플레이어 화면 설명: 결과와 힌트만 보여 준다 (거리·점수·AI 판단 근거는 숨김, 진단 로그에는 모두 남김)
#   실패: 같은 스테이지에서 실패가 반복될수록 힌트가 구체적이 된다 (1: 막연한 방향, 2: 물건의 성질, 3+: 물건 지목)
#   성공: 결과만. 1~2성이면 가벼운 힌트 한 줄
# -------------------------------------------------------------
HINT_STATE = {"stageId": None, "failures": 0, "partials": 0}

# 물건별 판단 캐시: LLM 입력(모델·온도·프롬프트)이 같으면 처음 받은 판단을 다시 쓴다.
#   물건별 판단 방식의 입력에는 배치 위치가 들어가지 않으므로, 같은 스테이지에서 배치만 바꾼 재제출은 입력이 같다.
#   -> 같은 배치는 항상 같은 결과(공정성), 두 번째 제출부터 LLM 호출 없음(속도).
#   환경변수 PLACEMENT_JUDGMENT_CACHE=0 이면 끈다 (판단의 흔들림 자체를 측정할 때).
JUDGMENT_CACHE = {}


def judgment_cache_enabled() -> bool:
    return os.getenv("PLACEMENT_JUDGMENT_CACHE", "1").strip() != "0"


def describe_judgment_cache() -> str:
    return ("켜짐 (같은 물건 구성이면 첫 LLM 판단 재사용, Play마다 초기화)" if judgment_cache_enabled()
            else "꺼짐 (PLACEMENT_JUDGMENT_CACHE=0, 매번 새로 판단)")


def judgment_cache_key(system_prompt: str, user_prompt: str) -> str:
    raw = "\n".join([active_model(), str(active_temperature()), str(judgment_votes()), system_prompt, user_prompt])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


# 물건별 판단 다수결: 캐시가 없는 판단(스테이지의 첫 제출)에서 LLM을 여러 번 동시에 호출하고 물건마다 다수 판단을 쓴다.
#   temperature 0에서도 판단이 가끔 흔들리고(Stage 3 Phone 1/6), 캐시 때문에 첫 판단이 그 스테이지의 판단으로 고정되므로
#   첫 판단의 흔들림을 줄인다. 동시에 호출하므로 응답 시간은 거의 같고, 이후 제출은 캐시를 쓴다.
#   환경변수 PLACEMENT_JUDGMENT_VOTES=1 이면 한 번만 호출한다 (1~7, 기본 3).
DEFAULT_JUDGMENT_VOTES = 3
MAX_JUDGMENT_VOTES = 7
RISK_RANK = {"low": 0, "medium": 1, "high": 2}
CLEARANCE_RANK = {"none": 0, "small": 1, "medium": 2, "large": 3}
LAST_JUDGMENT_VOTES = {}    # 직전 평가의 물건별 개별 호출 판단 ["high/large", ...] (진단·실험 기록용)
LAST_RELATION_VOTES = {}    # 직전 평가의 물건별 개별 호출 관계 판단 ["nearby", "none", ...] (affordance 변형, 실험 기록용)
LAST_CONTEXT_VOTES = {}     # 직전 평가의 물건별 개별 호출 맥락 적합도 ["attract_close", ...] (context-score 변형, 실험 기록용)


def judgment_votes() -> int:
    raw = os.getenv("PLACEMENT_JUDGMENT_VOTES", "").strip()
    try:
        value = int(raw) if raw else DEFAULT_JUDGMENT_VOTES
    except ValueError:
        return DEFAULT_JUDGMENT_VOTES
    return value if 1 <= value <= MAX_JUDGMENT_VOTES else DEFAULT_JUDGMENT_VOTES


def context_votes() -> int:
    """맥락 판단(과 작업 공간 판단) 호출의 다수결 횟수. PLACEMENT_CONTEXT_VOTES로 정한다.
    정하지 않으면: 작업 공간 분리(work-separate)일 때 5회(다수결을 끈 PLACEMENT_JUDGMENT_VOTES=1이면 1회), 아니면 judgment_votes()."""
    raw = os.getenv("PLACEMENT_CONTEXT_VOTES", "").strip()
    fallback = judgment_votes()
    if fallback > 1 and work_separate_enabled(active_prompt_variants()):
        fallback = DEFAULT_CONTEXT_VOTES_SEPARATE
    try:
        value = int(raw) if raw else fallback
    except ValueError:
        return fallback
    return value if 1 <= value <= MAX_JUDGMENT_VOTES else fallback


def describe_judgment_votes() -> str:
    n = judgment_votes()
    return "1회 호출 (다수결 끔)" if n == 1 else f"{n}회 동시 호출 후 물건별 다수결 (캐시가 없는 첫 판단만)"


def vote_label(j) -> str:
    return f"{j.risk}/{j.requiredClearance}"


def aggregate_judgments(responses: list) -> list:
    """여러 응답의 물건별 판단을 하나로 합친다. 같은 (위험, 필요 거리)가 과반이면 그 판단,
    과반이 없으면 위험·필요 거리 순으로 정렬한 가운데 판단을 쓴다. 근거 문장은 고른 판단과 같은 응답에서 가져온다."""
    by_name = {}
    for parsed in responses:
        for j in parsed.objectJudgments:
            by_name.setdefault(j.objectName, []).append(j)
    merged = []
    for name, votes in by_name.items():
        counts = Counter(vote_label(j) for j in votes)
        label, count = counts.most_common(1)[0]
        if count * 2 <= len(votes):
            ordered = sorted(votes, key=lambda j: (RISK_RANK.get(j.risk, 0), CLEARANCE_RANK.get(j.requiredClearance, 0)))
            label = vote_label(ordered[(len(ordered) - 1) // 2])
        chosen = next(j for j in votes if vote_label(j) == label)
        if hasattr(chosen, "workArea"):                 # 다요인 판단: 작업 공간도 물건별 다수결 (과반 없으면 가운데)
            work = _majority_or_median([j.workArea for j in votes], WORK_AREA_RANK)
            if work != chosen.workArea:
                chosen = chosen.model_copy(update={"workArea": work})
        if hasattr(chosen, "contextFit"):               # 맥락 적합도도 물건별 다수결 (과반 없으면 가운데)
            fit = _majority_or_median([j.contextFit for j in votes], CONTEXT_FIT_RANK)
            if fit != chosen.contextFit:
                chosen = chosen.model_copy(update={"contextFit": fit})
        if hasattr(chosen, "relation"):                 # 함께 쓰는 관계도 물건별 다수결 (과반 없으면 가운데 = 3회 중 1:1:1은 없음)
            relation = _majority_or_median([j.relation for j in votes], RELATION_RANK)
            if relation != chosen.relation:
                chosen = chosen.model_copy(update={"relation": relation})
        merged.append(chosen)
    return merged


WORK_AREA_RANK = {"none": 0, "small": 1, "large": 2}
RELATION_RANK = {"none": 0, "nearby": 1}
CONTEXT_FIT_RANK = {"avoid": 0, "neutral": 1, "attract_reach": 2, "attract_close": 3}
EDGE_RANK = {"low": 0, "medium": 1, "high": 2}


def _majority_or_median(values: list, rank: dict):
    value, count = Counter(values).most_common(1)[0]
    if count * 2 > len(values):
        return value
    ordered = sorted(values, key=lambda v: rank.get(v, 0))
    return ordered[(len(ordered) - 1) // 2]


def aggregate_target(responses: list):
    """목표 물체의 가장자리 판단을 다수결로 합친다 (과반이 없으면 가운데). 다요인 판단이 아니면 None."""
    targets = [getattr(parsed, "targetJudgment", None) for parsed in responses]
    targets = [t for t in targets if t is not None]
    if not targets:
        return None
    level = _majority_or_median([t.edgeSensitivity for t in targets], EDGE_RANK)
    return next(t for t in targets if t.edgeSensitivity == level)


async def request_object_judgments(system_prompt: str, user_prompt: str) -> tuple:
    """물건별 판단을 judgment_votes()번 동시에 요청해 다수결로 합친다. 응답 시간(벽시계)과 토큰 합계를 LAST_LLM_STATS에,
    물건별 개별 판단을 LAST_JUDGMENT_VOTES에 남긴다. 반환: (물건별 판단 목록, 목표 물체 가장자리 판단 또는 None)"""
    n = judgment_votes()

    async def one_call():
        parsed = await request_llm_evaluation(system_prompt, user_prompt)
        return parsed, dict(LAST_LLM_STATS)        # 같은 태스크에서 바로 복사 (다른 호출의 기록과 섞이지 않음)

    started = time.perf_counter()
    results = await asyncio.gather(*(one_call() for _ in range(n)))
    responses = [parsed for parsed, _ in results]

    def total(key):
        values = [stats.get(key) for _, stats in results]
        return sum(values) if all(v is not None for v in values) else None

    LAST_LLM_STATS.clear()
    LAST_LLM_STATS.update(seconds=round(time.perf_counter() - started, 2), inputTokens=total("inputTokens"),
                          outputTokens=total("outputTokens"), calls=n, cached=False)
    LAST_JUDGMENT_VOTES.clear()
    LAST_RELATION_VOTES.clear()
    LAST_CONTEXT_VOTES.clear()
    for parsed in responses:
        for j in parsed.objectJudgments:
            LAST_JUDGMENT_VOTES.setdefault(j.objectName, []).append(vote_label(j))
            if hasattr(j, "relation"):
                LAST_RELATION_VOTES.setdefault(j.objectName, []).append(j.relation)
            if hasattr(j, "contextFit"):
                LAST_CONTEXT_VOTES.setdefault(j.objectName, []).append(j.contextFit)
    objects = aggregate_judgments(responses) if n > 1 else list(responses[0].objectJudgments)
    return objects, aggregate_target(responses)
FRAGILE_MATERIALS = frozenset({"Glass", "Ceramic"})


def reset_hint_state() -> None:
    """새 Unity 연결(Play) 시 실패 횟수와 판단 캐시를 초기화한다."""
    HINT_STATE.update(stageId=None, failures=0, partials=0)
    JUDGMENT_CACHE.clear()


def register_attempt(stage_id: int, success: bool) -> int:
    """실패 횟수를 갱신하고, 이번 결과가 실패면 지금까지의 연속 실패 횟수를 반환한다 (성공이면 0).
    스테이지가 바뀌거나(Unity가 보내는 stageId = 현재 스테이지 번호) 성공하면 0으로 돌아간다.
    (stageId를 보내지 않는 이전 Unity 빌드에서도 다음 스테이지로 가려면 성공해야 하므로 성공 시 초기화로 충분하다.)"""
    if HINT_STATE["stageId"] != stage_id:
        HINT_STATE.update(stageId=stage_id, failures=0, partials=0)
    if success:
        HINT_STATE["failures"] = 0
        return 0
    HINT_STATE["failures"] += 1
    return HINT_STATE["failures"]


def _has_final_consonant(word: str) -> bool:
    last = (word or " ").strip()[-1:] or " "
    code = ord(last) - 0xAC00
    return 0 <= code <= 11171 and code % 28 != 0


def josa(word: str, with_final: str, without_final: str) -> str:
    """한국어 조사: 받침이 있으면 with_final(을/과), 없으면 without_final(를/와)."""
    return word + (with_final if _has_final_consonant(word) else without_final)


def hint_category(object_name: str, scene: ScenePayload) -> str:
    semantic = build_semantic_index(scene).get(object_name)
    if is_electronic_object(object_name, build_semantic_index(scene)):
        return "전자기기가"
    if semantic is not None and semantic.containsLiquid:
        return "음료가 든 물건이"
    if semantic is not None and (semantic.isFragile or semantic.material in FRAGILE_MATERIALS):
        return "깨지기 쉬운 물건이"
    return None


def plain_display_name(judgment):
    """LLM이 붙인 번호를 표시 이름에서 뺀다 ('노트북 02' -> '노트북'). 화면(힌트, AI 판단 보기)과 기록에 쓰는 이름이며 판단 값은 그대로다."""
    name = (judgment.displayName or "").strip()
    plain = re.sub(r"[\s_#-]*\d+$", "", name).strip()
    if not plain or plain == name:
        return judgment
    return judgment.model_copy(update={"displayName": plain})


def zone_hazards(scored: list, judgments: dict) -> list:
    """구역 안 최고 후보에서 감점이 큰 순서의 물건 이름 (힌트의 근거, 화면에는 수치를 보이지 않는다)."""
    best_in = next((sc for sc in scored if sc["inside"]), None)
    if best_in is None:
        return []
    if best_in.get("tier") not in (None, "ALLOWED"):   # safety-first: 정책 거리 안의 전자기기가 원인
        return [n for n, _ in sorted(best_in["violations"], key=lambda v: v[1]) if n in judgments]
    return [n for n, _, p in sorted(best_in["details"], key=lambda d: -d[2]) if p > 5.0 and n in judgments]


def zone_work_issue(scored: list, judgments: dict):
    """구역 안 최고 후보에서 작업 공간 감점이 가장 큰 물건이 물건 거리 감점보다 크면 그 물건 이름 (힌트용), 아니면 None."""
    best_in = next((sc for sc in scored if sc["inside"]), None)
    if best_in is None or not best_in.get("work"):
        return None
    name, pen = max(best_in["work"], key=lambda w: w[1])
    top_distance = max((p for _, _, p in best_in["details"]), default=0.0)
    return name if pen > 5.0 and pen >= top_distance and name in judgments else None


def zone_near_issue(scored: list, judgments: dict):
    """구역 안 최고 후보에서 '함께 쓰는데 멀다' 감점이 가장 큰 물건이 물건 거리 감점보다 크면 그 물건 이름 (힌트용), 아니면 None."""
    best_in = next((sc for sc in scored if sc["inside"]), None)
    if best_in is None or not best_in.get("near"):
        return None
    name, _, pen = max(best_in["near"], key=lambda n: n[2])
    top_distance = max((p for _, _, p in best_in["details"]), default=0.0)
    return name if pen > 5.0 and pen >= top_distance and name in judgments else None


def zone_context_issue(scored: list, judgments: dict):
    """context-score: 구역 안 최고 후보의 맥락 적합도가 낮아(50 미만) 밀렸으면, 그 자리에서 가장 잘 맞는 끌림 물건 이름 (힌트용)."""
    best_in = next((sc for sc in scored if sc["inside"]), None)
    if best_in is None or "context" not in best_in or best_in["context"] >= 50.0:
        return None
    attract = [(n, f) for n, _, f, c in best_in["contextDetails"] if c != "avoid" and n in judgments]
    return max(attract, key=lambda a: a[1])[0] if attract else None


CONTEXT_LABEL = {"Dining": "식사 중", "Office": "업무 중", "Study": "공부 중"}


def context_label(scene: ScenePayload) -> str:
    raw = (scene.meta.spatialContext or "").strip() if scene is not None else ""
    return CONTEXT_LABEL.get(raw, raw)


class _Everything:
    def __contains__(self, item):
        return True


def movable_names(scene: ScenePayload):
    """플레이어가 옮길 수 있는 물건 (playerPlaced). 이전 payload처럼 표시가 하나도 없으면 모든 물건으로 본다."""
    placed = frozenset(o.objectName for o in scene.objects if getattr(o, "playerPlaced", False)) if scene is not None else frozenset()
    return placed or _Everything()


def failure_hint(level: int, hazards: list, judgments: dict, scene: ScenePayload, work_issue: str = None,
                 near_issue: str = None) -> str:
    movable = movable_names(scene)
    hazards = [n for n in hazards if n in movable]           # 고정 물건은 옮기라고 하지 않는다
    if near_issue is not None and near_issue not in movable:
        near_issue = None
    if work_issue is not None and work_issue not in movable:
        work_issue = None
    if near_issue is not None and work_issue is None and level >= 2:
        if level == 2:
            return "• 힌트: 지금 하는 일에 컵과 함께 쓰는 물건이 목표 구역에서 너무 멀리 있는 건 아닐까요?"
        name = judgments[near_issue].displayName.strip()
        return f"• 힌트: {josa(name, '을', '를')} 목표 구역 가까이로 옮겨 보세요. 컵과 함께 쓰는 물건이에요."
    if work_issue is not None and level >= 2:
        if level == 2:
            return "• 힌트: 물건을 쓰는 사람에게 필요한 앞쪽 공간에 컵 자리가 걸린 건 아닐까요?"
        name = judgments[work_issue].displayName.strip()
        return f"• 힌트: {name}의 앞쪽(쓰는 공간)이 목표 구역 쪽을 향하고 있어요. 방향을 돌리거나 옮겨 보세요."
    if level <= 1 and near_issue is not None and not hazards:
        return "• 힌트: AI가 목표 구역에 컵을 두기를 망설였어요. 지금 하고 있는 일에 함께 쓰는 물건이 어디 있는지 살펴보세요."
    if level <= 1 or not hazards:
        return ("• 힌트: AI가 목표 구역에 컵을 두기를 망설였어요. "
                "구역 근처에 뜨거운 커피와 함께 두기 꺼려지는 물건이 있는 것 같아요.")
    if level == 2:
        category = hint_category(hazards[0], scene)
        if category:
            return f"• 힌트: {category} 컵과 너무 가까운 건 아닐까요?"
        return "• 힌트: 컵 가까이에 있는 물건 중 뜨거운 커피와 어울리지 않는 것이 있는지 살펴보세요."
    names = [judgments[n].displayName.strip() for n in hazards[:2]]
    target = josa(names[0], "을", "를") if len(names) == 1 else f"{josa(names[0], '과', '와')} {josa(names[1], '을', '를')}"
    return f"• 힌트: {target} 목표 구역에서 조금 더 멀리 옮겨 보세요."


PARTIAL_SUCCESS_HINT = "• 힌트: 구역 근처에 조금 신경 쓰이는 물건이 있어요."
CONTEXT_PARTIAL_HINT = "• 힌트: 지금 하는 일에 함께 쓰는 물건과 컵 사이의 거리도 별점에 영향을 줘요."


def register_partial(stage_id: int, partial: bool) -> int:
    """구역 안에 놓였지만 별이 3개가 아닌 결과가 같은 스테이지에서 연속 몇 번째인지 (아니면 0으로 돌아간다).
    register_attempt 다음에 부른다 (스테이지가 바뀌면 register_attempt가 0으로 돌린다)."""
    if HINT_STATE["stageId"] != stage_id:
        HINT_STATE.update(stageId=stage_id, failures=0, partials=0)
    HINT_STATE["partials"] = HINT_STATE.get("partials", 0) + 1 if partial else 0
    return HINT_STATE["partials"]


def context_partial_hint(chosen: dict, judgments: dict, repeat: int, policy: frozenset = frozenset(),
                         scene: ScenePayload = None) -> str:
    """맥락 점수 때문에 별이 깎였을 때의 힌트. 점수를 정한 쪽을 구분한다 (region_context: 끌림 중 가장 잘 맞는 것 x 피함 중 가장 나쁜 것).
    - 피함 물건이 너무 가까움: 그 물건을 컵 자리에서 떨어뜨리라고 (AI가 든 맥락 근거를 함께)
    - 끌림 물건이 너무 멂: 그 물건을 컵 자리 쪽으로 옮기라고 (정책 물건이면 정책 거리 바로 바깥이 좋다고)
    고정 물건은 옮기라고 하지 않는다. 같은 스테이지에서 다시 별이 모자라면(repeat >= 2) 물건 이름을 알려 준다."""
    movable = movable_names(scene)
    situation = context_label(scene) or "지금 상황"
    details = [d for d in chosen.get("contextDetails") or [] if d[0] in judgments]
    attract = [(n, f) for n, _, f, level in details if level != "avoid"]
    avoid = [(n, f) for n, _, f, level in details if level == "avoid"]
    best_attract = max(attract, key=lambda a: a[1]) if attract else None
    worst_avoid = min(avoid, key=lambda a: a[1]) if avoid else None

    def basis(name):
        text = (getattr(judgments[name], "contextBasis", "") or "").strip().rstrip(".")
        return f" (AI의 판단: {text})" if text else ""

    if worst_avoid is not None and worst_avoid[1] < (best_attract[1] if best_attract else 1.0):
        name = judgments[worst_avoid[0]].displayName.strip()
        if worst_avoid[0] not in movable:
            return (f"• 힌트: {situation}에는 {josa(name, '을', '를')} 컵 가까이에 두지 않는 편이 자연스러워요{basis(worst_avoid[0])}. "
                    f"{josa(name, '은', '는')} 옮길 수 없으니, 다른 물건을 옮겨 컵이 {name}에서 먼 쪽에 놓이게 해 보세요.")
        if repeat >= 2:
            return (f"• 힌트: {situation}에는 {josa(name, '을', '를')} 컵 가까이에 두지 않는 편이 자연스러워요{basis(worst_avoid[0])}. "
                    f"{josa(name, '을', '를')} 컵 자리에서 조금 더 떨어뜨려 보세요.")
        return f"• 힌트: {situation}과 어울리지 않는 물건이 컵 자리 가까이에 있어요. 그 물건을 조금 떨어뜨려 보세요."
    if best_attract is not None:
        name = judgments[best_attract[0]].displayName.strip()
        where = "전기 물건이라 0.8 m 안에는 컵을 놓지 않으니, 그 거리 바로 바깥" if best_attract[0] in policy else "컵 자리 가까이"
        if best_attract[0] not in movable:
            return (f"• 힌트: {situation}에는 {josa(name, '을', '를')} 컵과 함께 써요{basis(best_attract[0])}. "
                    f"{josa(name, '은', '는')} 옮길 수 없으니, 다른 물건을 옮겨 컵이 {name} 근처"
                    f"{'(0.8 m 바로 바깥)' if best_attract[0] in policy else ''}에 놓이게 해 보세요.")
        if repeat >= 2:
            return (f"• 힌트: {situation}에는 {josa(name, '을', '를')} 컵과 함께 써요{basis(best_attract[0])}. "
                    f"{where}에 오도록 {josa(name, '을', '를')} 옮겨 보세요.")
        return f"• 힌트: {situation}에 컵과 함께 쓰는 물건이 컵 자리에서 너무 멀어요. 그 물건을 조금 가까이 옮겨 보세요."
    return CONTEXT_PARTIAL_HINT


def player_reasoning(chosen: dict, stars: int, failure_level: int, hazards: list, judgments: dict,
                     scene: ScenePayload, work_issue: str = None, near_issue: str = None, partial_repeat: int = 1) -> str:
    if not chosen["inside"]:
        return "\n".join([_position_line(False), failure_hint(failure_level, hazards, judgments, scene, work_issue, near_issue),
                          _verdict_line(False, 0, chosen["total"])])
    lines = [_position_line(True), _verdict_line(True, stars, chosen["total"])]
    if stars < 3:
        # 맥락 적합도 때문에 별이 깎였으면 (안전은 충분한데 맥락 점수가 낮음) 그쪽을 알려 준다
        context_low = chosen.get("context", 100.0) < 60.0 and chosen["safety"] >= 85.0
        lines.append(context_partial_hint(chosen, judgments, partial_repeat, policy_objects(scene), scene) if context_low
                     else PARTIAL_SUCCESS_HINT)
    return "\n".join(lines)


# 진행 알림: main.py가 요청마다 WebSocket으로 보내는 함수를 넣는다 (Unity 대기 문구). 없으면 아무것도 하지 않는다.
# 단계: start(판단 요청 시작) / risk / context / work (각 판단이 끝남). 판단 캐시를 쓰면 보내지 않는다.
PROGRESS_CALLBACK = contextvars.ContextVar("PROGRESS_CALLBACK", default=None)


async def report_progress(stage: str) -> None:
    callback = PROGRESS_CALLBACK.get()
    if callback is None:
        return
    try:
        await callback(stage)
    except Exception as e:  # noqa: BLE001 - 진행 알림 실패가 평가를 막으면 안 된다
        print(f"[Server Warning] 진행 알림 실패: {e}")


async def evaluate_with_object_judgment(scene: ScenePayload, regions: list, ablation: frozenset,
                                        variant: frozenset) -> dict:
    names = judged_object_names(scene)
    LAST_LLM_STATS.clear()
    LAST_JUDGMENT_VOTES.clear()
    LAST_RELATION_VOTES.clear()
    LAST_CONTEXT_VOTES.clear()
    LAST_WORK_VOTES.clear()
    if names:
        risk_ablation = risk_judgment_ablation(ablation, variant)   # risk-no-context: 위험 판단은 활동 문장 없이
        system_prompt = build_object_judgment_prompt(scene, risk_ablation, variant)
        user_prompt = build_object_judgment_user_prompt(scene, risk_ablation, variant)
        key = judgment_cache_key(system_prompt, user_prompt)
        cached = JUDGMENT_CACHE.get(key) if judgment_cache_enabled() else None
        split = safety_first_enabled(variant)      # 안전 우선: 맥락 판단은 위험 항목 없이 따로 묻는다 (동시에)
        if split:
            context_user = build_context_fit_user_prompt(scene, ablation, variant)
            key = judgment_cache_key(system_prompt + build_context_fit_prompt(variant)
                                     + (WORK_AREA_PROMPT if work_separate_enabled(variant) else ""), user_prompt + context_user)
            cached = JUDGMENT_CACHE.get(key) if judgment_cache_enabled() else None
        if cached is not None:
            LAST_LLM_STATS.update(cached=True, seconds=0.0, inputTokens=0, outputTokens=0)
            objects, target = cached
        elif split:
            async def risk_call():                # 통계는 끝난 직후 같은 태스크에서 복사 (맥락 호출이 LAST_LLM_STATS를 덮어쓰므로)
                result = await request_object_judgments(system_prompt, user_prompt)
                stats = dict(LAST_LLM_STATS)
                await report_progress("risk")
                return result, stats
            separate = work_separate_enabled(variant)  # 작업 공간을 세 번째 호출로 (맥락 판단 호출은 맥락만)

            async def context_call():
                result = await request_context_fits(build_context_fit_prompt(variant), context_user,
                                                    with_work="risk-no-context" in variant and not separate)
                await report_progress("context")
                if not separate:
                    await report_progress("work")
                return result

            async def work_call():
                if not separate:
                    return {}, {}, {"inputTokens": 0, "outputTokens": 0}
                result = await request_work_areas(WORK_AREA_PROMPT, context_user)
                await report_progress("work")
                return result
            started = time.perf_counter()
            await report_progress("start")
            ((objects, target), risk_stats), (fits, fit_votes, fit_stats), (works, work_votes, work_stats) = await asyncio.gather(
                risk_call(), context_call(), work_call())
            if separate:
                fits = {n: fits.get(n, ("neutral", ""))[:2] + (works[n],) for n in works} | \
                       {n: f for n, f in fits.items() if n not in works}
                fit_stats = {k: fit_stats[k] + work_stats[k] for k in fit_stats}
                LAST_WORK_VOTES.clear()
                LAST_WORK_VOTES.update(work_votes)
            objects = merge_context_fits(objects, fits)
            LAST_CONTEXT_VOTES.clear()
            LAST_CONTEXT_VOTES.update(fit_votes)
            LAST_LLM_STATS.clear()
            LAST_LLM_STATS.update(risk_stats)
            LAST_LLM_STATS.update(seconds=round(time.perf_counter() - started, 2), contextCalls=context_votes(),
                                  inputTokens=(risk_stats.get("inputTokens") or 0) + fit_stats["inputTokens"],
                                  outputTokens=(risk_stats.get("outputTokens") or 0) + fit_stats["outputTokens"])
            if judgment_cache_enabled():
                JUDGMENT_CACHE[key] = (objects, target)
        else:
            objects, target = await request_object_judgments(system_prompt, user_prompt)
            if judgment_cache_enabled():
                JUDGMENT_CACHE[key] = (objects, target)
        objects = [plain_display_name(j) for j in objects]
        judgments = {j.objectName: j for j in objects if j.objectName in names}
        raw = {j.objectName: j for j in objects}
    else:
        judgments, raw, target = {}, {}, None

    LAST_ONTOLOGY_FLOORS.clear()
    if "ontology-floor" in variant:              # 온톨로지 하한: 지식이 정한 최솟값까지 서버가 올린다 (결정적)
        judgments, raised = apply_ontology_floors(judgments, scene, physical="risk-no-context" in variant)
        LAST_ONTOLOGY_FLOORS.extend(raised)
    scored = score_regions_by_judgment(scene, judgments, target, variant)
    chosen = scored[0]
    if chosen.get("excluded") and safety_first_enabled(variant):
        return no_safe_placement_result(scene, judgments, raw, scored, target, ablation, variant, names)
    stars = _baseline_stars(chosen["inside"], chosen["total"])
    selected_region, target_pos = inject_coordinates(regions, chosen["id"])   # Coordinate Injection (Unity 대표점)
    zone = scene.targetZone
    reached = is_inside_target_zone(target_pos, zone.centerX, zone.centerZ, zone.sizeX, zone.sizeZ)

    failure_level = register_attempt(scene.stageId, reached)
    partial_repeat = register_partial(scene.stageId, reached and stars < 3)
    hazards = zone_hazards(scored, judgments)
    reasoning = player_reasoning(chosen, stars, failure_level, hazards, judgments, scene, zone_work_issue(scored, judgments),
                                 zone_near_issue(scored, judgments) or zone_context_issue(scored, judgments), partial_repeat)

    if DIAGNOSTICS_ENABLED:
        try:
            for line in object_mode_diagnostics(scene, raw, scored, chosen, ablation, variant, names, target):
                print(line)
            print(f"[Diag] 플레이어 화면: {'실패 ' + str(failure_level) + '회째 힌트' if not reached else str(stars) + '성'} "
                  f"| 상세 설명(비공개): {object_mode_reasoning(chosen, judgments, stars).replace(chr(10), ' ')}")
        except Exception as e:  # noqa: BLE001 - 진단 실패가 평가를 막으면 안 된다
            print(f"[Diag] 진단 로그 생성 실패: {e}")
    write_object_mode_record(scene, judgments, scored, chosen, stars, ablation, variant, target)

    result = StageEvaluationResult(
        status="success",
        selectedRegionId=selected_region.get("regionId", ""),
        targetPlacementPos=target_pos,
        isTargetReached=reached,
        metrics=StageMetrics(centerProximityScore=round(chosen["center"], 1),
                             obstacleSafetyScore=round(chosen["safety"], 1)),
        totalScore=round(chosen["total"], 1),
        stars=stars if reached else 0,
        reasoning=reasoning,
        aiJudgments=[AiJudgmentDto(displayName=judgments[n].displayName, risk=judgments[n].risk,
                                   requiredClearance=judgments[n].requiredClearance,
                                   clearanceMeters=CLEARANCE_M.get(judgments[n].requiredClearance, 0.0),
                                   hazardType=HAZARD_LABEL.get(getattr(judgments[n], "hazardType", ""), ""),
                                   workArea=getattr(judgments[n], "workArea", ""),
                                   relation=getattr(judgments[n], "relation", ""),
                                   contextBasis=(getattr(judgments[n], "contextBasis", "") or "").strip(),
                                   contextFit=("" if not hasattr(judgments[n], "contextFit") else
                                               applied_context_fit(judgments[n], next((o for o in scene.objects if o.objectName == n), None), scene.targetObject)
                                               if safety_first_enabled(variant) else    # 안전 우선: 물건 분류 표만 적용
                                               effective_context_fit(judgments[n], next((o for o in scene.objects if o.objectName == n), None), scene.targetObject)))
                     for n in names if n in judgments],
        edgeSensitivity=target.edgeSensitivity if target is not None else "",
    ).model_dump()
    if chosen.get("points"):                # 점수 쌓기: Unity 결과 화면의 항목별 점수 (있을 때만 보낸다)
        result["scoreBreakdown"] = score_breakdown(chosen["points"])
        deduction, edge_name = chosen.get("objectEdge", (0.0, ""))
        if reached and deduction >= 1.0:    # 플레이어 물건의 가장자리 감점을 결과 설명에 덧붙인다
            obj = next((o for o in scene.objects if o.objectName == edge_name), None)
            label = ontology.TYPE_LABEL.get(obj.semantic.objectType, "물건") if obj is not None else "물건"
            result["reasoning"] += (f"\n{label}이(가) 테이블 가장자리에 있어 떨어질 수 있어 {deduction:g}점을 뺐습니다. "
                                    f"물건을 가장자리에서 {OBJECT_EDGE_SAFE_M * 100:.0f} cm 넘게 안쪽에 두면 감점이 없습니다.")
    result["overlay"] = overlay_payload(scene, judgments, scored, chosen, variant)
    return result


def overlay_payload(scene, judgments, scored, chosen, variant) -> dict:
    """Unity가 'AI 판단 보기'에서 테이블 위에 그리는 정보. 판단을 서버 규칙으로 바꾼 값과 후보별 결과만 담는다.
    - objects: 물건마다 정책 물건 여부(정책 거리 원), 필요 거리(m), 앞쪽 작업 공간 깊이(m)
    - candidates: 후보 Region의 대표점, 총점, 단계(ALLOWED / RISKY / FORBIDDEN), 선택 여부
    좌표는 Unity가 보낸 대표점 그대로이며 새로 만든 좌표가 아니다 (Coordinate Injection과 같은 출처)."""
    policy = policy_objects(scene) if safety_first_enabled(variant) else frozenset()
    objects = []
    for o in scene.objects:
        j = judgments.get(o.objectName)
        if j is None and o.objectName not in policy:
            continue                              # 판단이 없는 물건(지지면 등)은 그릴 것이 없다
        objects.append({
            "objectName": o.objectName,
            "policy": o.objectName in policy,
            "clearance": CLEARANCE_M.get(j.requiredClearance, 0.0) if j is not None else 0.0,
            "workDepth": WORK_AREA_DEPTH_M.get(getattr(j, "workArea", "") or "none", 0.0) if j is not None else 0.0,
            "workSide": WORK_AREA_SIDE_M,
        })
    candidates = []
    for sc in scored:
        c = sc["region"].centroid
        candidates.append({"regionId": sc["id"], "x": c.x, "y": c.y, "z": c.z, "total": round(sc["total"], 1),
                           "tier": sc.get("tier", ""), "selected": sc is chosen and not sc.get("excluded", False)})
    return {"policyDistance": safety_distance() if policy else 0.0, "objects": objects, "candidates": candidates}


SCORE_ITEM_LABEL = {"proximity": "목표 구역", "distance": "주변 물건 거리", "work": "작업 공간", "edge": "컵과 테이블 끝",
                    "context": "맥락", "objectEdge": "물건 걸침 (테이블 끝)"}


def score_breakdown(points: dict) -> list:
    """항목별 점수 [{key, label, points, max}] (점수 쌓기 배점 순서). 물건 가장자리 감점은 max 0, points <= 0으로 덧붙인다."""
    items = [{"key": k, "label": SCORE_ITEM_LABEL[k], "points": round(points.get(k, 0.0), 1), "max": ADDITIVE_POINTS[k]}
             for k in ADDITIVE_POINTS]
    if points.get("objectEdge", 0.0) < 0.0:
        items.append({"key": "objectEdge", "label": SCORE_ITEM_LABEL["objectEdge"], "points": round(points["objectEdge"], 1),
                      "max": 0.0})
    return items


def no_safe_placement_result(scene, judgments, raw, scored, target, ablation, variant, names) -> dict:
    """safety-first: 허용(ALLOWED) 후보가 없으면 컵을 놓지 않는다. 좌표는 주입하지 않고 noSafePlacement로 알린다."""
    register_attempt(scene.stageId, False)
    close = sorted({n for sc in scored for n, _ in sc["violations"]})
    types = {o.objectName: o.semantic.objectType for o in scene.objects}
    shown = list(dict.fromkeys(judgments[n].displayName.strip() if n in judgments else ontology.TYPE_LABEL.get(types.get(n), n)
                               for n in close))[:2]
    who = f"{'·'.join(shown)} 같은 " if shown else ""
    reasoning = "\n".join([
        "• 목표 위치: AI가 컵을 놓을 안전한 자리를 찾지 못해 컵을 놓지 않았습니다.",
        f"• 힌트: {who}전자기기에서 {safety_distance():g} m 이상 떨어진 자리가 목표 구역 근처에 있어야 해요.",
        "• 종합 판정: 안전한 자리가 없어 별점을 획득하지 못했습니다.",
    ])
    if DIAGNOSTICS_ENABLED:
        try:
            for line in object_mode_diagnostics(scene, raw, scored, scored[0], ablation, variant, names, target):
                print(line)
            print(f"[Diag] 안전한 자리 없음: 허용 후보 0/{len(scored)} (정책 거리 {safety_distance():g} m 안의 물건: {', '.join(close) or '-'})")
        except Exception as e:  # noqa: BLE001
            print(f"[Diag] 진단 로그 생성 실패: {e}")
    write_object_mode_record(scene, judgments, scored, scored[0], 0, ablation, variant, target, no_safe=True)
    result = StageEvaluationResult(
        status="success", selectedRegionId="", targetPlacementPos=Vector3Dto(x=0.0, y=0.0, z=0.0),
        isTargetReached=False, metrics=StageMetrics(centerProximityScore=0.0, obstacleSafetyScore=0.0),
        totalScore=0.0, stars=0, reasoning=reasoning,
        aiJudgments=[AiJudgmentDto(displayName=judgments[n].displayName, risk=judgments[n].risk,
                                   requiredClearance=judgments[n].requiredClearance,
                                   clearanceMeters=CLEARANCE_M.get(judgments[n].requiredClearance, 0.0),
                                   hazardType=HAZARD_LABEL.get(getattr(judgments[n], "hazardType", ""), ""),
                                   workArea=getattr(judgments[n], "workArea", ""),
                                   contextFit=applied_context_fit(judgments[n], next((o for o in scene.objects if o.objectName == n), None),
                                                                  scene.targetObject) if hasattr(judgments[n], "contextFit") else "")
                     for n in names if n in judgments],
        edgeSensitivity=target.edgeSensitivity if target is not None else "",
    ).model_dump()
    result["noSafePlacement"] = True       # Unity: 컵을 놓지 않고 결과 화면만 보여 준다
    result["overlay"] = overlay_payload(scene, judgments, scored, None, variant)
    return result


def write_object_mode_record(scene, judgments, scored, chosen, stars, ablation, variant, target=None, no_safe=False) -> None:
    path = experiment_log_path()
    if not path:
        return
    try:
        semantic_index = build_semantic_index(scene)
        nearest = sorted(chosen["region"].distancesToObjects, key=lambda d: d.distance)[:3]

        def nearby(d):
            j = judgments.get(d.objectName)
            sem = semantic_index.get(d.objectName)
            item = {"name": d.objectName, "objectType": sem.objectType if sem is not None else None,
                    "distance": round(d.distance, 3), "risk": j.risk if j else None,
                    "requiredClearance": j.requiredClearance if j else None,
                    "penalty": round(object_penalty(j, d.distance), 1) if j else None}
            item.update(relative_distance(scene, chosen["region"], d.distance))
            return item

        record = {
            "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
            "mode": "object-judgment", "model": active_model(), "temperature": active_temperature(),
            "fingerprint": prompt_fingerprint(), "ablation": sorted(ablation), "variant": sorted(variant),
            "stageId": scene.stageId, "regionCount": len(scene.regions), "selectedRegionId": chosen["id"],
            "context": {"spatialContext": scene.meta.spatialContext, "activityContext": scene.meta.activityContext},
            "insideTargetZone": chosen["inside"], "nearest": [nearby(d) for d in nearest],
            "objectJudgments": [{"name": j.objectName, "displayName": j.displayName, "risk": j.risk,
                                 "requiredClearance": j.requiredClearance, "basis": j.basis,
                                 **({"isElectronic": j.isElectronic, "hazardType": j.hazardType, "workArea": j.workArea}
                                    if hasattr(j, "workArea") else {}),
                                 **({"relation": j.relation} if hasattr(j, "relation") else {}),
                                 **({"contextFit": j.contextFit, "contextBasis": j.contextBasis} if hasattr(j, "contextFit") else {})}
                                for j in judgments.values()],
            "targetJudgment": ({"edgeSensitivity": target.edgeSensitivity, "basis": target.basis}
                               if target is not None else None),
            "work": [{"name": n, "penalty": round(p, 1)} for n, p in chosen.get("work", [])],
            "near": [{"name": n, "distance": round(d, 3), "penalty": round(p, 1)} for n, d, p in chosen.get("near", [])],
            "edge": {"distance": None if chosen.get("edge", (None, 0))[0] is None else round(chosen["edge"][0], 3),
                     "penalty": round(chosen.get("edge", (None, 0.0))[1], 1)},
            "riskAssessment": [{"name": j.objectName, "risk": j.risk} for j in judgments.values()],
            "candidateEvaluations": [{"regionId": sc["id"], "center": sc["center"], "safety": sc["safety"],
                                      "total": sc["total"], "inside": sc["inside"],
                                      **({"context": sc["context"], "excluded": sc.get("excluded", False)} if "context" in sc else {})}
                                     for sc in scored],
            "centerProximityScore": chosen["center"], "obstacleSafetyScore": chosen["safety"],
            "totalScore": chosen["total"], "stars": stars, "isTargetReached": chosen["inside"],
            "llm": dict(LAST_LLM_STATS),
            "judgmentVotes": {name: list(v) for name, v in LAST_JUDGMENT_VOTES.items()},   # 다수결 전 개별 호출 판단
        }
        if no_safe:
            # 컵을 놓지 않았다: Unity로 보낸 응답과 같게 선택 없음으로 기록하고, 제외된 후보 중 1위는 참고로만 남긴다
            record["bestExcluded"] = {"regionId": chosen["id"], "total": chosen["total"], "inside": chosen["inside"]}
            record.update({"selectedRegionId": "", "insideTargetZone": False, "isTargetReached": False,
                           "totalScore": 0.0, "centerProximityScore": 0.0, "obstacleSafetyScore": 0.0})
        if LAST_RELATION_VOTES:
            record["relationVotes"] = {name: list(v) for name, v in LAST_RELATION_VOTES.items()}
        if LAST_CONTEXT_VOTES:
            record["contextVotes"] = {name: list(v) for name, v in LAST_CONTEXT_VOTES.items()}
        if LAST_ONTOLOGY_FLOORS:
            record["ontologyFloors"] = list(LAST_ONTOLOGY_FLOORS)
        if LAST_WORK_VOTES:
            record["workVotes"] = {name: list(v) for name, v in LAST_WORK_VOTES.items()}
        if "tier" in chosen:                       # safety-first: 후보 등급
            tiers = Counter(sc["tier"] for sc in scored)
            record["safetyFirst"] = {"distance": safety_distance(), "noSafePlacement": no_safe,
                                     "allowed": tiers.get("ALLOWED", 0), "risky": tiers.get("RISKY", 0),
                                     "forbidden": tiers.get("FORBIDDEN", 0), "chosenTier": chosen["tier"],
                                     "policyObjects": sorted(policy_objects(scene)),
                                     "points": None if no_safe else chosen.get("points"),
                                     "sameUseContainers": sorted(o.objectName for o in scene.objects
                                                                 if same_use_container(o, scene.targetObject))}
        if "context" in chosen:                    # context-score: 맥락 적합도와 하드 제약
            record["contextScore"] = chosen["context"]
            record["contextDetails"] = [{"name": n, "gap": g, "fit": f, "contextFit": c} for n, g, f, c in chosen["contextDetails"]]
            record["weights"] = list(context_score_weights())
            record["excludedCount"] = sum(1 for sc in scored if sc.get("excluded"))
            record["hardFallback"] = bool(chosen.get("violations")) and not chosen.get("excluded")
            record["safetyOnlyBest"] = max(scored, key=lambda sc: (server_total(sc["center"], sc["safety"]), sc["safety"]))["id"]
        if REPLAY_TAG:
            record["replay"] = dict(REPLAY_TAG)
        if log_scene_enabled():
            record["scene"] = scene.model_dump(mode="json")
        best_in = next((sc for sc in scored if sc["inside"]), None)
        if best_in is not None:
            # 목표 구역 자리의 상황 (컵이 구역 밖으로 가도, 구역 안이 왜 졌는지 분석할 수 있게 남긴다)
            record["zoneBest"] = {
                "regionId": best_in["id"], "safety": best_in["safety"], "total": best_in["total"],
                "objects": [{"name": n, "distance": round(d, 3), "penalty": round(pn, 1)}
                            for n, d, pn in sorted(best_in["details"], key=lambda x: x[1])],
                "work": [{"name": n, "penalty": round(p, 1)} for n, p in best_in.get("work", [])],
                "near": [{"name": n, "distance": round(d, 3), "penalty": round(p, 1)} for n, d, p in best_in.get("near", [])],
                "edgePenalty": round(best_in.get("edge", (None, 0.0))[1], 1),
            }
        folder = os.path.dirname(os.path.abspath(path))
        os.makedirs(folder, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception as e:  # noqa: BLE001
        print(f"[Log] 실험 기록 실패: {e}")
