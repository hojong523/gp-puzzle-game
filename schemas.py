"""
schemas.py
- Unity 요청 payload(ScenePayload), LLM Structured Outputs 응답 스키마, Unity 회신용 DTO(Pydantic v2)를 정의한다.
"""
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, create_model


# -------------------------------------------------------------
# 0. Unity 요청 스키마 (Unity -> Python)
#    Unity SceneContextCollector가 만든 ScenePayload JSON을 검증한다.
#    기존 payload(stageId/targetZone/meta/regions)와 호환되도록 모든 신규 필드는 선택(기본값) 필드이다.
#    알 수 없는 키는 무시한다(Pydantic 기본 동작).
# -------------------------------------------------------------
class Vector3Dto(BaseModel):
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0


class TargetZoneDto(BaseModel):
    centerX: float = 0.0
    centerZ: float = 0.0
    sizeX: float = 0.4
    sizeZ: float = 0.4


class SceneMetaDto(BaseModel):
    sceneId: str = ""
    spatialContext: str = ""
    activityContext: str = ""


class ObjectSemanticDto(BaseModel):
    """Unity ObjectSemantic 컴포넌트 값. enum은 문자열 이름으로 전달된다."""
    objectType: str = "Unknown"
    weightKg: float = 0.0
    material: str = "Unknown"
    temperature: str = "Normal"
    containsLiquid: bool = False
    isFragile: bool = False


class SceneObjectDto(BaseModel):
    objectName: str = ""
    position: Vector3Dto = Field(default_factory=Vector3Dto)
    semantic: ObjectSemanticDto = Field(default_factory=ObjectSemanticDto)
    sizeMeters: Optional[Vector3Dto] = None      # 객체 크기(m, 물건 자체 기준: 회전해도 같음). Unity가 측정하지 못하면 없음
    yawDegrees: Optional[float] = None            # 수직축 회전(도). 물건 바닥의 월드 폭 계산용 (작업 공간은 회전과 무관하게 플레이어 쪽 -Z)
    playerPlaced: bool = False                    # 플레이어가 인벤토리에서 놓은 물건인지 (고정 물건·이전 payload는 False). 물건 가장자리 감점용


class SupportSurfaceDto(BaseModel):
    supportName: str = ""
    sizeMeters: Vector3Dto = Field(default_factory=Vector3Dto)    # 지지면 월드 크기(m), y는 두께
    center: Optional[Vector3Dto] = None                           # 지지면 중심(월드, m). 가장자리 거리 계산용


class PhysicalPropertiesDto(BaseModel):
    isFlat: bool = True
    isDeformable: bool = False


class DistanceItemDto(BaseModel):
    objectName: str = ""
    distance: float = 0.0


class RegionDto(BaseModel):
    regionId: str = ""
    supportType: str = ""
    centroid: Vector3Dto = Field(default_factory=Vector3Dto)
    physicalProperties: PhysicalPropertiesDto = Field(default_factory=PhysicalPropertiesDto)
    distancesToObjects: List[DistanceItemDto] = Field(default_factory=list)


class ScenePayload(BaseModel):
    stageId: int = 1
    targetZone: TargetZoneDto = Field(default_factory=TargetZoneDto)
    meta: SceneMetaDto = Field(default_factory=SceneMetaDto)
    # Unity가 targetObject를 채우지 못하면 objectName이 빈 문자열인 객체가 전달된다.
    targetObject: Optional[SceneObjectDto] = None
    objects: List[SceneObjectDto] = Field(default_factory=list)
    supports: List[SupportSurfaceDto] = Field(default_factory=list)
    regions: List[RegionDto] = Field(default_factory=list)


# -------------------------------------------------------------
# 1. LLM Structured Output 스키마 (OpenAI response_format)
# -------------------------------------------------------------
class ObjectRiskAssessment(BaseModel):
    """선택에 앞서 LLM이 작성하는 객체별 위험 평가 (목표 물체에 대한 객체 자체의 위험, 거리와 무관)."""
    objectName: str = Field(description="평가 대상 객체의 이름. 씬 데이터(거리 목록)에 나온 이름을 그대로 사용")
    risk: Literal["low", "medium", "high"] = Field(
        description="목표 물체에 대해 이 객체가 줄 수 있는 위험의 정도 (거리와 무관한 객체 자체의 위험)")
    basis: str = Field(
        description="위험 정도의 근거. 제공된 데이터(목표 물체의 속성, 객체의 종류·속성, 공간 맥락)를 구체적으로 근거로 삼아 한국어로 작성하고, 제공되지 않은 정보는 추측하지 않음")


class NearbyDistanceAssessment(BaseModel):
    """지지면 선택 후, 선정한 지지면의 주변 객체와의 거리를 정성적으로 판단한 항목 (점수 산출 전에 작성)."""
    objectName: str = Field(description="선정한 지지면의 거리 목록(distancesToObjects)에 나온 객체 이름을 그대로 사용")
    distanceLevel: Literal["very_close", "close", "moderate", "far"] = Field(
        description="제공된 거리 값을 지지면·물체의 크기와 속성에 비추어 본 거리의 정성적 판단 (very_close=매우 가까움, close=가까움, moderate=보통, far=충분히 멂)")
    effect: str = Field(
        description="이 거리에서 앞서 평가한 위험이 커지는지 줄어드는지에 대한 한국어 설명. 제공된 데이터만 근거로 삼음")


class CandidateEvaluation(BaseModel):
    """선정에 앞서 모든 후보 지지면을 같은 기준으로 채점한 항목. 좌표는 포함하지 않는다 (Coordinate Injection)."""
    regionId: str = Field(description="후보 지지면의 regionId (입력에 있는 값을 그대로 사용)")
    centerProximityScore: float = Field(description="목표 구역 중심과의 근접도 점수 (0.0 ~ 100.0)")
    obstacleSafetyScore: float = Field(description="주변 객체로부터의 안전 점수 (0.0 ~ 100.0)")
    totalScore: float = Field(description="centerProximityScore * 0.4 + obstacleSafetyScore * 0.6")


class JudgedCandidateEvaluation(BaseModel):
    """후보마다 안전에 가장 큰 영향을 주는 주변 객체와 그 거리 단계를 먼저 쓰고, 이어서 점수를 매기는 채점 항목.
    필드 순서 = 생성 순서: 정성 판단(keyObjectName, keyObjectDistanceLevel)이 점수보다 먼저 작성된다."""
    regionId: str = Field(description="후보 지지면의 regionId (입력에 있는 값을 그대로 사용)")
    keyObjectName: str = Field(
        description="이 지지면의 거리 목록에서 위험 평가와 거리를 함께 고려할 때 안전에 가장 큰 영향을 주는 객체 이름. 거리 목록이 비어 있으면 빈 문자열")
    keyObjectDistanceLevel: Literal["very_close", "close", "moderate", "far", "none"] = Field(
        description="keyObjectName 객체까지의 거리를 지지면·물체 크기에 비추어 본 정성적 단계. 객체가 없으면 none")
    centerProximityScore: float = Field(description="목표 구역 중심과의 근접도 점수 (0.0 ~ 100.0)")
    obstacleSafetyScore: float = Field(
        description="주변 객체로부터의 안전 점수 (0.0 ~ 100.0). keyObjectName의 위험 정도와 keyObjectDistanceLevel에 맞게 매김")
    totalScore: float = Field(description="프롬프트의 총점 공식(근접도와 안전 점수의 가중합)으로 계산한 종합 점수")


class LLMPlacementEvaluation(BaseModel):
    # 필드 순서 = 생성 순서. riskAssessment를 맨 앞에 두어 점수와 선택보다 먼저 작성하게 하고,
    # 모든 후보를 채점(candidateEvaluations)한 뒤 최고점 후보를 선정하게 한다.
    # 선택 직후 distanceAssessment(거리의 정성적 판단)를 최종 점수보다 먼저 작성하게 한다.
    riskAssessment: List[ObjectRiskAssessment] = Field(
        description="선택에 앞서 먼저 작성하는 주변 객체별 위험 평가. 지지면 후보의 거리 목록에 등장하는 객체마다 한 항목씩 작성하고, 등장하는 객체가 없으면 빈 목록")
    candidateEvaluations: List[JudgedCandidateEvaluation] = Field(
        description="모든 후보 지지면을 빠짐없이 같은 기준으로 채점한 목록 (후보마다 한 항목)")
    selectedRegionId: str = Field(description="candidateEvaluations에서 totalScore가 가장 높은 지지면의 regionId")
    distanceAssessment: List[NearbyDistanceAssessment] = Field(
        description="선정한 지지면의 거리 목록에 등장하는 객체마다 한 항목씩 작성한 거리의 정성적 판단. 등장하는 객체가 없으면 빈 목록")
    isTargetReached: bool = Field(description="선정된 영역이 targetZone 범위 내에 위치하고 목표 조건을 만족하는지 여부")
    centerProximityScore: float = Field(description="목표 중심점과의 근접도 점수 (0.0 ~ 100.0)")
    obstacleSafetyScore: float = Field(description="주변 장애물(전자기기 등)로부터의 안전 여유도 점수 (0.0 ~ 100.0)")
    totalScore: float = Field(description="종합 평가 점수 (0.0 ~ 100.0)")
    stars: int = Field(description="부여할 별점 (0~3개, 실패 시 0개)")
    reasoning: str = Field(description="해당 영역을 선정하고 점수를 부여한 공간 추론 이유")


# 후보 채점 단계가 없는 이전 스키마에서는 selectedRegionId 설명도 이전 문구를 쓴다.
_SELECTED_REGION_FIELD_WITHOUT_CANDIDATES = Field(description="가장 적합하고 안전하다고 판단된 지지면의 regionId")


def _derive(name: str, exclude: set, plain_candidates: bool = False):
    """exclude: 뺄 필드. plain_candidates: 후보 채점 항목을 판단 없는 이전 형식(CandidateEvaluation)으로 쓴다."""
    fields = {}
    for n, f in LLMPlacementEvaluation.model_fields.items():
        if n in exclude:
            continue
        annotation = LLMPlacementEvaluation.model_fields[n].annotation
        if n == "selectedRegionId" and "candidateEvaluations" in exclude:
            f = _SELECTED_REGION_FIELD_WITHOUT_CANDIDATES
        if n == "candidateEvaluations" and plain_candidates:
            annotation = List[CandidateEvaluation]
        fields[n] = (annotation, f)
    return create_model(name, **fields)


# 이전 스키마들. 프롬프트 변형으로 이전 조건과 비교하기 위해 파생한다.
#   NoCandidate          : 후보 채점 없음 (riskAssessment + distanceAssessment)        <- 'no-candidate-scoring'
#   CandidateNoDistance  : 후보 채점 + riskAssessment, 거리 판단 없음                 <- 'no-distance-step'
#   NoDistance           : riskAssessment만                                            <- 'no-candidate-scoring,no-distance-step'
#   Legacy               : 셋 다 없음                                                  <- 'no-risk-step'
#   PlainCandidates      : 후보 채점에 객체·거리 판단 없음 (점수만, 이전 형식)           <- 'no-candidate-judgment'
LLMPlacementEvaluationPlainCandidates = _derive("LLMPlacementEvaluationPlainCandidates", set(), plain_candidates=True)
LLMPlacementEvaluationPlainCandidatesNoDistance = _derive(
    "LLMPlacementEvaluationPlainCandidatesNoDistance", {"distanceAssessment"}, plain_candidates=True)
LLMPlacementEvaluationNoCandidate = _derive("LLMPlacementEvaluationNoCandidate", {"candidateEvaluations"})
LLMPlacementEvaluationCandidateNoDistance = _derive("LLMPlacementEvaluationCandidateNoDistance", {"distanceAssessment"})
LLMPlacementEvaluationNoDistance = _derive("LLMPlacementEvaluationNoDistance", {"candidateEvaluations", "distanceAssessment"})
LLMPlacementEvaluationLegacy = _derive("LLMPlacementEvaluationLegacy",
                                       {"riskAssessment", "candidateEvaluations", "distanceAssessment"})


# 물건별 판단 방식 (기본): LLM은 물건마다 위험 정도와 필요한 거리를 판단하고,
# 서버가 그 판단을 각 후보 지지면의 실제 거리에 적용해 안전 점수를 계산한다.
class ObjectClearanceJudgment(BaseModel):
    """물건 하나에 대한 LLM 판단. 필드 순서 = 생성 순서: 근거를 먼저 쓰고 단계를 고른다. 좌표·점수는 없다."""
    objectName: str = Field(description="평가 대상 목록에 나온 물건 이름을 그대로 사용")
    displayName: str = Field(description="이 물건의 한국어 일반 명칭 (예: 스마트폰, 책)")
    basis: str = Field(description="위험 정도와 필요한 거리의 근거. 제공된 데이터에 근거한 한국어 한 문장")
    risk: Literal["low", "medium", "high"] = Field(description="목표 물체 가까이에 이 물건이 있을 때 생길 수 있는 위험의 정도")
    requiredClearance: Literal["none", "small", "medium", "large"] = Field(
        description="목표 물체를 이 물건으로부터 얼마나 떨어뜨려야 안전한지 (none: 붙어 있어도 됨, small: 조금, medium: 보통, large: 많이)")


class LLMObjectJudgment(BaseModel):
    objectJudgments: List[ObjectClearanceJudgment] = Field(
        description="평가 대상 물건마다 한 항목씩 빠짐없이 작성한 판단 목록")


# 다요인 판단 (기본): 위 판단에 위험 종류와 작업 공간을 더하고, 목표 물체의 가장자리 민감도를 함께 판단한다.
# 이전 판단(거리만)은 PLACEMENT_PROMPT_VARIANT=distance-only 로 쓴다. 좌표·점수는 여전히 없다.
class ObjectContextJudgment(BaseModel):
    """물건 하나에 대한 LLM 판단 (속성 충돌 + 활동 맥락). 필드 순서 = 생성 순서."""
    objectName: str = Field(description="평가 대상 목록에 나온 물건 이름을 그대로 사용")
    displayName: str = Field(description="이 물건의 한국어 일반 명칭 (예: 스마트폰, 책)")
    isElectronic: bool = Field(description="objectType 기준으로 전자기기(전기를 쓰는 물건)인지. 위험 종류를 고르기 전에 먼저 정한다")
    basis: str = Field(description="위험 종류·정도, 필요한 거리, 작업 공간의 근거. 제공된 데이터에 근거한 한국어 한 문장")
    hazardType: Literal["electrical", "heat", "breakage", "spill", "none"] = Field(
        description="목표 물체와 이 물건의 속성 충돌 중 가장 큰 위험 (electrical: 액체·전기, heat: 열, "
                    "breakage: 충돌·파손, spill: 액체로 젖거나 오염됨, none: 없음)")
    risk: Literal["low", "medium", "high"] = Field(description="목표 물체 가까이에 이 물건이 있을 때 생길 수 있는 위험의 정도")
    requiredClearance: Literal["none", "small", "medium", "large"] = Field(
        description="목표 물체를 이 물건으로부터 얼마나 떨어뜨려야 안전한지 (none: 붙어 있어도 됨, small: 조금, medium: 보통, large: 많이)")
    workArea: Literal["none", "small", "large"] = Field(
        description="진행 중인 활동에서 이 물건을 쓰려면 물건 앞쪽(사용자 쪽)에 비워 둘 공간 (none: 필요 없음, small: 조금, large: 넓게)")


class ObjectAffordanceJudgment(ObjectContextJudgment):
    """다요인 판단 + 함께 쓰는 관계 (PLACEMENT_PROMPT_VARIANT=affordance). relation은 workArea 다음에 생성된다."""
    relation: Literal["none", "nearby"] = Field(
        description="진행 중인 활동에서 목표 물체를 이 물건과 함께 쓰는지 (nearby: 함께 쓰므로 필요 거리 바깥의 손 닿는 가까이 두는 것이 "
                    "자연스러움, none: 함께 쓰지 않음)")


class ObjectContextFitJudgment(ObjectContextJudgment):
    """다요인 판단 + 맥락 적합도 (PLACEMENT_PROMPT_VARIANT=context-score). contextFit은 workArea 다음에 생성된다.
    위치는 보지 않고, 이 맥락에서 목표 물체가 그 물건과 어떤 거리 관계이면 자연스러운지만 판단한다.
    contextBasis(위험을 빼고 쓴 맥락 근거)를 먼저 생성한 뒤 contextFit을 고른다 (필드 순서 = 생성 순서)."""
    contextBasis: str = Field(
        description="위험은 빼고, 진행 중인 활동에서 사람이 목표 물체를 쓰는 동작과 이 물건을 함께 쓰는지에 대한 한국어 한 문장")
    contextFit: Literal["attract_close", "attract_reach", "neutral", "avoid"] = Field(
        description="위험과 별개로, 진행 중인 활동에서 목표 물체와 이 물건의 자연스러운 거리 관계 "
                    "(attract_close: 함께 써서 바로 옆, attract_reach: 함께 쓰며 손 닿는 거리, neutral: 상관없음, "
                    "avoid: 위험과 관계없이 이 활동에서는 떨어져 있는 것이 자연스러움. 위험만을 이유로 avoid로 하지 않음)")


class TargetEdgeJudgment(BaseModel):
    """목표 물체를 지지면 가장자리 가까이 둘 때의 위험 판단."""
    basis: str = Field(description="가장자리 민감도의 근거. 목표 물체의 속성에 근거한 한국어 한 문장")
    edgeSensitivity: Literal["low", "medium", "high"] = Field(
        description="목표 물체를 테이블 가장자리 가까이 두었을 때 떨어지거나 넘어질 경우의 위험 정도")


class LLMContextJudgment(BaseModel):
    targetJudgment: TargetEdgeJudgment = Field(description="목표 물체의 가장자리 민감도 판단")
    objectJudgments: List[ObjectContextJudgment] = Field(
        description="평가 대상 물건마다 한 항목씩 빠짐없이 작성한 판단 목록")


class LLMAffordanceJudgment(BaseModel):
    targetJudgment: TargetEdgeJudgment = Field(description="목표 물체의 가장자리 민감도 판단")
    objectJudgments: List[ObjectAffordanceJudgment] = Field(
        description="평가 대상 물건마다 한 항목씩 빠짐없이 작성한 판단 목록")


class ObjectContextFitOnly(BaseModel):
    """안전 우선(safety-first)의 맥락 판단: 위험 항목 없이 따로 묻는다 (한 호출에 섞으면 위험이 맥락 판단으로 새어 들어갔다, 실험 N·O).
    안전 거리는 서버가 보장한다고 알려 주고, 안전한 자리들 사이에서 어느 쪽이 편리한지만 판단한다. 필드 순서 = 생성 순서."""
    objectName: str = Field(description="평가 대상 목록에 나온 물건 이름을 그대로 사용")
    contextBasis: str = Field(description="진행 중인 활동에서 사람이 목표 물체를 쓰는 동작과 이 물건을 함께 쓰는지에 대한 한국어 한 문장")
    contextFit: Literal["attract_close", "attract_reach", "neutral", "avoid"] = Field(
        description="안전 거리를 지킨 자리들 가운데 이 물건과의 편리한 거리 관계 (attract_close: 바로 옆, attract_reach: 손 닿는 곳, "
                    "neutral: 상관없음, avoid: 이 활동에서는 떨어져 있는 것이 자연스러움)")


class LLMContextFitOnly(BaseModel):
    objectJudgments: List[ObjectContextFitOnly] = Field(description="평가 대상 물건마다 한 항목씩 빠짐없이 작성한 맥락 판단 목록")


class ObjectContextFitWork(ObjectContextFitOnly):
    """risk-no-context 변형의 맥락 판단: 쓰임에 따라 정하는 작업 공간(workArea)도 이 호출에서 판단한다 (위험 판단 호출은 활동 문장을 보지 않음)."""
    workArea: Literal["none", "small", "large"] = Field(
        description="진행 중인 활동에서 이 물건을 쓰려면 물건 앞쪽(사용자 쪽)에 비워 둘 공간 (none: 필요 없음, small: 조금, large: 넓게)")


class ObjectWorkAreaOnly(BaseModel):
    """work-separate 변형: 작업 공간만 따로 묻는 세 번째 호출 (맥락 판단 호출의 부담을 줄여 일관성을 본다)."""
    objectName: str = Field(description="평가 대상 목록에 나온 물건 이름을 그대로 사용")
    workBasis: str = Field(description="진행 중인 활동에서 이 물건을 지금 쓰는지, 쓴다면 앞쪽에 공간이 얼마나 필요한지에 대한 한국어 한 문장")
    workArea: Literal["none", "small", "large"] = Field(
        description="진행 중인 활동에서 이 물건을 쓰려면 물건 앞쪽(사용자 쪽)에 비워 둘 공간 (none: 필요 없음, small: 조금, large: 넓게)")


class LLMWorkAreaOnly(BaseModel):
    objectJudgments: List[ObjectWorkAreaOnly] = Field(description="평가 대상 물건마다 한 항목씩 빠짐없이 작성한 작업 공간 판단 목록")


class LLMContextFitWork(BaseModel):
    objectJudgments: List[ObjectContextFitWork] = Field(description="평가 대상 물건마다 한 항목씩 빠짐없이 작성한 맥락 판단 목록")


class LLMContextFitJudgment(BaseModel):
    targetJudgment: TargetEdgeJudgment = Field(description="목표 물체의 가장자리 민감도 판단")
    objectJudgments: List[ObjectContextFitJudgment] = Field(
        description="평가 대상 물건마다 한 항목씩 빠짐없이 작성한 판단 목록")


# -------------------------------------------------------------
# 2. Unity 회신용 DTO (Python -> Unity)
#    필드 순서와 이름은 Unity PlacementWebSocketClient.StageEvaluationResult와 일치해야 한다.
# -------------------------------------------------------------
class StageMetrics(BaseModel):
    centerProximityScore: float = Field(description="목표 구역 중심과의 근접도 점수 (0.0 ~ 100.0)")
    obstacleSafetyScore: float = Field(description="주변 장애물로부터의 안전 거리 점수 (0.0 ~ 100.0)")


class AiJudgmentDto(BaseModel):
    """결과 화면의 'AI 판단 보기'용 물건별 판단 (물건별 판단 방식에서만 채운다). 좌표·점수는 없다."""
    displayName: str = Field(description="물건의 한국어 이름")
    risk: str = Field(description="위험 정도: low / medium / high")
    requiredClearance: str = Field(description="필요 거리: none / small / medium / large")
    clearanceMeters: float = Field(description="서버 규칙의 필요 거리(m)")
    hazardType: str = Field(default="", description="위험 종류의 한국어 표시 (예: 침수·전기). 거리만 판단하는 방식이면 빈 문자열")
    workArea: str = Field(default="", description="작업 공간: none / small / large. 거리만 판단하는 방식이면 빈 문자열")
    relation: str = Field(default="", description="함께 쓰는 관계: none / nearby. 관계를 판단하지 않는 방식이면 빈 문자열")
    contextFit: str = Field(default="", description="맥락 적합도: attract_close / attract_reach / neutral / avoid. 판단하지 않는 방식이면 빈 문자열")
    contextBasis: str = Field(default="", description="맥락 판단의 근거 (LLM이 쓴 한국어 한 문장). 맥락을 판단하지 않는 방식이면 빈 문자열")


class StageEvaluationResult(BaseModel):
    status: str = Field(default="success", description="처리 상태 ('success')")
    selectedRegionId: str = Field(description="선정된 지지면의 regionId")
    targetPlacementPos: Vector3Dto = Field(description="서버가 주입한 컵 배치 좌표 (선택된 Region의 centroid)")
    isTargetReached: bool = Field(description="목표 구역 도달 여부 (LLM 판정 AND 서버 경계 검증)")
    metrics: StageMetrics
    totalScore: float = Field(description="종합 점수 (0.0 ~ 100.0)")
    stars: int = Field(description="획득 별 개수 (성공 시 1~3, 실패 시 0)")
    reasoning: str = Field(default="", description="평가 설명 텍스트")
    aiJudgments: List[AiJudgmentDto] = Field(default_factory=list,
                                             description="물건별 AI 판단 (결과 화면의 'AI 판단 보기', 물건별 판단 방식에서만)")
    edgeSensitivity: str = Field(default="", description="컵의 가장자리 민감도: low / medium / high (다요인 판단에서만)")
