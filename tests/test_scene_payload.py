"""
ScenePayload(SpatialContext + ObjectSemantic[] + Region[]) 통합 테스트.
- OpenAI API는 호출하지 않는다. LLM 호출(request_llm_evaluation)은 monkeypatch로 대체한다.
- 실행: python -m pytest tests -v
"""
import copy
import json
import math

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import evaluator
import main
from schemas import LLMPlacementEvaluation, LLMPlacementEvaluationCandidateNoDistance, LLMPlacementEvaluationLegacy, LLMPlacementEvaluationNoCandidate, LLMPlacementEvaluationNoDistance, NearbyDistanceAssessment, ObjectRiskAssessment, ScenePayload


def LLMEval(**kwargs):
    """LLM 응답 mock. riskAssessment(선택 전 위험 평가)를 지정하지 않으면 빈 목록으로 둔다."""
    kwargs.setdefault("riskAssessment", [])
    kwargs.setdefault("distanceAssessment", [])
    kwargs.setdefault("candidateEvaluations", [])
    return LLMPlacementEvaluation(**kwargs)


def semantic(object_type, weight=0.0, material="Unknown", temperature="Normal", liquid=False, fragile=False):
    return {
        "objectType": object_type, "weightKg": weight, "material": material,
        "temperature": temperature, "containsLiquid": liquid, "isFragile": fragile,
    }


def obj(name, semantic_dict, pos=(0.0, 0.05, 0.0)):
    return {"objectName": name, "position": {"x": pos[0], "y": pos[1], "z": pos[2]}, "semantic": semantic_dict}


def region(region_id, cx, cz, distances):
    return {
        "regionId": region_id, "supportType": "Table",
        "centroid": {"x": cx, "y": 0.05, "z": cz},
        "physicalProperties": {"isFlat": True, "isDeformable": False},
        "distancesToObjects": [{"objectName": n, "distance": d} for n, d in distances],
    }


@pytest.fixture
def payload():
    """Unity SceneContextCollector가 보내는 JSON과 같은 구조."""
    return {
        "stageId": 1,
        "targetZone": {"centerX": 0.62, "centerZ": 0.03, "sizeX": 0.4, "sizeZ": 0.4},
        "meta": {"sceneId": "LLMDemo_Final", "spatialContext": "Dining", "activityContext": "Eating Meal"},
        "targetObject": obj("CoffeeCup_01", semantic("CoffeeCup", 0.35, "Ceramic", "Hot", True, True)),
        "objects": [
            obj("Laptop_01(Clone)", semantic("Laptop", 1.5, "Plastic", fragile=True), (0.1, 0.05, 0.2)),
            obj("Table_01", semantic("Table", 15.0, "Wood")),
        ],
        "regions": [
            # R0: 노트북에 가깝다, R1: 노트북에서 멀다 (centroid는 TargetZone 안)
            region("Table_01.R0", 0.10, 0.10, [("Laptop_01(Clone)", 0.1), ("Book_01(Clone)", 0.9)]),
            region("Table_01.R1", 0.62, 0.03, [("Laptop_01(Clone)", 0.8), ("Book_01(Clone)", 0.2)]),
        ],
    }


LEGACY_PAYLOAD = {  # semantic/targetObject/objects 없는 기존 형식 (Assets/llm_region_summary.json 형태)
    "stageId": 1,
    "targetZone": {"centerX": 0.62, "centerZ": 0.03, "sizeX": 0.4, "sizeZ": 0.4},
    "meta": {"spatialContext": "Dining", "activityContext": "Eating Meal"},
    "regions": [region("Table_01.R0", 0.62, 0.03, [("Phone_01(Clone)", 0.686), ("Plant_01(Clone)", 0.912)])],
}


# ---------------- Pydantic 검증 ----------------
def test_parse_full_payload(payload):
    scene = ScenePayload.model_validate(payload)
    assert scene.meta.spatialContext == "Dining"
    assert scene.targetObject.semantic.temperature == "Hot"
    assert scene.targetObject.semantic.containsLiquid is True
    assert [o.semantic.objectType for o in scene.objects] == ["Laptop", "Table"]
    assert scene.regions[1].distancesToObjects[0].objectName == "Laptop_01(Clone)"


def test_parse_wrapped_and_legacy_payload():
    scene = main.parse_scene_payload({"type": "x", "payload": LEGACY_PAYLOAD})
    assert scene.targetObject is None and scene.objects == []
    assert scene.regions[0].regionId == "Table_01.R0"
    assert scene.meta.sceneId == ""


def test_parse_empty_target_object_from_jsonutility(payload):
    # JsonUtility는 null 객체를 기본값 객체로 직렬화한다.
    payload["targetObject"] = {"objectName": "", "position": {"x": 0, "y": 0, "z": 0}, "semantic": semantic("Unknown")}
    scene = ScenePayload.model_validate(payload)
    prompt = evaluator.build_system_prompt(0.62, 0.03, 0.4, 0.4, scene)
    assert "목표 물체 속성" not in prompt
    assert "뜨거운 음료가 담긴 컵" in prompt


def test_invalid_payload_raises(payload):
    payload["regions"][0]["distancesToObjects"][0]["distance"] = "not-a-number"
    with pytest.raises(ValidationError):
        ScenePayload.model_validate(payload)


# ---------------- 프롬프트 ----------------
def test_prompts_contain_context_and_semantics(payload):
    scene = ScenePayload.model_validate(payload)
    system_prompt = evaluator.build_system_prompt(0.62, 0.03, 0.4, 0.4, scene)
    user_prompt = evaluator.build_user_prompt(scene)

    assert "Dining" in system_prompt and "Eating Meal" in system_prompt
    assert "Ceramic" in system_prompt and "Hot" in system_prompt
    assert "뜨거운 음료가 담긴 컵" not in system_prompt  # 목표 물체는 데이터로 설명
    assert "[평가 지침]" in system_prompt and "stars" in system_prompt  # 기존 점수/별 규칙 유지

    assert '"objectType": "Laptop"' in user_prompt
    assert '"material": "Plastic"' in user_prompt
    view = evaluator.build_scene_view(scene)
    laptop_dist = view["regions"][0]["distancesToObjects"][0]
    assert laptop_dist["objectType"] == "Laptop"            # 거리 항목에 objectType 연결
    assert "objectType" not in view["regions"][0]["distancesToObjects"][1]  # semantic 없는 객체는 그대로


def test_legacy_prompt_unchanged_sentence():
    scene = ScenePayload.model_validate(LEGACY_PAYLOAD)
    system_prompt = evaluator.build_system_prompt(0.62, 0.03, 0.4, 0.4, scene)
    assert "목표 물체(뜨거운 음료가 담긴 컵)" in system_prompt
    assert "공간 맥락 (SpatialContext)" in system_prompt  # meta가 있으면 표시


def test_llm_schema_has_no_coordinate_fields():
    # CLAUDE.md: LLM 응답에 x/y/z 좌표 필드를 두지 않는다 (Coordinate Injection 유지)
    fields = set(LLMPlacementEvaluation.model_fields)
    assert {"x", "y", "z", "centroid", "position"}.isdisjoint(fields)
    assert "selectedRegionId" in fields


# ---------------- 규칙 기반 폴백 ----------------
def test_fallback_uses_object_type_not_name(payload):
    # 이름은 평범하지만 objectType이 Laptop -> 전자기기 가중치(30) 적용
    payload["objects"].append(obj("Gadget_A", semantic("Laptop")))
    # 이름에 phone이 들어가지만 objectType이 Book -> 전자기기 아님
    payload["objects"].append(obj("PhoneBook_B", semantic("Book")))
    scene = ScenePayload.model_validate(payload)
    index = evaluator.build_semantic_index(scene)
    assert evaluator.is_electronic_object("Gadget_A", index) is True
    assert evaluator.is_electronic_object("PhoneBook_B", index) is False
    assert evaluator.is_electronic_object("Laptop_01(Clone)", index) is True
    assert evaluator.is_electronic_object("Table_01", index) is False


def test_fallback_name_heuristic_when_no_semantic():
    assert evaluator.is_electronic_object("Phone_01(Clone)", {}) is True
    assert evaluator.is_electronic_object("Plant_01(Clone)", {}) is False


def test_fallback_selects_region_far_from_electronics(payload):
    scene = ScenePayload.model_validate(payload)
    result = main.evaluate_puzzle_stage(payload, scene)
    assert result["selectedRegionId"] == "Table_01.R1"
    assert result["targetPlacementPos"] == {"x": 0.62, "y": 0.05, "z": 0.03}
    assert result["isTargetReached"] is True


def test_fallback_legacy_payload_still_works():
    result = main.evaluate_puzzle_stage(copy.deepcopy(LEGACY_PAYLOAD))
    assert result["status"] == "success" and result["selectedRegionId"] == "Table_01.R0"


# ---------------- WebSocket end-to-end (LLM mock) ----------------
def test_websocket_llm_flow_coordinate_injection(payload, monkeypatch):
    captured = {}

    async def fake_llm(system_prompt, user_prompt):
        captured["system"], captured["user"] = system_prompt, user_prompt
        evaluator.LAST_LLM_STATS.update(seconds=1.25)        # 실제 호출처럼 응답 시간을 남긴다
        return LLMEval(
            selectedRegionId="Table_01.R1", isTargetReached=True, centerProximityScore=100.0,
            obstacleSafetyScore=80.0, totalScore=88.0, stars=3, reasoning="mock",
        )

    monkeypatch.setattr(evaluator, "request_llm_evaluation", fake_llm)

    with TestClient(main.app).websocket_connect("/ws/placement") as ws:
        ws.send_text(json.dumps(payload))
        result = ws.receive_json()

    # 기존 흐름 유지: selectedRegionId -> 서버가 centroid 좌표 주입
    assert result["selectedRegionId"] == "Table_01.R1"
    assert result["targetPlacementPos"] == {"x": 0.62, "y": 0.05, "z": 0.03}
    assert result["isTargetReached"] is True and result["stars"] == 3
    assert set(result) == {"status", "selectedRegionId", "targetPlacementPos", "isTargetReached",
                           "metrics", "totalScore", "stars", "reasoning", "aiJudgments", "edgeSensitivity", "timing"}
    assert result["timing"]["path"] == "llm" and result["timing"]["llmSeconds"] == 1.25     # 응답 지연 측정용
    assert "Ceramic" in captured["system"] and '"objectType": "Laptop"' in captured["user"]


def test_websocket_llm_hallucinated_region_id_keeps_existing_behavior(payload, monkeypatch):
    async def fake_llm(system_prompt, user_prompt):
        return LLMEval(
            selectedRegionId="Nonexistent.R9", isTargetReached=True, centerProximityScore=1.0,
            obstacleSafetyScore=1.0, totalScore=1.0, stars=1, reasoning="mock",
        )

    monkeypatch.setattr(evaluator, "request_llm_evaluation", fake_llm)
    with TestClient(main.app).websocket_connect("/ws/placement") as ws:
        ws.send_text(json.dumps(payload))
        result = ws.receive_json()
    assert result["selectedRegionId"] == "Table_01.R0"  # 기존 동작: regions[0]으로 대체 (이번 작업 범위 밖)


def test_websocket_llm_failure_falls_back(payload, monkeypatch):
    async def failing_llm(system_prompt, user_prompt):
        raise RuntimeError("api down")

    monkeypatch.setattr(evaluator, "request_llm_evaluation", failing_llm)
    with TestClient(main.app).websocket_connect("/ws/placement") as ws:
        ws.send_text(json.dumps(payload))
        result = ws.receive_json()
    assert result["reasoning"] == "Fallback rule-based evaluation"
    assert result["selectedRegionId"] == "Table_01.R1"


def test_websocket_invalid_payload_returns_fail(payload):
    payload["regions"][0]["distancesToObjects"][0]["distance"] = "bad"
    with TestClient(main.app).websocket_connect("/ws/placement") as ws:
        ws.send_text(json.dumps(payload))
        result = ws.receive_json()
    assert result == {"status": "fail", "reason": "Invalid scene payload"}


@pytest.mark.parametrize("llm_fails", [False, True])
def test_websocket_no_regions_returns_fail_and_keeps_connection(payload, monkeypatch, llm_fails):
    """후보 Region이 0개면 LLM 경로·폴백 모두 실패 응답을 보낸다. 콘솔 출력에서 KeyError가 나 연결이 끊기면 안 된다."""
    if llm_fails:                                        # 폴백 경로 (main.evaluate_puzzle_stage)
        monkeypatch.setattr(main, "evaluate_puzzle_stage_with_llm", lambda data, scene: (_ for _ in ()).throw(RuntimeError("api down")))
    empty = copy.deepcopy(payload)
    empty["regions"] = []
    with TestClient(main.app).websocket_connect("/ws/placement") as ws:
        ws.send_text(json.dumps(empty))
        assert ws.receive_json() == {"status": "fail", "reason": "No regions found"}
        ws.send_text(json.dumps(empty))                  # 같은 연결로 다시 보내도 응답한다
        assert ws.receive_json()["status"] == "fail"


def test_describe_result_handles_fail_and_success():
    assert main.describe_result({"status": "fail", "reason": "No regions found"}) == "Failed: No regions found"
    assert main.describe_result({"status": "success", "isTargetReached": True, "stars": 3, "totalScore": 94.4}) \
        == "Clear: True, Stars: 3, Score: 94.4"



# ---------------- 하위 Region / 목표 구역 참고값 ----------------
def grid_payload(payload):
    """하위 Region 방식처럼 Region이 여러 개인 payload (대표점 5개, 그중 2개가 TargetZone 안)."""
    payload = copy.deepcopy(payload)
    payload["regions"] = [
        region("Table_01.R0", -0.80, 0.00, [("Laptop_01(Clone)", 0.5)]),
        region("Table_01.R1", 0.10, 0.30, [("Laptop_01(Clone)", 0.2)]),
        region("Table_01.R2", 0.55, 0.00, [("Laptop_01(Clone)", 0.9)]),   # 목표 구역 안 (x 0.42~0.82, z -0.17~0.23)
        region("Table_01.R3", 0.70, 0.10, [("Laptop_01(Clone)", 1.1)]),   # 목표 구역 안
        region("Table_01.R4", 0.90, -0.40, [("Laptop_01(Clone)", 1.3)]),
    ]
    return payload


def test_scene_view_has_server_computed_zone_values(payload):
    scene = ScenePayload.model_validate(grid_payload(payload))
    view = evaluator.build_scene_view(scene)
    by_id = {r["regionId"]: r for r in view["regions"]}
    assert by_id["Table_01.R2"]["insideTargetZone"] is True
    assert by_id["Table_01.R0"]["insideTargetZone"] is False
    assert "regionIdsInsideTargetZone" not in view                          # 정답처럼 보이는 구역 안 ID 목록은 넣지 않는다
    # distanceToTargetCenter = 대표점 ~ 목표 구역 중심(0.62, 0.03) 거리
    assert by_id["Table_01.R2"]["distanceToTargetCenter"] == pytest.approx(((0.55 - 0.62) ** 2 + (0.0 - 0.03) ** 2) ** 0.5, abs=1e-3)
    # 좌표 자체는 그대로 (서버가 수정하지 않는다)
    assert by_id["Table_01.R2"]["centroid"] == {"x": 0.55, "y": 0.05, "z": 0.0}


def test_prompt_is_qualitative_without_numeric_formula(payload):
    scene = ScenePayload.model_validate(grid_payload(payload))
    system_prompt = evaluator.build_system_prompt(0.62, 0.03, 0.4, 0.4, scene)
    head = system_prompt.split("[목표 구역")[0]
    guideline = system_prompt.split("[평가 지침]")[1].split("[reasoning")[0]

    # 거리를 점수로 환산하는 고정 공식/척도는 프롬프트에 없다 (LLM을 계산기로 만들지 않는다)
    for banned in ("obstacleSafetyScore = min(100", "centerProximityScore = max(0", "÷", "0.5m", "50점", "× 150"):
        assert banned not in system_prompt
    assert "고정 기준은 없" in guideline
    # 특정 속성 조합(시나리오)에 대한 정답 예시를 주지 않는다 (컨텍스트 사용 여부 측정이 오염되지 않도록)
    for leak in ("엎질", "쏟", "화상"):
        assert leak not in system_prompt

    # affordance/context 기반 판단 지침, 서버 값은 사실값일 뿐 선택을 강제하지 않는다
    assert "맞닿았을 때 생길 수 있는 위험" in guideline and "공간 맥락에서의 적절성" in guideline
    assert "insideTargetZone" in guideline and "distanceToTargetCenter" in guideline
    # 기본(후보 채점): 구역 도달 여부는 선정 기준이 아니며, 구역 사실값은 근접도 점수와 도달 판정에만 쓴다
    assert "proximityScore: 서버가 distanceToTargetCenter로 계산한 근접도 점수" in guideline and "선정 이유로 삼지 않습니다" in guideline
    llm_prox = evaluator.build_system_prompt(0.62, 0.03, 0.4, 0.4, scene, variant=frozenset({"llm-proximity"}))
    assert "근접도 점수를 매기는 데에만" in llm_prox and "proximityScore" not in llm_prox
    assert "우선적으로" not in guideline and "반드시" not in guideline
    assert "선정 기준이 아닙니다" in head and "목표 구역 밖이면 목표 구역 도달에 실패" not in head
    # 이전 선정 방식(no-candidate-scoring)은 이전 문구 그대로
    prev = evaluator.build_system_prompt(0.62, 0.03, 0.4, 0.4, scene, variant=frozenset({"no-candidate-scoring"}))
    assert "선택을 강제하지 않으며" in prev and "목표 구역 밖이면 목표 구역 도달에 실패" in prev and "candidateEvaluations" not in prev
    assert "목표 구역(TargetZone) 내 안전한 지지면에 배치해야 합니다" not in head

    # targetZone이 없는 payload: 구역 사실값/안내를 넣지 않는다
    no_zone = copy.deepcopy(payload); del no_zone["targetZone"]
    scene2 = ScenePayload.model_validate(no_zone)
    assert "insideTargetZone" not in evaluator.build_system_prompt(0.0, 0.0, 0.4, 0.4, scene2)
    assert "insideTargetZone" not in json.dumps(evaluator.build_scene_view(scene2))


def test_prompt_score_constants_match_fallback_formula():
    # 진단 로그의 baseline 상수(evaluator)가 main.py 폴백 평가식과 같은 결과를 내는지 확인한다. (프롬프트에는 쓰지 않는다)
    d_center, d_obj = 0.1, 0.25
    payload = {
        "targetZone": {"centerX": 0.62, "centerZ": 0.03, "sizeX": 0.4, "sizeZ": 0.4},
        "regions": [region("Table_01.R0", 0.62, 0.03 + d_center, [("Phone_01(Clone)", d_obj)])],
    }
    metrics = main.evaluate_puzzle_stage(payload)["metrics"]
    zone = ScenePayload.model_validate(payload).targetZone
    assert metrics["centerProximityScore"] == pytest.approx(
        evaluator.proximity_score(ScenePayload.model_validate(payload).regions[0].centroid, zone), abs=0.1)
    assert metrics["obstacleSafetyScore"] == pytest.approx(min(100.0, d_obj / evaluator.SAFETY_FULL_DISTANCE_M * 100), abs=0.1)


@pytest.mark.parametrize("chosen", ["Table_01.R0", "Table_01.R2", "Table_01.R3", "Table_01.R4"])
def test_injected_position_equals_selected_representative_point(payload, monkeypatch, chosen):
    payload = grid_payload(payload)
    expected = next(r["centroid"] for r in payload["regions"] if r["regionId"] == chosen)

    async def fake_llm(system_prompt, user_prompt):
        return LLMEval(selectedRegionId=chosen, isTargetReached=True, centerProximityScore=90.0,
                                      obstacleSafetyScore=80.0, totalScore=84.0, stars=2, reasoning="mock")

    monkeypatch.setattr(evaluator, "request_llm_evaluation", fake_llm)
    with TestClient(main.app).websocket_connect("/ws/placement") as ws:
        ws.send_text(json.dumps(payload))
        result = ws.receive_json()

    assert result["selectedRegionId"] == chosen
    assert result["targetPlacementPos"] == expected                        # Coordinate Injection: Unity가 보낸 대표점 그대로
    inside = chosen in ("Table_01.R2", "Table_01.R3")
    assert result["isTargetReached"] is inside                              # 서버 경계 재검증은 기존 그대로
    assert (result["stars"] > 0) is inside


# ---------------- 진단 로그 (참고 지표, 출력 전용) ----------------
import asyncio
import re


def diag_payload(payload):
    """R0: 구역 안(대표점 0.12m), 가장 가까운 객체 0.29m / R1: 구역 밖, 객체와 멀다."""
    payload = copy.deepcopy(payload)
    payload["regions"] = [
        region("Table_01.R0", 0.74, 0.01, [("Phone_01(Clone)", 0.29), ("Plant_01(Clone)", 0.41)]),
        region("Table_01.R1", -0.80, 0.50, [("Phone_01(Clone)", 1.4), ("Plant_01(Clone)", 1.3)]),
    ]
    return payload


def llm_result(region_id, center, safety, total, stars, reasoning="mock", risk=None):
    return LLMEval(selectedRegionId=region_id, isTargetReached=True, centerProximityScore=center,
                   obstacleSafetyScore=safety, totalScore=total, stars=stars, reasoning=reasoning,
                   riskAssessment=risk or [])


def test_diagnostics_reports_baseline_comparison_as_reference_not_warning(payload):
    scene = ScenePayload.model_validate(diag_payload(payload))
    lines = evaluator.build_diagnostics(scene, llm_result("Table_01.R0", 80.0, 100.0, 92.3, 3), "Table_01.R0")
    text = "\n".join(lines)
    assert "입력 조건: semantic=on, context=on" in text
    assert "후보 2개 (구역 안 1개)" in text and "선택: Table_01.R0 (구역 안" in text
    assert "Phone_01(Clone) 0.29m" in text                                                  # 가까운 객체 표시
    assert "baseline(거리 공식, 참고) -> 근접도 95.7 / 안전 58.0 / 총점 69.3 / 별 2" in text
    assert "LLM 보고 -> 근접도 80.0 / 안전 100.0 / 총점 92.3 / 별 3" in text
    assert "baseline 대비 차이(LLM-baseline): 근접도 -15.7 / 안전 +42.0 / 총점 +23.0" in text
    # 가중치 0.3/0.7: 위험물이 0.29 m인 구역 안(69.3)보다 멀리 있는 안전한 구역 밖(70.0)이 baseline 최고점
    assert "baseline 최고점: Table_01.R1 (구역 밖) 총점 70.0 | 선택과 다름" in text
    assert "경고" not in text and "오류" not in text                                         # 차이는 오류/경고가 아니라 참고 지표


def test_diagnostics_reports_better_baseline_region_and_invalid_id(payload):
    p = diag_payload(payload)
    p["regions"][0]["distancesToObjects"] = [{"objectName": "Phone_01(Clone)", "distance": 0.05}]
    scene = ScenePayload.model_validate(p)
    text = "\n".join(evaluator.build_diagnostics(scene, llm_result("Table_01.R0", 81.7, 10.0, 38.7, 1), "Table_01.R0"))
    assert "baseline 순위 2/2" in text and "baseline 최고점: Table_01.R1 (구역 밖" in text and "선택과 다름" in text
    assert "경고" not in text
    text = "\n".join(evaluator.build_diagnostics(scene, llm_result("Nope.R9", 1, 1, 1, 0), "Table_01.R0"))
    assert "오류: LLM이 존재하지 않는 regionId('Nope.R9')" in text                            # 실제 오류만 '오류'로 표시


def test_analyze_reasoning_separates_target_attributes_from_neighbor_names():
    # 목표 물체(컵) 속성: 온도/액체는 키워드만으로, 파손/재질/무게는 목표 물체 지칭 표현과 같은 문장일 때만 인정
    r = evaluator.analyze_reasoning("뜨거운 음료가 담긴 컵이 노트북과 가까워 위험하며 식사 중이라는 점을 고려했습니다.")
    assert r["target_mentioned"] == ["온도", "액체"] and r["target_missing"] == ["파손", "재질", "무게"]
    assert r["context"] is True and r["neighbors"] == ["전자기기"] and r["ambiguous"] == []

    # 이웃 객체(노트북)의 파손 표현: 목표 물체 속성으로 세지 않고 '대상 불명'으로 분리
    r = evaluator.analyze_reasoning("주변의 노트북과의 거리가 0.368m로 안전하며, 노트북은 파손 위험이 있는 전자기기입니다.")
    assert r["target_mentioned"] == [] and r["ambiguous"] == ["파손"] and r["neighbors"] == ["전자기기"]

    # 목표 물체를 지칭하면 파손도 목표 물체 속성으로 인정
    r = evaluator.analyze_reasoning("컵은 깨지기 쉬워 노트북과 멀어야 합니다.")
    assert r["target_mentioned"] == ["파손"] and r["ambiguous"] == []

    # 실제 서버 로그의 반복 문장: 객체 이름만 언급하고 목표 물체 속성/맥락은 없다
    r = evaluator.analyze_reasoning("• 목표 위치: 목표 구역 안에 위치하여 성공적으로 도달했습니다.\n• 안전 거리: 주변의 전자기기와의 거리가 충분히 멀어 안전성이 높습니다.")
    assert r["target_mentioned"] == [] and r["target_missing"] == ["온도", "액체", "파손", "재질", "무게"]
    assert r["context"] is False and r["neighbors"] == ["전자기기"]


def test_analyze_reasoning_respects_ablation():
    text = "뜨거운 음료가 담긴 컵이 노트북과 가까워 식사 중에 위험합니다."
    r = evaluator.analyze_reasoning(text, frozenset({"semantic"}))
    assert r["target_mentioned"] == [] and r["target_missing"] == [] and r["context"] is True
    r = evaluator.analyze_reasoning(text, frozenset({"context"}))
    assert r["context"] is None and r["target_mentioned"] == ["온도", "액체"]
    r = evaluator.analyze_reasoning(text, frozenset({"semantic", "context"}))
    assert r["context"] is None and r["target_mentioned"] == [] and r["neighbors"] == ["전자기기"]    # 이름 언급은 항상 분리 표시


def test_diagnostics_shows_separated_reasoning_analysis_and_condition(payload):
    scene = ScenePayload.model_validate(diag_payload(payload))
    parsed = llm_result("Table_01.R0", 80.0, 60.0, 68.0, 2,
                        reasoning="목표 위치: 컵이 뜨겁습니다. 안전 거리: 노트북은 파손 위험이 있는 전자기기입니다.")
    text = "\n".join(evaluator.build_diagnostics(scene, parsed, "Table_01.R0"))
    assert "입력 조건: semantic=on, context=on, prompt-variant=none" in text
    assert "목표 물체 속성: 언급 [온도] / 미언급 [액체, 재질, 무게] / 대상 불명 [파손]" in text
    assert "공간 맥락 언급: 아니오 | 주변 객체 이름/유형 언급: [전자기기]" in text
    text = "\n".join(evaluator.build_diagnostics(scene, parsed, "Table_01.R0", frozenset({"semantic", "context"}),
                                                frozenset({"attribute-line"})))
    assert "입력 조건: semantic=off, context=off, prompt-variant=attribute-line" in text
    assert "목표 물체 속성: 제공 안 함" in text and "공간 맥락 언급: 제공 안 함 | 주변 객체 이름/유형 언급: [전자기기]" in text


def test_diagnostics_skipped_without_target_zone(payload):
    p = diag_payload(payload); del p["targetZone"]
    scene = ScenePayload.model_validate(p)
    lines = evaluator.build_diagnostics(scene, llm_result("Table_01.R0", 1, 1, 1, 1), "Table_01.R0")
    assert len(lines) == 2 and "입력 조건" in lines[0] and "targetZone이 없어" in lines[1]


def test_prompt_fingerprint_format_and_stability(monkeypatch):
    monkeypatch.delenv("PLACEMENT_ABLATION", raising=False)
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "per-candidate-scoring")   # 후보별 채점 방식
    fp = evaluator.prompt_fingerprint()
    assert re.fullmatch(r"[0-9a-f]{8} \(score-formula=no, in-zone-priority=no, risk-step=yes, distance-step=yes, candidate-step=yes, server-proximity=yes, candidate-judgment=yes\)", fp)
    assert fp == evaluator.prompt_fingerprint()


def test_log_diagnostics_never_breaks_evaluation(payload, capsys):
    scene = ScenePayload.model_validate(diag_payload(payload))
    evaluator.log_diagnostics(scene, llm_result("Table_01.R0", 1, 1, 1, 1), "Missing.R7")   # KeyError 유발
    assert "진단 로그 생성 실패" in capsys.readouterr().out


def test_evaluation_result_is_unaffected_by_diagnostics(payload, monkeypatch, capsys):
    p = diag_payload(payload)

    async def fake_llm(system_prompt, user_prompt):
        return llm_result("Table_01.R0", 80.0, 100.0, 92.3, 3)

    monkeypatch.setattr(evaluator, "request_llm_evaluation", fake_llm)
    on = asyncio.run(evaluator.evaluate_puzzle_stage_with_llm(p))
    out = capsys.readouterr().out
    assert "[Diag]" in out and "안전 +42.0" in out

    monkeypatch.setattr(evaluator, "DIAGNOSTICS_ENABLED", False)
    off = asyncio.run(evaluator.evaluate_puzzle_stage_with_llm(p))
    assert "[Diag]" not in capsys.readouterr().out
    assert on == off                                                  # 결과 dict 동일 (좌표/점수/별/설명)
    assert on["targetPlacementPos"] == {"x": 0.74, "y": 0.05, "z": 0.01} and on["stars"] == 3


# ---------------- ablation (연구용 입력 조건 비교) ----------------
def test_ablation_env_parsing(monkeypatch):
    monkeypatch.delenv("PLACEMENT_ABLATION", raising=False)
    assert evaluator.active_ablations() == frozenset() and evaluator.describe_ablation() == "semantic=on, context=on"
    monkeypatch.setenv("PLACEMENT_ABLATION", "Semantic, context")
    assert evaluator.active_ablations() == {"semantic", "context"}
    monkeypatch.setenv("PLACEMENT_ABLATION", "semantic,foo")
    assert evaluator.active_ablations() == {"semantic"}
    assert "semantic=off, context=on" in evaluator.describe_ablation() and "알 수 없는 값 무시: foo" in evaluator.describe_ablation()


def test_semantic_ablation_removes_object_semantics_but_keeps_geometry(payload):
    scene = ScenePayload.model_validate(grid_payload(payload))
    abl = frozenset({"semantic"})
    sp = evaluator.build_system_prompt(0.62, 0.03, 0.4, 0.4, scene, abl)
    up = evaluator.build_user_prompt(scene, abl)
    for leak in ("[목표 물체 속성", "objectType", "Ceramic", "Hot", "containsLiquid", "isFragile", "weightKg", "뜨거운 음료", "전자기기"):
        assert leak not in sp and leak not in up
    # 기하/위치/거리 정보, 서버 사실값, SpatialContext는 유지
    assert "Laptop_01(Clone)" in up and '"distance"' in up and "insideTargetZone" in up and "Dining" in up
    assert "CoffeeCup_01" in up and '"position"' in up
    view = evaluator.build_scene_view(scene, abl)
    assert "semantic" not in view["targetObject"] and all("semantic" not in o for o in view["objects"])
    assert all("objectType" not in d for r in view["regions"] for d in r["distancesToObjects"])


def test_context_ablation_removes_spatial_context_but_keeps_semantics(payload):
    scene = ScenePayload.model_validate(grid_payload(payload))
    abl = frozenset({"context"})
    sp = evaluator.build_system_prompt(0.62, 0.03, 0.4, 0.4, scene, abl)
    up = evaluator.build_user_prompt(scene, abl)
    for leak in ("공간 맥락 (SpatialContext)", "Dining", "Eating Meal", "spatialContext", "LLMDemo_Final"):
        assert leak not in sp and leak not in up
    assert "Ceramic" in sp and '"objectType": "Laptop"' in up


def test_both_ablations_leave_only_geometry(payload):
    scene = ScenePayload.model_validate(grid_payload(payload))
    abl = frozenset({"semantic", "context"})
    view = evaluator.build_scene_view(scene, abl)
    assert list(view) == ["stageId", "targetZone", "objects", "regions", "targetObject"]
    sp = evaluator.build_system_prompt(0.62, 0.03, 0.4, 0.4, scene, abl)
    assert "제공된 거리와 위치 정보에 따른 위험과 적절성을 지지면마다 비교" in sp
    assert "목표 물체를 후보 지지면" in sp and "뜨거운 음료" not in sp                       # 일반 표현만 사용


def test_ablation_env_applies_to_llm_request_without_changing_result_shape(payload, monkeypatch, capsys):
    captured = []

    async def fake_llm(system_prompt, user_prompt):
        captured.append((system_prompt, user_prompt))
        return llm_result("Table_01.R0", 80.0, 60.0, 68.0, 2)

    monkeypatch.setattr(evaluator, "request_llm_evaluation", fake_llm)
    p = diag_payload(payload)

    monkeypatch.delenv("PLACEMENT_ABLATION", raising=False)
    full = asyncio.run(evaluator.evaluate_puzzle_stage_with_llm(p))
    monkeypatch.setenv("PLACEMENT_ABLATION", "semantic,context")
    ablated = asyncio.run(evaluator.evaluate_puzzle_stage_with_llm(p))

    (full_sp, full_up), (abl_sp, abl_up) = captured
    assert "Ceramic" in full_sp and "Dining" in full_up
    assert "Ceramic" not in abl_sp and "Dining" not in abl_sp and "Dining" not in abl_up and "objectType" not in abl_up
    assert full == ablated                                            # LLM 응답이 같으면 좌표 주입/응답은 동일
    assert "입력 조건: semantic=off, context=off" in capsys.readouterr().out


# ---------------- 프롬프트 변형 스위치 (연구용 실험) ----------------
def full_prompt(payload, ablation=frozenset(), variant=frozenset()):
    scene = ScenePayload.model_validate(grid_payload(payload))
    return evaluator.build_system_prompt(0.62, 0.03, 0.4, 0.4, scene, ablation, variant)


def test_prompt_variant_env_parsing(monkeypatch):
    monkeypatch.delenv("PLACEMENT_PROMPT_VARIANT", raising=False)
    assert evaluator.active_prompt_variants() == frozenset() and evaluator.describe_prompt_variant() == "none"
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "No-Electronic-Rule, attribute-line")
    assert evaluator.active_prompt_variants() == {"no-electronic-rule", "attribute-line"}
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "attribute-line,foo")
    assert evaluator.active_prompt_variants() == {"attribute-line"}
    assert evaluator.describe_prompt_variant() == "attribute-line (알 수 없는 값 무시: foo)"


def test_default_prompt_keeps_electronic_rule_and_three_reasoning_rows(payload):
    prompt = full_prompt(payload)                       # 변형 없음 = 기존 프롬프트
    assert "노트북(laptop), 스마트폰(phone) 등 전자기기와 거리가 멀수록" in prompt
    assert "전자기기 여부는 객체의 objectType" in prompt
    assert "3개의 행으로 나누어" in prompt and "속성·맥락 근거" not in prompt
    assert prompt == full_prompt(payload, frozenset(), frozenset())


def test_no_electronic_rule_variant_removes_only_the_rule_sentences(payload):
    base = full_prompt(payload)
    prompt = full_prompt(payload, variant=frozenset({"no-electronic-rule"}))
    assert "전자기기" not in prompt and "objectType(Laptop" not in prompt
    # 그 두 문장만 사라지고 나머지(속성 참고 지침, 판단 지침, 이유 형식)는 그대로다
    removed = [l for l in base.split("\n") if l not in prompt.split("\n")]
    assert len(removed) == 2 and all("전자기기" in l for l in removed)
    assert "제공되지 않은 속성은 추측하지 마십시오" in prompt and "3개의 행으로 나누어" in prompt


def test_attribute_line_variant_adds_one_reasoning_row(payload):
    base = full_prompt(payload)
    prompt = full_prompt(payload, variant=frozenset({"attribute-line"}))
    assert "4개의 행으로 나누어" in prompt
    assert "• 속성·맥락 근거: (목표 물체와 주변 객체의 속성, 공간 맥락에 근거한 위험 판단 설명)" in prompt
    rows = [l.strip() for l in prompt.split("[reasoning")[1].split("\n") if l.strip().startswith("•")]
    assert [r.split(":")[0] for r in rows] == ["• 목표 위치", "• 안전 거리", "• 속성·맥락 근거", "• 종합 판정"]
    added = [l for l in prompt.split("\n") if l not in base.split("\n")]
    assert len(added) == 2                                   # 행 개수 문구 + 새 행만 달라진다
    assert "전자기기" in prompt                               # 전자기기 규칙은 건드리지 않는다


def test_attribute_line_variant_follows_ablation(payload):
    only_context = full_prompt(payload, frozenset({"semantic"}), frozenset({"attribute-line"}))
    assert "• 속성·맥락 근거: (공간 맥락에 근거한 위험 판단 설명)" in only_context
    only_semantic = full_prompt(payload, frozenset({"context"}), frozenset({"attribute-line"}))
    assert "• 속성·맥락 근거: (목표 물체와 주변 객체의 속성에 근거한 위험 판단 설명)" in only_semantic
    neither = full_prompt(payload, frozenset({"semantic", "context"}), frozenset({"attribute-line"}))
    assert "속성·맥락 근거" not in neither and "3개의 행으로 나누어" in neither      # 제공된 정보가 없으면 행을 추가하지 않는다


def test_variants_combine_and_change_fingerprint(payload, monkeypatch):
    both = full_prompt(payload, variant=frozenset({"no-electronic-rule", "attribute-line"}))
    assert "전자기기" not in both and "4개의 행으로 나누어" in both
    monkeypatch.delenv("PLACEMENT_ABLATION", raising=False)
    fps = set()
    for v in ("", "no-electronic-rule", "attribute-line", "no-electronic-rule,attribute-line"):
        monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", v + ",per-candidate-scoring")
        fps.add(evaluator.prompt_fingerprint().split()[0])
    assert len(fps) == 4                                                # 조건마다 지문이 다르다


def test_variant_env_applies_to_llm_request_and_logs(payload, monkeypatch, capsys):
    captured = []

    async def fake_llm(system_prompt, user_prompt):
        captured.append(system_prompt)
        return llm_result("Table_01.R0", 80.0, 60.0, 68.0, 2, reasoning="목표 위치: 구역 안.")

    monkeypatch.setattr(evaluator, "request_llm_evaluation", fake_llm)
    monkeypatch.delenv("PLACEMENT_ABLATION", raising=False)
    p = diag_payload(payload)

    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "per-candidate-scoring")   # 후보별 채점 방식
    default = asyncio.run(evaluator.evaluate_puzzle_stage_with_llm(p))
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "no-electronic-rule,attribute-line,per-candidate-scoring")
    variant = asyncio.run(evaluator.evaluate_puzzle_stage_with_llm(p))

    assert "전자기기와 거리가 멀수록" in captured[0] and "전자기기" not in captured[1]
    assert "4개의 행" in captured[1] and "3개의 행" in captured[0]
    assert default == variant                                          # LLM 응답이 같으면 좌표 주입/응답은 동일
    out = capsys.readouterr().out
    assert "prompt-variant=per-candidate-scoring" in out
    assert "prompt-variant=attribute-line, no-electronic-rule, per-candidate-scoring" in out


# ---------------- riskAssessment: 선택 전 객체별 위험 평가 (Q안) ----------------
import types


def risk(name, level, basis="근거"):
    return ObjectRiskAssessment(objectName=name, risk=level, basis=basis)


def test_response_schema_puts_risk_assessment_first_and_keeps_legacy_order():
    new_order = list(LLMPlacementEvaluation.model_json_schema()["properties"])
    assert new_order == ["riskAssessment", "candidateEvaluations", "selectedRegionId", "distanceAssessment", "isTargetReached",
                         "centerProximityScore", "obstacleSafetyScore", "totalScore", "stars", "reasoning"]   # 필드 순서 = 생성 순서
    assert list(LLMPlacementEvaluationNoCandidate.model_json_schema()["properties"]) == [
        n for n in new_order if n != "candidateEvaluations"]
    assert list(LLMPlacementEvaluationNoDistance.model_json_schema()["properties"]) == [
        n for n in new_order if n not in ("candidateEvaluations", "distanceAssessment")]
    assert list(LLMPlacementEvaluationLegacy.model_json_schema()["properties"]) == [
        n for n in new_order if n not in ("riskAssessment", "candidateEvaluations", "distanceAssessment")]
    assert "riskAssessment" in LLMPlacementEvaluation.model_json_schema()["required"]
    # 좌표 필드는 여전히 없다 (Coordinate Injection 원칙)
    assert {"x", "y", "z", "centroid", "position"}.isdisjoint(LLMPlacementEvaluation.model_fields)
    with pytest.raises(ValidationError):                                                  # 잘못된 위험 단계는 거부
        ObjectRiskAssessment(objectName="x", risk="extreme", basis="x")


def test_prompt_has_risk_step_by_default_and_not_with_no_risk_step(payload):
    # 위험 평가 단계만의 차이를 본다 (후보 채점 단계는 따로 검증)
    default = full_prompt(payload, variant=frozenset({"no-candidate-scoring"}))
    legacy = full_prompt(payload, variant=frozenset({"no-risk-step"}))
    assert "[응답 작성 순서]" in default and "riskAssessment" in default
    assert "거리와 무관하게 객체 자체가 줄 수 있는 위험" in default                       # 객체 위험과 거리를 분리
    assert all(leak not in default for leak in ("엎질", "쏟", "화상"))                       # 정답 예시 없음
    assert "[응답 작성 순서]" not in legacy and "riskAssessment" not in legacy
    # 위험 평가 단계가 켜졌을 때만 달라지는 줄: [응답 작성 순서] 섹션 전체 + 이유 형식의 한국어 지칭 규칙 한 줄
    section = default.split("[평가 지침]")[0].split("[응답 작성 순서]")[1].split("\n")
    allowed = set(section) | {"- 목표 물체와 주변 객체는 영문 이름이 아니라 한국어 일반 명칭으로 지칭하십시오."}
    removed = [l for l in default.split("\n") if l not in legacy.split("\n")]
    assert removed and all(l in allowed or l.strip() == "" or l.startswith("[응답") for l in removed)
    assert "한국어 일반 명칭으로 지칭" not in legacy                                      # 이전 조건의 프롬프트는 그대로


def test_risk_step_basis_follows_ablation(payload):
    full = full_prompt(payload)
    assert "근거에는 제공된 데이터(목표 물체의 속성, 객체의 종류·속성, 공간 맥락)만 사용" in full
    assert "(목표 물체의 속성, 객체의 종류·속성)만" in full_prompt(payload, frozenset({"context"}))
    only_ctx = full_prompt(payload, frozenset({"semantic"}))
    assert "(공간 맥락)만" in only_ctx and "객체의 종류" not in only_ctx.split("[평가 지침]")[0].split("[응답 작성 순서]")[1]
    assert "(객체 이름과 위치)만" in full_prompt(payload, frozenset({"semantic", "context"}))


def test_distance_clarification_is_in_both_modes(payload):
    for variant in (frozenset(), frozenset({"no-risk-step"})):
        prompt = full_prompt(payload, variant=variant)
        assert "distanceToTargetCenter는 목표 구역 중심까지의 거리일 뿐 주변 객체와의 안전 거리와 무관합니다" in prompt
        assert "안전 거리는 각 지지면의 distancesToObjects" in prompt and "목록이 비어 있으면" in prompt
    no_zone = copy.deepcopy(payload); del no_zone["targetZone"]
    prompt = evaluator.build_system_prompt(0.0, 0.0, 0.4, 0.4, ScenePayload.model_validate(no_zone))
    assert "distanceToTargetCenter는" not in prompt and "안전 거리는 각 지지면의 distancesToObjects" in prompt


def test_request_uses_matching_response_schema(monkeypatch):
    captured = {}

    async def fake_parse(**kwargs):
        captured["format"] = kwargs["response_format"]
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=types.SimpleNamespace(parsed="parsed"))])

    fake_client = types.SimpleNamespace(beta=types.SimpleNamespace(chat=types.SimpleNamespace(
        completions=types.SimpleNamespace(parse=fake_parse))))
    monkeypatch.setattr(evaluator, "client", fake_client)

    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "per-candidate-scoring")   # 후보별 채점 방식
    assert asyncio.run(evaluator.request_llm_evaluation("s", "u")) == "parsed"
    assert captured["format"] is LLMPlacementEvaluation and "candidateEvaluations" in evaluator.describe_response_schema()
    for value, model in (("no-distance-step", LLMPlacementEvaluationCandidateNoDistance),
                         ("no-candidate-scoring", LLMPlacementEvaluationNoCandidate),
                         ("no-candidate-scoring,no-distance-step", LLMPlacementEvaluationNoDistance)):
        monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", value)
        asyncio.run(evaluator.request_llm_evaluation("s", "u"))
        assert captured["format"] is model
    assert evaluator.describe_response_schema() == "riskAssessment 우선"
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "no-risk-step")
    asyncio.run(evaluator.request_llm_evaluation("s", "u"))
    assert captured["format"] is LLMPlacementEvaluationLegacy and "legacy" in evaluator.describe_response_schema()


def test_risk_assessment_diagnostics(payload):
    scene = ScenePayload.model_validate(diag_payload(payload))
    long_basis = "가" * 120
    parsed = llm_result("Table_01.R0", 80.0, 85.0, 83.0, 2, risk=[
        risk("Phone_01(Clone)", "high", "전자기기이며 컵이 뜨거운 액체를 담고 있음"),
        risk("Plant_01(Clone)", "low", long_basis),
        risk("Ghost_01", "medium"),
    ])
    text = "\n".join(evaluator.build_diagnostics(scene, parsed, "Table_01.R0"))
    assert "LLM 위험 평가(선택 전 작성): Phone_01(Clone)=높음, Plant_01(Clone)=낮음, Ghost_01=중간" in text
    assert "Phone_01(Clone)[높음]: 전자기기이며 컵이 뜨거운 액체를 담고 있음" in text
    assert "가" * 70 + "…" in text and "가" * 71 not in text                              # 근거는 70자로 줄여 표시
    assert "선택 지지면의 가까운 객체별 LLM 위험도: Phone_01(Clone) 0.29m(높음), Plant_01(Clone) 0.41m(낮음) | LLM 안전 점수 85.0" in text
    assert "씬에 없는 이름의 위험 평가: Ghost_01" in text and "위험 평가 누락" not in text

    parsed = llm_result("Table_01.R0", 80.0, 85.0, 83.0, 2, risk=[risk("Phone_01(Clone)", "high")])
    text = "\n".join(evaluator.build_diagnostics(scene, parsed, "Table_01.R0"))
    assert "위험 평가 누락 객체: Plant_01(Clone)" in text and "Plant_01(Clone) 0.41m(평가 없음)" in text


def test_risk_assessment_diagnostics_empty_and_legacy(payload):
    p = diag_payload(payload)
    for r in p["regions"]:
        r["distancesToObjects"] = []                                                      # L0: 장애물 없음
    scene = ScenePayload.model_validate(p)
    text = "\n".join(evaluator.build_diagnostics(scene, llm_result("Table_01.R0", 90.0, 100.0, 96.0, 3), "Table_01.R0"))
    assert "LLM 위험 평가(선택 전 작성): (평가 항목 없음)" in text and "누락" not in text
    legacy = LLMPlacementEvaluationLegacy(selectedRegionId="Table_01.R0", isTargetReached=True, centerProximityScore=90.0,
                                          obstacleSafetyScore=100.0, totalScore=96.0, stars=3, reasoning="mock")
    assert "위험 평가" not in "\n".join(evaluator.build_diagnostics(scene, legacy, "Table_01.R0"))   # no-risk-step 응답


def test_risk_assessment_is_not_forwarded_to_unity_and_does_not_change_result(payload, monkeypatch, capsys):
    p = diag_payload(payload)
    items = [risk("Phone_01(Clone)", "high", "근거"), risk("Plant_01(Clone)", "low", "근거")]

    async def fake_llm(system_prompt, user_prompt):
        return llm_result("Table_01.R0", 80.0, 60.0, 68.0, 2, risk=items)

    monkeypatch.setattr(evaluator, "request_llm_evaluation", fake_llm)
    with TestClient(main.app).websocket_connect("/ws/placement") as ws:
        ws.send_text(json.dumps(p))
        with_risk = ws.receive_json()

    async def fake_llm_no_risk(system_prompt, user_prompt):
        return llm_result("Table_01.R0", 80.0, 60.0, 68.0, 2)

    monkeypatch.setattr(evaluator, "request_llm_evaluation", fake_llm_no_risk)
    with TestClient(main.app).websocket_connect("/ws/placement") as ws:
        ws.send_text(json.dumps(p))
        without_risk = ws.receive_json()

    with_risk.pop("timing"), without_risk.pop("timing")                                    # 처리 시간은 매번 다르다
    assert "riskAssessment" not in with_risk                                              # Unity 응답 구조 불변
    assert set(with_risk) == {"status", "selectedRegionId", "targetPlacementPos", "isTargetReached",
                              "metrics", "totalScore", "stars", "reasoning", "aiJudgments", "edgeSensitivity"}
    assert with_risk == without_risk                                                      # 좌표/점수/별은 위험 평가와 무관하게 동일
    assert "LLM 위험 평가(선택 전 작성): Phone_01(Clone)=높음, Plant_01(Clone)=낮음" in capsys.readouterr().out


def test_no_risk_step_variant_is_recognized_and_changes_fingerprint(monkeypatch):
    monkeypatch.delenv("PLACEMENT_ABLATION", raising=False)
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "no-risk-step")
    assert evaluator.active_prompt_variants() == {"no-risk-step"}
    legacy_fp = evaluator.prompt_fingerprint()
    assert "risk-step=no" in legacy_fp
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "per-candidate-scoring")   # 후보별 채점 방식
    assert "risk-step=yes" in evaluator.prompt_fingerprint() and evaluator.prompt_fingerprint() != legacy_fp


# ---------------- A안: 한국어 지침 / 평가 대상 한정 / 영문 노출 지표 ----------------
def test_risk_step_scope_and_language_instructions_only_when_risk_step_is_on(payload):
    default = full_prompt(payload)
    legacy = full_prompt(payload, variant=frozenset({"no-risk-step"}))
    assert "평가 대상은 거리 목록에 나온 객체뿐입니다" in default
    assert "거리 목록에 없는 객체(목표 물체 자신, 지지면 등)는 평가하지 않으며" in default
    assert "근거는 한국어로 작성하고" in default
    assert "- 목표 물체와 주변 객체는 영문 이름이 아니라 한국어 일반 명칭으로 지칭하십시오." in default.split("[reasoning")[1]
    for text in ("평가 대상은 거리 목록에", "근거는 한국어로", "한국어 일반 명칭"):
        assert text not in legacy                                                          # 이전 조건 프롬프트는 그대로


def test_neighbor_keywords_include_english_names_and_english_words_are_listed():
    r = evaluator.analyze_reasoning("안전 거리: Phone은 0.224m, Plant는 0.293m로 가깝습니다. 컵(CoffeeCup)이 뜨겁습니다.")
    assert r["neighbors"] == ["전자기기", "식물"]                                          # 영문 이름도 이름/유형 언급으로 집계
    assert evaluator.english_words("Phone은 0.224m, Plant는, Phone, CoffeeCup, Phone_01(Clone), Table_01, isTargetReached") == [
        "Phone", "Plant", "CoffeeCup", "Phone_01(Clone)", "Table_01", "isTargetReached"]   # 중복 제거, 등장 순서 유지
    assert evaluator.english_words("순수한 한국어 문장입니다. 0.3m, 85점") == []


def test_diagnostics_report_english_leak_and_non_korean_basis(payload):
    scene = ScenePayload.model_validate(diag_payload(payload))
    parsed = llm_result("Table_01.R0", 80.0, 70.0, 74.0, 2, reasoning="• 안전 거리: Phone은 0.22m로 위험하고 CoffeeCup이 뜨겁습니다.", risk=[
        risk("Phone_01(Clone)", "high", "The phone is made of glass and is fragile."),
        risk("Plant_01(Clone)", "low", "식물은 유기물이며 깨지지 않아 위험이 적음"),
    ])
    text = "\n".join(evaluator.build_diagnostics(scene, parsed, "Table_01.R0"))
    assert "이유 문장에 노출된 영어 단어: Phone, CoffeeCup" in text
    assert "근거가 한국어가 아닌 위험 평가: Phone_01(Clone)" in text and "Plant_01(Clone))" not in text.split("한국어가 아닌")[1]
    clean = llm_result("Table_01.R0", 80.0, 70.0, 74.0, 2, reasoning="• 안전 거리: 전화기가 가깝습니다.",
                       risk=[risk("Phone_01(Clone)", "high", "전화기는 유리 재질이라 위험함")])
    text = "\n".join(evaluator.build_diagnostics(scene, clean, "Table_01.R0"))
    assert "영어 단어" not in text and "한국어가 아닌" not in text                           # 문제가 없으면 줄을 만들지 않는다


# ---------------- distanceAssessment: 선택 후 점수 전 거리의 정성적 판단 (B안) ----------------
def test_distance_step_prompt_and_no_distance_step_is_previous_prompt(payload):
    default = full_prompt(payload)
    prev = full_prompt(payload, variant=frozenset({"no-distance-step", "no-candidate-scoring"}))
    assert "distanceAssessment" in default and "distanceAssessment" not in prev
    assert "2) 이어서 위 평가와 각 지지면의 거리 정보를 함께 고려하여 지지면을 선정하고 점수를 산출합니다." in prev   # 이전 프롬프트 그대로
    assert "충분히 멀리 있으면 안전 점수는 높아질 수 있습니다" in default
    # 수식·임계값 숫자를 프롬프트에 넣지 않는다 (서버 공식으로 대체하지 않는다는 원칙)
    step = default.split("distanceAssessment:")[1].split("[평가 지침]")[0]
    assert not re.search(r"\d+(\.\d+)?\s*m", step)
    legacy = full_prompt(payload, variant=frozenset({"no-risk-step"}))
    assert "distanceAssessment" not in legacy and "riskAssessment" not in legacy


def test_distance_level_validation_and_no_coordinates():
    with pytest.raises(ValidationError):
        NearbyDistanceAssessment(objectName="x", distanceLevel="very_far", effect="x")
    assert {"x", "y", "z", "centroid", "position"}.isdisjoint(NearbyDistanceAssessment.model_fields)


def test_distance_assessment_diagnostics(payload):
    scene = ScenePayload.model_validate(diag_payload(payload))
    parsed = llm_result("Table_01.R0", 80.0, 85.0, 83.0, 2)
    parsed.distanceAssessment = [NearbyDistanceAssessment(objectName="Phone_01(Clone)", distanceLevel="far", effect="멀어 위험 감소"),
                                 NearbyDistanceAssessment(objectName="Ghost_01", distanceLevel="close", effect="x")]
    text = "\n".join(evaluator.build_diagnostics(scene, parsed, "Table_01.R0"))
    assert "LLM 거리 판단(선택 후 작성): Phone_01(Clone)(" in text and ")=충분히 멂" in text and "Ghost_01(목록에 없음)=가까움" in text
    legacy = LLMPlacementEvaluationLegacy(selectedRegionId="Table_01.R0", isTargetReached=True, centerProximityScore=1,
                                          obstacleSafetyScore=1, totalScore=1, stars=1, reasoning="x")
    assert "거리 판단" not in "\n".join(evaluator.build_diagnostics(scene, legacy, "Table_01.R0"))


# ---------------- 공간 규모(지지면·물체 크기) 제공 (D안) ----------------
def scale_payload(payload):
    p = copy.deepcopy(payload)
    p["supports"] = [{"supportName": "Table_01", "sizeMeters": {"x": 2.0, "y": 0.1, "z": 1.2}}]
    p["targetObject"]["sizeMeters"] = {"x": 0.08, "y": 0.1, "z": 0.08}
    p["objects"][0]["sizeMeters"] = {"x": 0.08, "y": 0.015, "z": 0.16}
    p["objects"][1]["sizeMeters"] = {"x": 0, "y": 0, "z": 0}          # 측정 실패(0,0,0)는 제외
    return p


def test_scale_section_lists_measured_sizes_without_thresholds(payload):
    p = scale_payload(payload)
    prompt = full_prompt(p)
    assert "[공간 규모 (Unity가 측정한 크기)]" in prompt
    assert "지지면 'Table_01': 가로(X) 2.00m × 세로(Z) 1.20m" in prompt
    assert "목표 물체: 가로(X) 0.08m × 높이(Y) 0.10m × 세로(Z) 0.08m" in prompt
    assert "0.08m × 높이(Y) 0.01m" in prompt or "높이(Y) 0.02m" in prompt
    scale = prompt.split("[공간 규모 (Unity가 측정한 크기)]")[1].split("[목표 구역")[0]
    sizes = scale.split("- distancesToObjects")[0]
    assert "안전" not in sizes and "위험" not in sizes             # 크기는 사실값만, 판단 기준을 넣지 않는다
    assert "0.00m × 높이(Y) 0.00m" not in prompt


def test_scale_section_absent_without_size_data_keeps_previous_prompt(payload):
    assert "[공간 규모 (Unity" not in full_prompt(payload)
    p = copy.deepcopy(payload)
    p["supports"] = [{"supportName": "Table_01", "sizeMeters": {"x": 0, "y": 0, "z": 0}}]
    assert "[공간 규모 (Unity" not in full_prompt(p)                       # 0,0,0만 있으면 섹션 자체를 만들지 않는다


def test_distance_step_prompt_scope_and_scale_instruction(payload):
    default = full_prompt(payload)
    assert "거리 목록이 비어 있으면 거리 판단은 빈 목록" in default and "지지면 자체(테이블 등)는 평가 대상이 아닙니다" in default
    prev = full_prompt(payload, variant=frozenset({"no-distance-step"}))
    assert "지지면 자체" not in prev                                # 이전 조건 프롬프트는 그대로


def test_scale_fields_validate_and_old_payload_still_valid(payload):
    scene = ScenePayload.model_validate(scale_payload(payload))
    assert scene.supports[0].sizeMeters.x == 2.0 and scene.targetObject.sizeMeters.y == 0.1
    assert ScenePayload.model_validate(payload).supports == []


def test_relative_distance_is_unit_conversion_of_given_distances(payload):
    scene = ScenePayload.model_validate(scale_payload(grid_payload(payload)))
    view = evaluator.build_scene_view(scene)
    items = [d for r in view["regions"] for d in r["distancesToObjects"]]
    assert items and all("relativeDistance" in d for d in items)
    for r in scene.regions:                                              # distance / 지지면 긴 변(2.0), distance / 컵 폭(0.08)
        for src, dst in zip(r.distancesToObjects, next(v for v in view["regions"] if v["regionId"] == r.regionId)["distancesToObjects"]):
            assert dst["relativeDistance"] == {"supportLongSideRatio": round(src.distance / 2.0, 2),
                                               "targetObjectWidths": round(src.distance / 0.08, 1)}
            assert dst["distance"] == src.distance                      # 원래 거리 값은 그대로
    prompt = full_prompt(scale_payload(payload))
    assert "relativeDistance는 같은 거리를" in prompt and "위험 정도를 뜻하지 않습니다" in prompt


def test_relative_distance_absent_without_sizes_or_with_variant(payload):
    plain = evaluator.build_scene_view(ScenePayload.model_validate(grid_payload(payload)))
    assert all("relativeDistance" not in d for r in plain["regions"] for d in r["distancesToObjects"])
    scene = ScenePayload.model_validate(scale_payload(grid_payload(payload)))
    off = evaluator.build_scene_view(scene, variant=frozenset({"no-relative-distance"}))
    assert all("relativeDistance" not in d for r in off["regions"] for d in r["distancesToObjects"])
    assert "relativeDistance" not in full_prompt(scale_payload(payload), variant=frozenset({"no-relative-distance"}))
    assert "no-relative-distance" in evaluator.PROMPT_VARIANT_KEYS


def test_relative_distance_partial_sizes(payload):
    p = scale_payload(grid_payload(payload)); p["targetObject"]["sizeMeters"] = {"x": 0, "y": 0, "z": 0}
    view = evaluator.build_scene_view(ScenePayload.model_validate(p))
    rel = next(d["relativeDistance"] for r in view["regions"] for d in r["distancesToObjects"])
    assert list(rel) == ["supportLongSideRatio"]


def test_scale_note_states_support_only_placement_and_max_distance(payload):
    prompt = full_prompt(scale_payload(payload))
    assert "지지면 위에서만 배치됩니다" in prompt and "최대 약 2.33m(지지면 대각선)" in prompt     # hypot(2.0, 1.2)
    off = full_prompt(scale_payload(payload), variant=frozenset({"no-scale-note"}))
    assert "지지면 위에서만 배치" not in off and "[공간 규모 (Unity" in off
    assert "지지면 위에서만 배치" not in full_prompt(payload)                    # 크기 데이터가 없으면 문장도 없다


def test_diagnostics_report_whether_scale_data_arrived(payload):
    plain = ScenePayload.model_validate(diag_payload(payload))
    parsed = llm_result("Table_01.R0", 80.0, 85.0, 83.0, 2)
    assert "공간 규모 데이터(Unity 전송): 지지면 0개" in "\n".join(evaluator.build_diagnostics(plain, parsed, "Table_01.R0")) \
        and "섹션 생략" in "\n".join(evaluator.build_diagnostics(plain, parsed, "Table_01.R0"))
    sized = ScenePayload.model_validate(scale_payload(diag_payload(payload)))
    text = "\n".join(evaluator.build_diagnostics(sized, parsed, "Table_01.R0"))
    assert "지지면 1개" in text and "목표 물체 크기 있음" in text and "섹션 포함" in text


# ---------------- 모델/온도 스위치(F)와 실험 기록(A) ----------------
def test_model_and_temperature_env_defaults_and_overrides(monkeypatch):
    for k in ("PLACEMENT_MODEL", "PLACEMENT_TEMPERATURE"):
        monkeypatch.delenv(k, raising=False)
    assert evaluator.active_model() == "gpt-4o-mini" and evaluator.active_temperature() == 0.0
    assert evaluator.describe_llm_settings() == "model=gpt-4o-mini, temperature=0.0"
    monkeypatch.setenv("PLACEMENT_MODEL", " gpt-4.1-mini ")
    monkeypatch.setenv("PLACEMENT_TEMPERATURE", "0.2")
    assert evaluator.active_model() == "gpt-4.1-mini" and evaluator.active_temperature() == 0.2
    for bad in ("abc", "-1", "3"):                                   # 잘못된 값은 기본값, 안내 문구 포함
        monkeypatch.setenv("PLACEMENT_TEMPERATURE", bad)
        assert evaluator.active_temperature() == 0.0 and "유효하지 않아" in evaluator.describe_llm_settings()


def test_request_uses_active_model_and_temperature(monkeypatch):
    captured = {}

    async def fake_parse(**kwargs):
        captured.update(kwargs)
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=types.SimpleNamespace(parsed="parsed"))])

    monkeypatch.setattr(evaluator, "client", types.SimpleNamespace(beta=types.SimpleNamespace(chat=types.SimpleNamespace(
        completions=types.SimpleNamespace(parse=fake_parse)))))
    monkeypatch.delenv("PLACEMENT_MODEL", raising=False)
    monkeypatch.delenv("PLACEMENT_TEMPERATURE", raising=False)
    asyncio.run(evaluator.request_llm_evaluation("s", "u"))
    assert captured["model"] == "gpt-4o-mini" and captured["temperature"] == 0.0
    monkeypatch.setenv("PLACEMENT_MODEL", "gpt-4.1-mini")
    monkeypatch.setenv("PLACEMENT_TEMPERATURE", "0.2")
    asyncio.run(evaluator.request_llm_evaluation("s", "u"))
    assert captured["model"] == "gpt-4.1-mini" and captured["temperature"] == 0.2


def test_experiment_log_off_by_default_and_writes_jsonl(monkeypatch, tmp_path, payload):
    scene = ScenePayload.model_validate(scale_payload(diag_payload(payload)))
    parsed = llm_result("Table_01.R0", 80.0, 85.0, 83.0, 2, risk=[risk("Phone_01(Clone)", "high")])
    parsed.distanceAssessment = [NearbyDistanceAssessment(objectName="Phone_01(Clone)", distanceLevel="far", effect="e")]
    monkeypatch.delenv("PLACEMENT_LOG_FILE", raising=False)
    evaluator.write_experiment_record(scene, parsed, "Table_01.R0")             # 꺼짐: 아무 일도 없다
    assert list(tmp_path.iterdir()) == []
    log = tmp_path / "sub" / "run.jsonl"
    monkeypatch.setenv("PLACEMENT_LOG_FILE", str(log))
    evaluator.write_experiment_record(scene, parsed, "Table_01.R0", variant=frozenset({"attribute-line"}))
    evaluator.write_experiment_record(scene, parsed, "Table_01.R0")
    rows = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 2 and rows[0]["variant"] == ["attribute-line"] and rows[1]["variant"] == []
    r = rows[0]
    assert r["selectedRegionId"] == "Table_01.R0" and r["obstacleSafetyScore"] == 85.0 and r["stars"] == 2
    top = r["nearest"][0]
    assert top["risk"] == "high" and top["distanceLevel"] == "far" and "supportLongSideRatio" in top
    assert r["model"] == "gpt-4o-mini" and "baseline" in r and "insideTargetZone" in r


def test_experiment_log_failure_never_breaks_evaluation(monkeypatch, tmp_path, payload, capsys):
    scene = ScenePayload.model_validate(diag_payload(payload))
    parsed = llm_result("Table_01.R0", 80.0, 85.0, 83.0, 2)
    monkeypatch.setenv("PLACEMENT_LOG_FILE", str(tmp_path))                     # 디렉터리를 파일로 열려 하면 실패
    evaluator.write_experiment_record(scene, parsed, "Table_01.R0")
    assert "실험 기록 실패" in capsys.readouterr().out


def test_summarize_script_groups_by_condition_and_distance(tmp_path):
    import os, subprocess, sys
    rows = []
    for dist, safety, level in ((0.52, 40, "very_close"), (0.53, 30, "very_close"), (1.47, 80, "far")):
        rows.append({"model": "m", "temperature": 0.2, "ablation": [], "variant": [], "stars": 2 if safety < 50 else 3,
                     "obstacleSafetyScore": safety,
                     "nearest": [{"name": "Phone", "distance": dist}],
                     "distanceAssessment": [{"name": "Phone", "level": level}], "riskAssessment": [{"name": "Phone", "risk": "high"}]})
    log = tmp_path / "x.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n", encoding="utf-8")
    out = subprocess.run([sys.executable, "tools/summarize_experiments.py", str(log)], capture_output=True, text=True,
                         cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    assert out.returncode == 0
    assert "0.50" in out.stdout and "1.50" in out.stdout
    assert "very_closex2" in out.stdout and "farx1" in out.stdout and "highx2" in out.stdout
    assert "0.52~0.53" in out.stdout and "40 30" in out.stdout                    # 실제 거리 범위와 실행 순 안전 점수


# ---------------- 후보 채점 후 최고점 선정 (구역 안 편향 수정) ----------------
from schemas import CandidateEvaluation


def cand(rid, center, safety, total=None):
    return CandidateEvaluation(regionId=rid, centerProximityScore=center, obstacleSafetyScore=safety,
                               totalScore=round(center * 0.4 + safety * 0.6, 1) if total is None else total)


def test_candidate_step_prompt_removes_zone_goal_framing(payload):
    prompt = full_prompt(payload)
    head = prompt.split("[목표 구역")[0]
    order = prompt.split("[응답 작성 순서]")[1].split("[평가 지침]")[0]
    # 구역 도달을 '목표'로 제시하던 문장 대신, 같은 기준으로 채점하고 최고점을 고른다는 문장
    assert "목표 구역(TargetZone)이 목표 위치" not in head and "선정 기준이 아닙니다" in head
    assert "candidateEvaluations: 모든 후보 지지면(regions)마다 한 항목씩, 빠짐없이" in order
    assert "totalScore가 가장 높은 지지면을 선정" in order and "구역 밖 지지면을 선정합니다" in order
    assert "proximityScore(서버가 목표 구역 중심까지의 거리로 계산한 값)를 그대로 씁니다" in order
    llm_prox = full_prompt(payload, variant=frozenset({"llm-proximity"})).split("[응답 작성 순서]")[1]
    assert "목표 구역 안이라는 사실 자체로 점수를 더하지 않습니다" in llm_prox and "proximityScore" not in llm_prox
    assert order.index("1) riskAssessment") < order.index("2) candidateEvaluations") < order.index("3) selectedRegionId") \
        < order.index("4) distanceAssessment") < order.index("5) 최종 점수")
    # 거리 임계값 숫자는 주지 않는다 (가중치 0.4/0.6은 기존 총점 공식)
    assert not re.search(r"\d+(\.\d+)?\s*m\b", order)
    nodist = full_prompt(payload, variant=frozenset({"no-distance-step"}))
    assert "distanceAssessment" not in nodist and "4) 최종 점수" in nodist and "candidateEvaluations" in nodist
    assert "candidateEvaluations" not in full_prompt(payload, variant=frozenset({"no-risk-step"}))


def test_candidate_schema_has_no_coordinates_and_is_before_selection():
    order = list(LLMPlacementEvaluation.model_fields)
    assert order.index("riskAssessment") < order.index("candidateEvaluations") < order.index("selectedRegionId")
    assert {"x", "y", "z", "centroid", "position"}.isdisjoint(CandidateEvaluation.model_fields)


def test_candidate_diagnostics_consistency_and_zone_comparison(payload):
    scene = ScenePayload.model_validate(diag_payload(payload))            # R0 구역 안, R1 구역 밖
    parsed = llm_result("Table_01.R1", 20.0, 90.0, 62.0, 0)
    parsed.candidateEvaluations = [cand("Table_01.R0", 80, 40), cand("Table_01.R1", 20, 90)]
    text = "\n".join(evaluator.build_diagnostics(scene, parsed, "Table_01.R1"))
    assert "LLM 후보 채점: 2/2개 | LLM 최고점: Table_01.R1 구역 밖 총점 62.0 | 선택: Table_01.R1 구역 밖 -> 최고점과 일치" in text
    assert "구역 안 최고: Table_01.R0 근접 80/안전 40/총 56.0 || 구역 밖 최고: Table_01.R1 근접 20/안전 90/총 62.0" in text
    assert "최종 점수가 선택 후보의 채점과 다름" not in text

    # 최고점이 아닌 구역 안 후보를 고르면 불일치, 누락·산술 불일치·최종 점수 불일치도 표시
    parsed = llm_result("Table_01.R0", 80.0, 60.0, 68.0, 2)
    parsed.candidateEvaluations = [cand("Table_01.R0", 80, 40, total=70.0), cand("Table_01.R9", 1, 1)]
    text = "\n".join(evaluator.build_diagnostics(scene, parsed, "Table_01.R0"))
    assert "-> 최고점과 일치" in text                                       # 유효 후보가 R0뿐
    assert "채점 누락 후보 1개: Table_01.R1" in text and "입력에 없는 regionId 채점: Table_01.R9" in text
    assert "후보 총점 산술 불일치(±1 초과) 1/2개" in text and "최종 점수가 선택 후보의 채점과 다름" in text
    parsed.candidateEvaluations = [cand("Table_01.R0", 80, 40), cand("Table_01.R1", 20, 90)]
    assert "-> 최고점과 불일치" in "\n".join(evaluator.build_diagnostics(scene, parsed, "Table_01.R0"))


def test_candidate_selection_out_of_zone_flows_through_coordinate_injection(monkeypatch, payload, tmp_path):
    """LLM이 구역 밖 후보를 최고점으로 고르면 그 지지면 좌표가 주입되고, 도달 실패(별 0)로 처리된다."""
    data = diag_payload(payload)
    parsed = llm_result("Table_01.R1", 20.0, 90.0, 62.0, 2)
    parsed.isTargetReached = False
    parsed.candidateEvaluations = [cand("Table_01.R0", 80, 40), cand("Table_01.R1", 20, 90)]

    async def fake_request(system_prompt, user_prompt):
        assert "candidateEvaluations" in system_prompt
        return parsed
    monkeypatch.setattr(evaluator, "request_llm_evaluation", fake_request)
    log = tmp_path / "log.jsonl"
    monkeypatch.setenv("PLACEMENT_LOG_FILE", str(log))
    result = asyncio.run(evaluator.evaluate_puzzle_stage_with_llm(data))
    assert result["selectedRegionId"] == "Table_01.R1"
    assert (result["targetPlacementPos"]["x"], result["targetPlacementPos"]["z"]) == (-0.80, 0.50)   # Unity 대표점 그대로
    assert result["isTargetReached"] is False and result["stars"] == 0
    assert set(result) == {"status", "selectedRegionId", "targetPlacementPos", "isTargetReached", "metrics",
                           "totalScore", "stars", "reasoning", "aiJudgments", "edgeSensitivity"}                                     # Unity 응답 구조 불변
    rec = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
    assert rec["selectedIsLLMBest"] is True and rec["llmBestRegionId"] == "Table_01.R1" and rec["insideTargetZone"] is False
    assert [c["inside"] for c in rec["candidateEvaluations"]] == [True, False]


def test_summarize_reports_in_zone_rate_and_consistency(tmp_path):
    import os, subprocess, sys
    rows = [{"model": "m", "temperature": 0.2, "ablation": [], "variant": [], "stars": s, "obstacleSafetyScore": 40,
             "nearest": [{"name": "P", "distance": 0.5}], "insideTargetZone": inside, "selectedIsLLMBest": best}
            for s, inside, best in ((2, True, True), (0, False, True), (0, False, False))]
    rows[0]["selectionCorrected"] = True; rows[1]["selectionCorrected"] = False
    rows[0]["judgmentContradictions"] = 2; rows[1]["judgmentContradictions"] = 0
    log = tmp_path / "x.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    out = subprocess.run([sys.executable, "tools/summarize_experiments.py", str(log)], capture_output=True, text=True,
                         cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    assert "구역 안 선택 1/3" in out.stdout and "LLM 후보 채점 최고점과 선택 일치 2/3" in out.stdout
    assert "선택 보정 1/2" in out.stdout and "판단-점수 모순 있는 평가 1/2" in out.stdout


# ---------------- 근접도는 서버가 거리로 계산해 제공 (A안) ----------------
def test_scene_view_carries_server_proximity_only_in_candidate_mode(payload):
    scene = ScenePayload.model_validate(diag_payload(payload))          # R0 (0.74,0.01), R1 (-0.80,0.50); zone (0.62,0.03)
    view = evaluator.build_scene_view(scene)
    prox = {r["regionId"]: r["proximityScore"] for r in view["regions"]}
    d0 = math.hypot(0.74 - 0.62, 0.01 - 0.03)
    assert prox["Table_01.R0"] == round(100 - 10 * d0 / math.hypot(0.2, 0.2), 1) and prox["Table_01.R1"] == 0.0
    assert evaluator.proximity_score(scene.regions[0].centroid, scene.targetZone) == prox["Table_01.R0"]
    for variant in ({"llm-proximity"}, {"no-candidate-scoring"}, {"no-risk-step"}):
        v = evaluator.build_scene_view(scene, variant=frozenset(variant))
        assert all("proximityScore" not in r for r in v["regions"])
    no_zone = copy.deepcopy(diag_payload(payload)); del no_zone["targetZone"]
    assert all("proximityScore" not in r for r in evaluator.build_scene_view(ScenePayload.model_validate(no_zone))["regions"])
    # 안전 점수·위험 판단은 서버가 주지 않는다 (LLM 몫)
    assert "obstacleSafetyScore" not in json.dumps(view) and "safetyScore" not in json.dumps(view)


def test_prompt_and_user_view_without_proximity_formula(payload):
    prompt = full_prompt(payload)
    assert "150" not in prompt and "max(0" not in prompt                         # 계산식은 프롬프트에 없다 (값만 제공)
    assert "3. centerProximityScore는 선정한 지지면의 proximityScore를 그대로 씁니다." in prompt
    prev = full_prompt(payload, variant=frozenset({"no-candidate-scoring"}))
    assert "proximityScore" not in prev and "3. 목표 중심점과의 거리를 평가하여 centerProximityScore" in prev


def test_diag_flags_llm_proximity_that_differs_from_server_value(payload):
    scene = ScenePayload.model_validate(diag_payload(payload))
    expected0 = evaluator.proximity_score(scene.regions[0].centroid, scene.targetZone)
    parsed = llm_result("Table_01.R1", 0.0, 80.0, 48.0, 0)
    parsed.candidateEvaluations = [cand("Table_01.R0", 0, 60), cand("Table_01.R1", 0, 80)]   # 관찰된 오류: 구역 안 근접도 0
    text = "\n".join(evaluator.build_diagnostics(scene, parsed, "Table_01.R1"))
    assert f"근접도가 거리 계산값과 다른 후보 1/2개: Table_01.R0 0(계산 {expected0:.0f})" in text
    parsed.candidateEvaluations = [cand("Table_01.R0", expected0, 60), cand("Table_01.R1", 0, 80)]
    assert "근접도가 거리 계산값과 다른" not in "\n".join(evaluator.build_diagnostics(scene, parsed, "Table_01.R1"))


# ---------------- 구역 기준 근접도 (C안) ----------------
def test_proximity_score_zone_relative_shape():
    from schemas import TargetZoneDto, Vector3Dto
    zone = TargetZoneDto(centerX=0.6, centerZ=0.0, sizeX=0.4, sizeZ=0.4)
    p = lambda x, z: evaluator.proximity_score(Vector3Dto(x=x, z=z), zone)
    assert p(0.6, 0.0) == 100.0                                        # 구역 중심
    assert 92 <= p(0.75, 0.0) <= 95                                    # 구역 안 대표점(약 0.15 m)도 90점 이상
    assert p(0.8, 0.2) == 90.0                                         # 구역 모서리
    assert p(0.81, 0.0) == pytest.approx(30 * (1 - 0.01 / 0.5), abs=0.1)   # 경계 바로 밖 (상한 30)
    assert p(1.1, 0.0) == 12.0 and p(1.3, 0.0) == 0.0                  # 경계에서 0.3 m / 0.5 m
    wc, ws = evaluator.SCORE_WEIGHTS
    assert (wc, ws) == (0.3, 0.7)
    total = lambda prox, safety: wc * prox + ws * safety
    # 3성 도달 가능: 구역 안 대표점 + 안전 85 -> 총점 85 이상
    assert total(p(0.75, 0.0), 85) >= 85
    # 구역 안이 위험(안전 40)하면, 멀리 있는 안전한 자리(근접 0, 안전 85)가 이긴다
    assert total(0.0, 85) > total(p(0.75, 0.0), 40)
    # 구역 바로 밖이지만 위험물 근처(안전 60)인 자리는 멀리 있는 안전한 자리를 이기지 못한다 (관찰된 문제)
    assert total(0.0, 85) > total(p(0.81, 0.0), 60)
    # 구역 안 안전 60이면 구역 안이 이긴다 (2성)
    assert total(p(0.75, 0.0), 60) > total(0.0, 85)


# ---------------- LLM 채점 최고점 집행 (A안) ----------------
def test_enforce_best_candidate_uses_llm_scores_and_rule_stars(payload):
    scene = ScenePayload.model_validate(diag_payload(payload))          # R0 구역 안, R1 구역 밖
    parsed = llm_result("Table_01.R1", 0.0, 70.0, 66.1, 0, reasoning="원래 설명")
    parsed.isTargetReached = False
    parsed.candidateEvaluations = [cand("Table_01.R0", 95.7, 70, total=74.8), cand("Table_01.R1", 0, 70, total=66.1)]
    fixed = evaluator.enforce_llm_best_candidate(scene, parsed)
    assert fixed.selectedRegionId == "Table_01.R0"
    assert (fixed.centerProximityScore, fixed.obstacleSafetyScore, fixed.totalScore) == (95.7, 70, 74.8)   # LLM 채점값 그대로 (재계산 없음)
    assert fixed.isTargetReached is True and fixed.stars == 2                                            # 별 기준: 60 이상 2성
    assert fixed.reasoning.startswith(evaluator.SELECTION_CORRECTED_NOTE) and "원래 설명" not in fixed.reasoning
    assert "목표 구역 안에 배치되었습니다" in fixed.reasoning and "총점 74.8점으로 2개 별점" in fixed.reasoning
    assert parsed.selectedRegionId == "Table_01.R1"                                                     # 원본은 바뀌지 않음
    # 이미 최고점을 골랐거나 채점이 없으면 그대로
    ok = llm_result("Table_01.R0", 95.7, 70.0, 74.8, 2); ok.candidateEvaluations = parsed.candidateEvaluations
    assert evaluator.enforce_llm_best_candidate(scene, ok) is ok
    empty = llm_result("Table_01.R1", 0, 70, 66.1, 0)
    assert evaluator.enforce_llm_best_candidate(scene, empty) is empty


def test_enforcement_in_evaluation_flow_and_switch(monkeypatch, payload, tmp_path, capsys):
    data = diag_payload(payload)

    def make():
        p = llm_result("Table_01.R1", 0.0, 70.0, 66.1, 0, reasoning="원래 설명")
        p.isTargetReached = False
        p.candidateEvaluations = [cand("Table_01.R0", 95.7, 70, total=74.8), cand("Table_01.R1", 0, 70, total=66.1)]
        return p

    async def fake_request(system_prompt, user_prompt):
        return make()
    monkeypatch.setattr(evaluator, "request_llm_evaluation", fake_request)
    log = tmp_path / "log.jsonl"
    monkeypatch.setenv("PLACEMENT_LOG_FILE", str(log))
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "per-candidate-scoring")   # 후보별 채점 방식
    result = asyncio.run(evaluator.evaluate_puzzle_stage_with_llm(data))
    assert result["selectedRegionId"] == "Table_01.R0" and result["isTargetReached"] is True and result["stars"] == 2
    assert (result["targetPlacementPos"]["x"], result["targetPlacementPos"]["z"]) == (0.74, 0.01)       # Unity 대표점 주입
    # 총점은 서버가 계산: 근접도(서버 95.7) * 0.3 + 안전(LLM 70) * 0.7 = 77.7, 별은 기준표 (60 이상 2성)
    assert result["totalScore"] == 77.7 and result["metrics"]["obstacleSafetyScore"] == 70
    assert result["metrics"]["centerProximityScore"] == 95.7
    out = capsys.readouterr().out
    assert "선택 보정(서버 집행): LLM 선택 Table_01.R1 -> 서버 총점 최고 Table_01.R0" in out
    assert "서버 채점: LLM 보고 총점 66.1/별 0 -> 총점 77.7(근접 95.7 서버, 안전 70 LLM)/별 2" in out
    rec = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    assert rec["llmSelectedRegionId"] == "Table_01.R1" and rec["selectionCorrected"] is True and rec["selectedIsLLMBest"] is True
    assert rec["llmReported"] == {"center": 0.0, "safety": 70.0, "total": 66.1, "stars": 0} and rec["totalScore"] == 77.7

    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "llm-selection")                      # 이전 동작: LLM 선택 그대로
    result = asyncio.run(evaluator.evaluate_puzzle_stage_with_llm(data))
    assert result["selectedRegionId"] == "Table_01.R1" and result["stars"] == 0
    assert evaluator.describe_selection_rule(frozenset({"llm-selection"})).startswith("LLM이 고른 후보 |")
    assert evaluator.describe_selection_rule(frozenset({"per-candidate-scoring"})).startswith("총점 최고 후보 | 총점 = 근접도(서버) x 0.3 + 안전(LLM) x 0.7")
    assert "물건별" in evaluator.describe_selection_rule(frozenset())
    assert evaluator.describe_selection_rule(frozenset({"llm-proximity"})) == "LLM 채점 최고점 후보 (서버가 집행, 점수는 모두 LLM 값)"


# ---------------- 후보별 핵심 객체·거리 판단을 점수보다 먼저 (1번) + 판단-점수 모순 검사 (3번) ----------------
from schemas import JudgedCandidateEvaluation


def jcand(rid, key, level, center, safety, total=None):
    return JudgedCandidateEvaluation(regionId=rid, keyObjectName=key, keyObjectDistanceLevel=level,
                                     centerProximityScore=center, obstacleSafetyScore=safety,
                                     totalScore=round(center * 0.4 + safety * 0.6, 1) if total is None else total)


def test_judged_candidate_writes_judgment_before_scores():
    order = list(JudgedCandidateEvaluation.model_fields)
    assert order == ["regionId", "keyObjectName", "keyObjectDistanceLevel", "centerProximityScore",
                     "obstacleSafetyScore", "totalScore"]
    assert LLMPlacementEvaluation.model_fields["candidateEvaluations"].annotation.__args__[0] is JudgedCandidateEvaluation
    with pytest.raises(ValidationError):
        jcand("R", "x", "very_far", 1, 1)
    assert {"x", "y", "z", "centroid", "position"}.isdisjoint(JudgedCandidateEvaluation.model_fields)


def test_candidate_judgment_prompt_and_variant(payload):
    order = full_prompt(payload).split("[응답 작성 순서]")[1].split("[평가 지침]")[0]
    assert "keyObjectName" in order and "keyObjectDistanceLevel" in order and "판단과 다른 점수를 쓰지 마십시오" in order
    assert order.index("keyObjectDistanceLevel:") < order.index("- obstacleSafetyScore: 1)의 위험 평가")
    assert not re.search(r"\d+(\.\d+)?\s*m\b", order)                       # 거리 임계값 숫자 없음
    plain = full_prompt(payload, variant=frozenset({"no-candidate-judgment"}))
    assert "keyObjectName" not in plain and "candidateEvaluations" in plain


def test_judgment_contradiction_diagnostics(payload):
    scene = ScenePayload.model_validate(diag_payload(payload))          # R0: Phone 0.29, Plant 0.41 / R1: Phone 1.4, Plant 1.3
    parsed = llm_result("Table_01.R0", 95.7, 95.0, 93.3, 3, risk=[risk("Phone_01(Clone)", "high"), risk("Plant_01(Clone)", "low")])
    parsed.candidateEvaluations = [jcand("Table_01.R0", "Phone_01(Clone)", "very_close", 95.7, 95),     # 관찰된 모순
                                   jcand("Table_01.R1", "Ghost_01", "far", 0, 85)]
    parsed.distanceAssessment = [NearbyDistanceAssessment(objectName="Phone_01(Clone)", distanceLevel="very_close", effect="e")]
    text = "\n".join(evaluator.build_diagnostics(scene, parsed, "Table_01.R0"))
    assert "후보 판단-점수 모순 1개: Table_01.R0(Phone_01(Clone) 높음·매우 가까움 -> 안전 95)" in text
    assert "거리 목록에 없는 핵심 객체: Table_01.R1:Ghost_01" in text
    assert "선택 지지면 판단-점수 모순: Phone_01(Clone) 위험 높음·가까움인데 안전 점수 95" in text
    # 판단과 맞는 점수면 경고 없음
    parsed.candidateEvaluations = [jcand("Table_01.R0", "Phone_01(Clone)", "very_close", 95.7, 35),
                                   jcand("Table_01.R1", "Phone_01(Clone)", "far", 0, 85)]
    parsed.obstacleSafetyScore = 35.0
    text = "\n".join(evaluator.build_diagnostics(scene, parsed, "Table_01.R0"))
    assert "모순" not in text and "거리 목록에 없는 핵심 객체" not in text


def test_experiment_record_keeps_candidate_judgment(monkeypatch, tmp_path, payload):
    scene = ScenePayload.model_validate(diag_payload(payload))
    parsed = llm_result("Table_01.R0", 95.7, 95.0, 93.3, 3, risk=[risk("Phone_01(Clone)", "high")])
    parsed.candidateEvaluations = [jcand("Table_01.R0", "Phone_01(Clone)", "close", 95.7, 95)]
    log = tmp_path / "l.jsonl"
    monkeypatch.setenv("PLACEMENT_LOG_FILE", str(log))
    evaluator.write_experiment_record(scene, parsed, "Table_01.R0")
    rec = json.loads(log.read_text(encoding="utf-8"))
    assert rec["candidateEvaluations"][0]["keyObject"] == "Phone_01(Clone)" and rec["candidateEvaluations"][0]["keyLevel"] == "close"
    assert rec["judgmentContradictions"] == 1



def test_corrected_reasoning_matches_actual_result():
    out = evaluator.corrected_reasoning(jcand("R", "Phone_01(Clone)", "far", 0, 85, total=59.5), inside=False, stars=0)
    assert "목표 구역 밖에 배치되어 목표에 도달하지 못했습니다" in out and "별점을 획득하지 못했습니다" in out
    assert "안전 점수는 85점" in out and "'충분히 멂'" in out and "Phone_01" not in out          # 영문 식별자 없음
    plain = evaluator.corrected_reasoning(cand("R", 96, 80, total=84.8), inside=True, stars=2)
    assert "목표 구역 안에 배치되었습니다" in plain and "거리는" not in plain


def test_weights_follow_mode_and_prompt(payload):
    assert evaluator.score_weights(frozenset()) == (0.3, 0.7)
    for v in ({"llm-proximity"}, {"no-candidate-scoring"}, {"no-risk-step"}):
        assert evaluator.score_weights(frozenset(v)) == (0.4, 0.6)                 # 이전 방식 재현
    prompt = full_prompt(payload)
    assert "totalScore = centerProximityScore * 0.3 + obstacleSafetyScore * 0.7" in prompt
    assert "4. totalScore = (centerProximityScore * 0.3) + (obstacleSafetyScore * 0.7) 공식을 적용합니다." in prompt
    assert "0.4" not in prompt.split("[평가 지침]")[1].split("5. 별점")[0]
    prev = full_prompt(payload, variant=frozenset({"llm-proximity"}))
    assert "(centerProximityScore * 0.4) + (obstacleSafetyScore * 0.6)" in prev


def test_contradiction_threshold_catches_mid_scores(payload):
    scene = ScenePayload.model_validate(diag_payload(payload))
    parsed = llm_result("Table_01.R0", 95.7, 60.0, 70.7, 2, risk=[risk("Phone_01(Clone)", "high")])
    parsed.candidateEvaluations = [jcand("Table_01.R0", "Phone_01(Clone)", "very_close", 95.7, 60)]
    assert "후보 판단-점수 모순 1개" in "\n".join(evaluator.build_diagnostics(scene, parsed, "Table_01.R0"))



# ---------------- 서버 총점·별 (1번·2번) ----------------
def test_server_scoring_fixes_wrong_llm_stars_and_arithmetic(payload):
    """관찰된 사례: 구역 안, LLM 총점 73.6(이전 가중치로 계산)인데 별 0. 서버 총점 70.4 → 2성."""
    scene = ScenePayload.model_validate(diag_payload(payload))
    prox0 = evaluator.proximity_score(scene.regions[0].centroid, scene.targetZone)
    parsed = llm_result("Table_01.R0", prox0, 60.0, 73.6, 0,
                        reasoning="• 목표 위치: 목표 구역 안착 여부는 성공적입니다.\n• 안전 거리: 거리가 적당하여 안전성이 높습니다.\n• 종합 판정: 최종 별점 획득 실패, 총점이 85.0 미만입니다.")
    parsed.candidateEvaluations = [jcand("Table_01.R0", "Plant_01(Clone)", "moderate", prox0, 60, total=73.6),
                                   jcand("Table_01.R1", "Phone_01(Clone)", "far", 0, 60, total=64.4)]
    out = evaluator.apply_server_scoring(scene, parsed)
    assert out.selectedRegionId == "Table_01.R0"
    assert out.totalScore == round(prox0 * 0.3 + 60 * 0.7, 1) and out.stars == 2 and out.isTargetReached is True
    assert "• 안전 거리: 거리가 적당하여 안전성이 높습니다." in out.reasoning                       # LLM 판단 줄은 유지
    assert "별점 획득 실패" not in out.reasoning and f"총점 {out.totalScore:.1f}점으로 2개 별점을 획득했습니다" in out.reasoning
    assert out.reasoning.splitlines()[0] == "• 목표 위치: 목표 구역 안에 배치되었습니다."


def test_server_scoring_selects_by_server_total_and_keeps_llm_pick_when_not_enforced(payload):
    scene = ScenePayload.model_validate(diag_payload(payload))          # R0 구역 안(근접 ~96), R1 구역 밖(근접 0)
    parsed = llm_result("Table_01.R0", 96, 40, 99, 3)
    # LLM 총점은 R0가 높게 적혀 있지만(산술 오류), 서버 총점은 R0 = 96*0.3+40*0.7 ≈ 56.7, R1 = 0+85*0.7 = 59.5
    parsed.candidateEvaluations = [jcand("Table_01.R0", "Phone_01(Clone)", "very_close", 96, 40, total=99),
                                   jcand("Table_01.R1", "Phone_01(Clone)", "far", 0, 85, total=10)]
    out = evaluator.apply_server_scoring(scene, parsed)
    assert out.selectedRegionId == "Table_01.R1" and out.totalScore == 59.5 and out.stars == 0 and out.isTargetReached is False
    assert out.reasoning.startswith(evaluator.SELECTION_CORRECTED_NOTE) and "목표 구역 밖에 배치" in out.reasoning
    kept = evaluator.apply_server_scoring(scene, parsed, enforce_best=False)       # llm-selection
    assert kept.selectedRegionId == "Table_01.R0" and kept.stars == 1 and kept.totalScore == round(
        evaluator.proximity_score(scene.regions[0].centroid, scene.targetZone) * 0.3 + 40 * 0.7, 1)
    unknown = llm_result("Ghost", 1, 1, 1, 1)
    assert evaluator.apply_server_scoring(scene, unknown) is unknown               # 후보 채점도 없고 ID도 없으면 그대로


def test_server_scoring_only_in_current_mode(payload):
    scene = ScenePayload.model_validate(diag_payload(payload))
    assert evaluator.server_scoring_enabled(frozenset(), scene)
    for v in ({"llm-proximity"}, {"no-candidate-scoring"}, {"no-risk-step"}):
        assert not evaluator.server_scoring_enabled(frozenset(v), scene)
    no_zone = copy.deepcopy(diag_payload(payload)); del no_zone["targetZone"]
    assert not evaluator.server_scoring_enabled(frozenset(), ScenePayload.model_validate(no_zone))


# ---------------- 물건별 판단 방식 (기본, B안) ----------------
from schemas import LLMObjectJudgment, ObjectClearanceJudgment, LLMContextJudgment, ObjectContextJudgment, TargetEdgeJudgment, SceneObjectDto


def judge(name, risk_level, clearance, display="물건", basis="근거 문장입니다."):
    return ObjectClearanceJudgment(objectName=name, displayName=display, basis=basis, risk=risk_level,
                                   requiredClearance=clearance)


def zone_payload(phone_distance_in_zone, phone_distance_far=1.5, plant=None):
    """R0: 구역 안 대표점, R1: 구역 밖 먼 자리. Phone(필요 시 Plant)까지의 거리를 지정한다."""
    def dists(phone_d, plant_d):
        d = [("Phone_01(Clone)", phone_d)]
        if plant is not None:
            d.append(("Plant_01(Clone)", plant_d))
        return d
    return {
        "stageId": 2,
        "targetZone": {"centerX": 0.62, "centerZ": 0.03, "sizeX": 0.4, "sizeZ": 0.4},
        "meta": {"sceneId": "s", "spatialContext": "Dining", "activityContext": "Drinking"},
        "targetObject": {"objectName": "CoffeeCup_01", "semantic": {"objectType": "CoffeeCup", "temperature": "Hot",
                                                                    "containsLiquid": True, "isFragile": True},
                         "sizeMeters": {"x": 0.08, "y": 0.1, "z": 0.08}},
        "objects": [{"objectName": "Phone_01(Clone)", "position": {"x": 0, "y": 0, "z": 0},
                     "semantic": {"objectType": "Phone", "material": "Glass", "isFragile": True},
                     "sizeMeters": {"x": 0.08, "y": 0.015, "z": 0.16}},
                    {"objectName": "Plant_01(Clone)", "semantic": {"objectType": "Plant"}},
                    {"objectName": "Table_01", "semantic": {"objectType": "Table"}}],
        "supports": [{"supportName": "Table_01", "sizeMeters": {"x": 2.0, "y": 0.1, "z": 1.2}}],
        "regions": [region("Table_01.R0", 0.74, 0.01, dists(phone_distance_in_zone, plant or 0)),
                    region("Table_01.R1", -0.80, 0.40, dists(phone_distance_far, 1.2))],
    }


@pytest.mark.object_mode
def test_object_mode_is_default_and_variants_restore_candidate_mode(monkeypatch):
    monkeypatch.delenv("PLACEMENT_PROMPT_VARIANT", raising=False)
    assert evaluator.object_mode_enabled(frozenset()) and evaluator.response_model() is LLMContextJudgment
    assert "factors=hazard+clearance+workArea+edge" in evaluator.prompt_fingerprint()
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "distance-only")                 # 이전 판단(거리만)
    assert evaluator.response_model() is LLMObjectJudgment and evaluator.prompt_fingerprint().startswith("a445dd4f ")
    monkeypatch.delenv("PLACEMENT_PROMPT_VARIANT", raising=False)
    assert "mode=object-judgment" in evaluator.prompt_fingerprint()
    assert "objectJudgments" in evaluator.describe_response_schema()
    for v in ("per-candidate-scoring", "no-candidate-scoring", "llm-proximity", "no-risk-step"):
        assert not evaluator.object_mode_enabled(frozenset({v}))
    for v in ("attribute-line", "no-electronic-rule", "no-scale-note", "no-relative-distance"):
        assert evaluator.object_mode_enabled(frozenset({v}))                       # 공통 변형은 물건별 방식에도 적용


@pytest.mark.object_mode
def test_object_prompt_asks_only_for_qualitative_object_judgments():
    scene = ScenePayload.model_validate(zone_payload(0.4, plant=0.2))
    prompt = evaluator.build_object_judgment_prompt(scene)
    assert "requiredClearance" in prompt and "risk" in prompt and "장면 전체 맥락" in prompt
    assert "위치·점수·좌표는 답하지 않습니다" in prompt
    for leaked in ("감점", "0.3 m", "0.6 m", "1.0 m", "CLEARANCE", "proximity", "totalScore", "regionId"):
        assert leaked not in prompt                                                 # 서버 규칙·수치는 프롬프트에 없다
    assert "[공간 규모" in prompt and "distancesToObjects" not in prompt
    user = evaluator.build_object_judgment_user_prompt(scene)
    data = json.loads(user.split("\n")[1])
    assert [o["objectName"] for o in data["judgeTargets"]] == ["Phone_01(Clone)", "Plant_01(Clone)"]   # 거리 목록에 나온 물건만
    assert "regions" not in data and "centroid" not in user and "position" not in user              # 후보·좌표는 보내지 않음
    assert data["targetObject"]["semantic"]["temperature"] == "Hot" and data["spatialContext"]["spatialContext"] == "Dining"
    assert "\n  " not in user                                                                         # 들여쓰기 없는 압축 JSON
    no_sem = json.loads(evaluator.build_object_judgment_user_prompt(scene, frozenset({"semantic"})).split("\n")[1])
    assert "semantic" not in json.dumps(no_sem)
    no_ctx = json.loads(evaluator.build_object_judgment_user_prompt(scene, frozenset({"context"})).split("\n")[1])
    assert "spatialContext" not in no_ctx
    assert "[공간 맥락" not in evaluator.build_object_judgment_prompt(scene, frozenset({"context"}))


def test_penalty_and_product_safety_match_agreed_table():
    phone = judge("P", "high", "large")
    safety = lambda d: round(100 * (1 - evaluator.object_penalty(phone, d) / 100))
    assert (safety(0.4), safety(0.6), safety(0.8), safety(1.0), safety(1.5)) == (46, 64, 82, 100, 100)
    assert evaluator.object_penalty(judge("x", "high", "none"), 0.0) == 0.0
    assert evaluator.object_penalty(judge("x", "low", "small"), 0.0) == 20.0 and evaluator.object_penalty(judge("x", "medium", "medium"), 0.3) == 25.0
    # 곱: Phone 0.6 m(감점 36) + Laptop 0.7 m(높음·많이: 27) -> 100 * 0.64 * 0.73 = 46.7
    r = ScenePayload.model_validate({"regions": [region("R", 0, 0, [("Phone", 0.6), ("Laptop", 0.7), ("Unjudged", 0.1)])]}).regions[0]
    safety_val, details = evaluator.region_safety(r, {"Phone": judge("Phone", "high", "large"), "Laptop": judge("Laptop", "high", "large")})
    assert safety_val == 46.7 and [n for n, _, _ in details] == ["Phone", "Laptop"]                     # 판단 없는 물건은 감점 없음


def _object_flow(monkeypatch, payload, judgments):
    calls = []

    async def fake_request(system_prompt, user_prompt):
        calls.append((system_prompt, user_prompt))
        return LLMObjectJudgment(objectJudgments=judgments)
    monkeypatch.setattr(evaluator, "request_llm_evaluation", fake_request)
    monkeypatch.delenv("PLACEMENT_PROMPT_VARIANT", raising=False)
    return asyncio.run(evaluator.evaluate_puzzle_stage_with_llm(payload)), calls


@pytest.mark.object_mode
@pytest.mark.parametrize("phone_d, expected_region, expected_stars", [
    (0.4, "Table_01.R1", 0),      # 구역 안 안전 46 -> 총점 61 < 멀리 있는 안전한 자리 70 -> 실패
    (0.6, "Table_01.R0", 2),      # 안전 64 -> 총점 73.6
    (0.8, "Table_01.R0", 3),      # 안전 82 -> 총점 86.2
])
def test_object_mode_flow_matches_design(monkeypatch, capsys, phone_d, expected_region, expected_stars):
    result, calls = _object_flow(monkeypatch, zone_payload(phone_d),
                                 [judge("Phone_01(Clone)", "high", "large", "스마트폰", "유리로 된 전자기기라 뜨거운 액체에 손상될 수 있습니다.")])
    assert len(calls) == evaluator.DEFAULT_JUDGMENT_VOTES                # 첫 판단은 다수결 (동시 호출)
    assert result["selectedRegionId"] == expected_region and result["stars"] == expected_stars
    pos = result["targetPlacementPos"]
    assert (pos["x"], pos["z"]) == ((0.74, 0.01) if expected_region == "Table_01.R0" else (-0.80, 0.40))   # Coordinate Injection
    assert set(result) == {"status", "selectedRegionId", "targetPlacementPos", "isTargetReached", "metrics",
                           "totalScore", "stars", "reasoning", "aiJudgments", "edgeSensitivity", "overlay"}
    # 'AI 판단 보기' 오버레이: 후보 좌표는 요청의 대표점 그대로, 선택된 후보는 하나 (좌표 환각 없음)
    payload = zone_payload(phone_d)
    sent = {r["regionId"]: (r["centroid"]["x"], r["centroid"]["z"]) for r in payload["regions"]}
    cands = result["overlay"]["candidates"]
    assert {c["regionId"]: (c["x"], c["z"]) for c in cands} == sent
    assert [c["regionId"] for c in cands if c["selected"]] == [expected_region]
    drawn = {o["objectName"]: o for o in result["overlay"]["objects"]}
    assert "Table_01" not in drawn and drawn["Phone_01(Clone)"]["clearance"] == 1.0
    reasoning = result["reasoning"]
    # 플레이어 화면: 결과와 힌트만 (거리·점수 근거·AI 판단 문장은 숨김)
    assert " m)" not in reasoning and "AI 판단" not in reasoning and "Phone_01" not in reasoning
    if expected_stars == 0:
        assert "• 힌트: AI가 목표 구역에 컵을 두기를 망설였어요." in reasoning              # 첫 실패: 막연한 힌트
    elif expected_stars < 3:
        assert reasoning.endswith(evaluator.PARTIAL_SUCCESS_HINT)
    else:
        assert "힌트" not in reasoning
    out = capsys.readouterr().out
    assert "상세 설명(비공개):" in out                                                              # 진단 로그에는 모두 남김
    assert "방식=물건별 판단" in out and "Phone_01(Clone) = 스마트폰: 위험 높음 / 필요 거리 많이(1.0 m)" in out
    assert "구역 안 최고:" in out and "선택 지지면 감점 내역:" in out


@pytest.mark.object_mode
def test_object_mode_combines_objects_and_handles_missing_or_extra_judgments(monkeypatch, capsys):
    result, _ = _object_flow(monkeypatch, zone_payload(0.9, plant=0.1),
                             [judge("Phone_01(Clone)", "high", "large", "스마트폰"), judge("Ghost", "high", "large")])
    out = capsys.readouterr().out
    assert "Plant_01(Clone): 판단 누락 (감점하지 않음)" in out and "평가 대상이 아닌 물건 판단(무시): Ghost" in out
    # Phone 0.9 m: 감점 9 -> 안전 91, Plant은 판단이 없어 감점 없음
    assert result["metrics"]["obstacleSafetyScore"] == 91.0
    evaluator.reset_hint_state()                                                   # 같은 입력이라 캐시를 비우고 다시 판단
    result2, _ = _object_flow(monkeypatch, zone_payload(0.9, plant=0.1),
                              [judge("Phone_01(Clone)", "high", "large", "스마트폰"), judge("Plant_01(Clone)", "low", "small", "화분")])
    # Plant 0.1 m (낮음·조금): 감점 13.3 -> 91 * 0.867 = 78.9 (곱으로 함께 반영)
    assert result2["metrics"]["obstacleSafetyScore"] == pytest.approx(78.9, abs=0.1)
    assert "그 밖에" not in result2["reasoning"]                                   # 화면에는 상세 근거를 보이지 않음


@pytest.mark.object_mode
def test_object_mode_skips_llm_without_objects_and_logs_record(monkeypatch, tmp_path, capsys):
    p = zone_payload(0.5)
    for r in p["regions"]:
        r["distancesToObjects"] = []
    log = tmp_path / "o.jsonl"
    monkeypatch.setenv("PLACEMENT_LOG_FILE", str(log))
    result, calls = _object_flow(monkeypatch, p, [])
    assert calls == [] and result["stars"] == 3 and result["selectedRegionId"] == "Table_01.R0"
    assert "LLM을 호출하지 않았습니다" in capsys.readouterr().out
    rec = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    assert rec["mode"] == "object-judgment" and rec["insideTargetZone"] is True and rec["stars"] == 3
    result, _ = _object_flow(monkeypatch, zone_payload(0.4), [judge("Phone_01(Clone)", "high", "large", "스마트폰")])
    rec = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    assert rec["objectJudgments"][0]["requiredClearance"] == "large"
    assert rec["selectedRegionId"] == "Table_01.R1" and rec["nearest"][0]["penalty"] == 0.0           # 먼 자리: 감점 없음
    assert next(c for c in rec["candidateEvaluations"] if c["regionId"] == "Table_01.R0")["safety"] == 46.0
    assert {c["regionId"] for c in rec["candidateEvaluations"]} == {"Table_01.R0", "Table_01.R1"}


@pytest.mark.object_mode
def test_object_mode_records_llm_timing(monkeypatch):
    async def fake_parse(**kwargs):
        assert kwargs["response_format"] is LLMContextJudgment                 # 기본: 다요인 판단
        return types.SimpleNamespace(usage=types.SimpleNamespace(prompt_tokens=900, completion_tokens=120),
                                     choices=[types.SimpleNamespace(message=types.SimpleNamespace(parsed="parsed"))])
    monkeypatch.setattr(evaluator, "client", types.SimpleNamespace(beta=types.SimpleNamespace(chat=types.SimpleNamespace(
        completions=types.SimpleNamespace(parse=fake_parse)))))
    monkeypatch.delenv("PLACEMENT_PROMPT_VARIANT", raising=False)
    assert asyncio.run(evaluator.request_llm_evaluation("s", "u")) == "parsed"
    assert evaluator.LAST_LLM_STATS["inputTokens"] == 900 and evaluator.LAST_LLM_STATS["outputTokens"] == 120
    assert evaluator.LAST_LLM_STATS["seconds"] >= 0



# ---------------- 실패 시 단계별 힌트, 성공 시 결과만 ----------------
@pytest.mark.object_mode
def test_failure_hints_escalate_and_reset_on_success(monkeypatch):
    evaluator.reset_hint_state()
    phone = [judge("Phone_01(Clone)", "high", "large", "스마트폰")]
    texts = [_object_flow(monkeypatch, zone_payload(0.3), phone)[0]["reasoning"] for _ in range(4)]
    assert "구역 근처에 뜨거운 커피와 함께 두기 꺼려지는 물건" in texts[0]
    assert "• 힌트: 전자기기가 컵과 너무 가까운 건 아닐까요?" in texts[1]
    assert "• 힌트: 스마트폰을 목표 구역에서 조금 더 멀리 옮겨 보세요." in texts[2] and texts[3] == texts[2]
    for t in texts:
        assert " m" not in t and "점" not in t.split("• 종합 판정")[0]                         # 거리·점수 없음
    ok = _object_flow(monkeypatch, zone_payload(1.2), phone)[0]
    assert ok["stars"] == 3 and evaluator.HINT_STATE["failures"] == 0                            # 성공하면 초기화
    again = _object_flow(monkeypatch, zone_payload(0.3), phone)[0]["reasoning"]
    assert "망설였어요" in again


@pytest.mark.object_mode
def test_hint_names_two_hazards_with_correct_particles(monkeypatch):
    evaluator.reset_hint_state()
    p = zone_payload(0.2, plant=0.1)
    judgments = [judge("Phone_01(Clone)", "high", "large", "스마트폰"), judge("Plant_01(Clone)", "medium", "medium", "화분")]
    for _ in range(3):
        result = _object_flow(monkeypatch, p, judgments)[0]
    assert "• 힌트: 스마트폰과 화분을 목표 구역에서 조금 더 멀리 옮겨 보세요." in result["reasoning"]
    assert evaluator.josa("책", "을", "를") == "책을" and evaluator.josa("노트북", "과", "와") == "노트북과"
    assert evaluator.josa("스마트폰", "을", "를") == "스마트폰을" and evaluator.josa("컵", "과", "와") == "컵과"
    assert evaluator.josa("화분", "을", "를") == "화분을" and evaluator.josa("노트", "을", "를") == "노트를"


def test_hint_category_and_generic_fallback(payload):
    scene = ScenePayload.model_validate(zone_payload(0.3))
    assert evaluator.hint_category("Phone_01(Clone)", scene) == "전자기기가"
    p = zone_payload(0.3)
    p["objects"].append({"objectName": "Vase_01", "semantic": {"objectType": "Unknown", "material": "Glass"}})
    p["objects"].append({"objectName": "Box_01", "semantic": {"objectType": "Unknown", "material": "Paper"}})
    scene = ScenePayload.model_validate(p)
    assert evaluator.hint_category("Vase_01", scene) == "깨지기 쉬운 물건이"
    assert evaluator.hint_category("Box_01", scene) is None
    text = evaluator.failure_hint(2, ["Box_01"], {"Box_01": judge("Box_01", "medium", "small", "상자")}, scene)
    assert "어울리지 않는 것이 있는지 살펴보세요" in text
    assert "망설였어요" in evaluator.failure_hint(3, [], {}, scene)                             # 근거 물건이 없으면 1단계 문구


def test_reset_hint_state_on_new_connection():
    evaluator.HINT_STATE.update(stageId=1, failures=5)
    evaluator.reset_hint_state()
    assert evaluator.HINT_STATE == {"stageId": None, "failures": 0, "partials": 0}
    assert evaluator.register_attempt(1, False) == 1 and evaluator.register_attempt(2, False) == 1   # 스테이지가 바뀌면 처음부터



def test_summarize_object_mode_rows(tmp_path):
    import os, subprocess, sys
    def row(dist, phone, stars, inside, seconds):
        return {"mode": "object-judgment", "model": "m", "temperature": 0.2, "ablation": [], "variant": [],
                "stars": stars, "obstacleSafetyScore": 100.0, "insideTargetZone": inside,
                "nearest": [{"name": "Phone_01(Clone)", "distance": 1.5}],
                "zoneBest": {"regionId": "R13", "safety": 100 * (1 - 0.9 * max(0, 1 - dist)) , "total": 0,
                             "objects": [{"name": "Phone_01(Clone)", "distance": dist, "penalty": 0}]},
                "objectJudgments": [{"name": "Phone_01(Clone)", "risk": phone[0], "requiredClearance": phone[1]},
                                    {"name": "Plant_01(Clone)", "risk": "low", "requiredClearance": "none"}],
                "llm": {"seconds": seconds, "outputTokens": 110}}
    rows = [row(0.41, ("high", "large"), 0, False, 2.0), row(0.42, ("medium", "medium"), 2, True, 2.4),
            row(0.88, ("high", "large"), 3, True, 2.2)]
    log = tmp_path / "o.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    out = subprocess.run([sys.executable, "tools/summarize_experiments.py", str(log)], capture_output=True, text=True,
                         cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))).stdout
    assert "mode=object-judgment" in out and "LLM 응답 평균 2.20초 (최대 2.40초, 출력 평균 110 토큰)" in out
    assert "Phone high/largex2 medium/mediumx1" in out and "Plant low/nonex3" in out
    assert "0.41~0.42" in out                                   # 구역 자리 기준 거리로 묶임 (컵이 구역 밖으로 가도)
    assert "목표 구역 자리 기준" in out and "구역 안 선택 2/3" in out


def test_summarize_splits_judgments_by_stage(tmp_path):
    import os, subprocess, sys
    def row(stage, phone):
        return {"mode": "object-judgment", "model": "m", "temperature": 0.2, "ablation": [], "variant": [],
                "stageId": stage, "stars": 2, "obstacleSafetyScore": 80.0, "insideTargetZone": True,
                "nearest": [{"name": "Phone_01(Clone)", "distance": 0.8}],
                "objectJudgments": [{"name": "Phone_01(Clone)", "risk": phone[0], "requiredClearance": phone[1]}]}
    rows = [row(1, ("medium", "medium")), row(1, ("medium", "medium")), row(3, ("high", "large"))]
    log = tmp_path / "s.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    run = lambda *extra: subprocess.run([sys.executable, "tools/summarize_experiments.py", str(log), *extra],
                                        capture_output=True, text=True, cwd=root).stdout
    out = run()
    assert "Stage 1: Phone medium/mediumx2" in out and "Stage 3: Phone high/largex1" in out
    only3 = run("--stage", "3")
    assert "Phone high/largex1" in only3 and "medium/medium" not in only3 and "Stage 3:" not in only3



def test_summarize_splits_judgments_by_context(tmp_path):
    import os, subprocess, sys
    def row(context, phone):
        r = {"mode": "object-judgment", "model": "m", "temperature": 0.0, "ablation": [], "variant": [],
             "stageId": 7, "stars": 2, "obstacleSafetyScore": 80.0, "insideTargetZone": True,
             "nearest": [{"name": "Phone_01(Clone)", "distance": 0.8}],
             "objectJudgments": [{"name": "Phone_01(Clone)", "risk": phone[0], "requiredClearance": phone[1]}]}
        if context:
            r["context"] = {"spatialContext": context[0], "activityContext": context[1]}
        return r
    rows = [row(("Dining", "Eating Meal"), ("medium", "medium")), row(("Office", "Working"), ("high", "large")),
            row(None, ("low", "small"))]
    log = tmp_path / "ctx.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = subprocess.run([sys.executable, "tools/summarize_experiments.py", str(log)], capture_output=True, text=True,
                         cwd=root).stdout
    assert "맥락 Dining/Eating Meal (n=1): Phone medium/mediumx1" in out
    assert "맥락 Office/Working (n=1): Phone high/largex1" in out and "맥락 - (n=1): Phone low/smallx1" in out

@pytest.mark.object_mode
def test_object_record_keeps_zone_situation(monkeypatch, tmp_path):
    log = tmp_path / "z.jsonl"
    monkeypatch.setenv("PLACEMENT_LOG_FILE", str(log))
    _object_flow(monkeypatch, zone_payload(0.4), [judge("Phone_01(Clone)", "high", "large", "스마트폰")])
    rec = json.loads(log.read_text(encoding="utf-8").splitlines()[-1])
    assert rec["insideTargetZone"] is False                                         # 컵은 구역 밖
    assert rec["zoneBest"]["regionId"] == "Table_01.R0" and rec["zoneBest"]["safety"] == 46.0
    assert rec["zoneBest"]["objects"] == [{"name": "Phone_01(Clone)", "distance": 0.4, "penalty": 54.0}]
    assert rec["context"] == {"spatialContext": "Dining", "activityContext": "Drinking"}             # 스테이지 맥락 기록



# ---------------- 물건별 판단 캐시 ----------------
@pytest.mark.object_mode
def test_judgment_cache_reuses_first_judgment_for_same_objects(monkeypatch, capsys, tmp_path):
    evaluator.reset_hint_state()
    monkeypatch.delenv("PLACEMENT_JUDGMENT_CACHE", raising=False)
    log = tmp_path / "c.jsonl"
    monkeypatch.setenv("PLACEMENT_LOG_FILE", str(log))
    first, calls1 = _object_flow(monkeypatch, zone_payload(0.6), [judge("Phone_01(Clone)", "high", "large", "스마트폰")])
    # 두 번째: 배치만 다름(거리 0.9) + LLM이 다른 판단을 줄 상황이어도 첫 판단을 재사용하고 LLM을 부르지 않는다
    second, calls2 = _object_flow(monkeypatch, zone_payload(0.9), [judge("Phone_01(Clone)", "low", "none", "폰")])
    assert len(calls1) == evaluator.DEFAULT_JUDGMENT_VOTES and calls2 == []
    assert first["stars"] == 2 and second["metrics"]["obstacleSafetyScore"] == 91.0                 # 높음·많이 그대로 적용
    out = capsys.readouterr().out
    assert "LLM 판단 재사용" in out
    recs = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()]
    assert recs[0]["llm"]["cached"] is False and recs[1]["llm"]["cached"] is True
    # 같은 배치를 다시 내면 결과가 같다 (공정성)
    again, calls3 = _object_flow(monkeypatch, zone_payload(0.6), [judge("Phone_01(Clone)", "low", "none")])
    assert calls3 == [] and (again["selectedRegionId"], again["totalScore"], again["stars"]) == \
        (first["selectedRegionId"], first["totalScore"], first["stars"])


@pytest.mark.object_mode
def test_judgment_cache_misses_when_input_changes_and_can_be_disabled(monkeypatch):
    evaluator.reset_hint_state()
    _, c1 = _object_flow(monkeypatch, zone_payload(0.6), [judge("Phone_01(Clone)", "high", "large")])
    _, c2 = _object_flow(monkeypatch, zone_payload(0.6, plant=0.5), [judge("Phone_01(Clone)", "high", "large")])
    assert len(c1) == len(c2) == evaluator.DEFAULT_JUDGMENT_VOTES   # 물건 구성이 바뀌면 새로 판단
    monkeypatch.setenv("PLACEMENT_TEMPERATURE", "0.2")
    _, c3 = _object_flow(monkeypatch, zone_payload(0.6), [judge("Phone_01(Clone)", "high", "large")])
    assert len(c3) == evaluator.DEFAULT_JUDGMENT_VOTES              # 모델·온도가 바뀌어도 새로 판단
    monkeypatch.delenv("PLACEMENT_TEMPERATURE")
    monkeypatch.setenv("PLACEMENT_JUDGMENT_CACHE", "0")
    _, c4 = _object_flow(monkeypatch, zone_payload(0.6), [judge("Phone_01(Clone)", "high", "large")])
    _, c5 = _object_flow(monkeypatch, zone_payload(0.6), [judge("Phone_01(Clone)", "high", "large")])
    assert len(c4) == len(c5) == evaluator.DEFAULT_JUDGMENT_VOTES   # 끄면 매번 호출
    assert "꺼짐" in evaluator.describe_judgment_cache()
    monkeypatch.delenv("PLACEMENT_JUDGMENT_CACHE")
    assert "켜짐" in evaluator.describe_judgment_cache()
    evaluator.JUDGMENT_CACHE["x"] = []
    evaluator.reset_hint_state()
    assert evaluator.JUDGMENT_CACHE == {}                                        # 새 연결(Play)마다 초기화


def test_summarize_counts_cached_judgments(tmp_path):
    import os, subprocess, sys
    rows = [{"mode": "object-judgment", "model": "m", "temperature": 0.2, "ablation": [], "variant": [], "stars": 3,
             "obstacleSafetyScore": 100, "nearest": [{"name": "P", "distance": 1.0}],
             "llm": {"seconds": sec, "outputTokens": 100, "cached": cached}} for sec, cached in ((2.0, False), (0.0, True), (0.0, True))]
    log = tmp_path / "k.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    out = subprocess.run([sys.executable, "tools/summarize_experiments.py", str(log)], capture_output=True, text=True,
                         cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))).stdout
    assert "판단 재사용(캐시) 2/3" in out and "LLM 응답 평균 2.00초" in out                       # 캐시 행은 평균에서 제외


def test_object_judgment_prompt_does_not_depend_on_placement(payload):
    """물건 위치가 바뀌어 거리 목록 순서가 달라져도 LLM 입력과 판단 캐시 키는 같아야 한다."""
    near_laptop = copy.deepcopy(payload)
    near_laptop["regions"][0]["distancesToObjects"] = [{"objectName": "Laptop_01(Clone)", "distance": 0.3},
                                                     {"objectName": "Phone_01(Clone)", "distance": 1.2}]
    near_phone = copy.deepcopy(payload)
    near_phone["regions"][0]["distancesToObjects"] = [{"objectName": "Phone_01(Clone)", "distance": 0.2},
                                                    {"objectName": "Laptop_01(Clone)", "distance": 1.4}]
    a, b = (ScenePayload.model_validate(p) for p in (near_laptop, near_phone))
    assert evaluator.judged_object_names(a) == evaluator.judged_object_names(b)
    pa, pb = (evaluator.build_object_judgment_user_prompt(s) for s in (a, b))
    assert pa == pb
    sa, sb = (evaluator.build_object_judgment_prompt(s) for s in (a, b))
    assert sa == sb
    assert evaluator.judgment_cache_key(sa, pa) == evaluator.judgment_cache_key(sb, pb)


# ---------------- 물건별 판단 다수결 ----------------
def test_aggregate_judgments_majority_and_median():
    def resp(*items):
        return LLMObjectJudgment(objectJudgments=[judge(n, r, c, n, f"{r}-{c}") for n, r, c in items])
    merged = evaluator.aggregate_judgments([
        resp(("Laptop", "high", "large"), ("Phone", "high", "large"), ("Book", "low", "none")),
        resp(("Laptop", "medium", "medium"), ("Phone", "high", "large"), ("Book", "medium", "medium")),
        resp(("Laptop", "high", "large"), ("Phone", "medium", "medium"), ("Book", "high", "large")),
    ])
    got = {j.objectName: (j.risk, j.requiredClearance, j.basis) for j in merged}
    assert got["Laptop"] == ("high", "large", "high-large")          # 2/3 다수
    assert got["Phone"] == ("high", "large", "high-large")
    assert got["Book"] == ("medium", "medium", "medium-medium")       # 모두 다르면 가운데 단계


def test_judgment_votes_env(monkeypatch):
    monkeypatch.delenv("PLACEMENT_JUDGMENT_VOTES", raising=False)
    assert evaluator.judgment_votes() == 3 and "3회 동시 호출" in evaluator.describe_judgment_votes()
    monkeypatch.setenv("PLACEMENT_JUDGMENT_VOTES", "1")
    assert evaluator.judgment_votes() == 1 and "다수결 끔" in evaluator.describe_judgment_votes()
    for bad in ("x", "0", "9"):
        monkeypatch.setenv("PLACEMENT_JUDGMENT_VOTES", bad)
        assert evaluator.judgment_votes() == 3


@pytest.mark.object_mode
def test_object_mode_uses_majority_of_parallel_calls(monkeypatch, tmp_path, capsys):
    answers = iter([("medium", "medium"), ("high", "large"), ("high", "large")])

    async def fake_request(system_prompt, user_prompt):
        risk_level, clearance = next(answers)
        evaluator.LAST_LLM_STATS.clear()
        evaluator.LAST_LLM_STATS.update(seconds=1.0, inputTokens=2000, outputTokens=100)
        return LLMObjectJudgment(objectJudgments=[judge("Phone_01(Clone)", risk_level, clearance, "스마트폰")])
    monkeypatch.setattr(evaluator, "request_llm_evaluation", fake_request)
    monkeypatch.delenv("PLACEMENT_PROMPT_VARIANT", raising=False)
    log = tmp_path / "v.jsonl"
    monkeypatch.setenv("PLACEMENT_LOG_FILE", str(log))
    result = asyncio.run(evaluator.evaluate_puzzle_stage_with_llm(zone_payload(0.8)))
    assert result["stars"] == 3                                       # 다수 판단(높음·많이) 적용: 0.8 m -> 안전 82
    out = capsys.readouterr().out
    assert "3회 동시 호출, 물건별 다수결" in out and "토큰 입력 6000 / 출력 300" in out
    assert "[투표 높음·많이 2, 중간·보통 1]" in out
    rec = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
    assert rec["judgmentVotes"] == {"Phone_01(Clone)": ["medium/medium", "high/large", "high/large"]}
    assert rec["objectJudgments"][0]["risk"] == "high" and rec["llm"]["calls"] == 3


def test_summarize_reports_votes(tmp_path):
    import os, subprocess, sys
    rows = [{"mode": "object-judgment", "model": "m", "temperature": 0.0, "ablation": [], "variant": [], "stageId": 3,
             "stars": 3, "obstacleSafetyScore": 100.0, "insideTargetZone": True, "nearest": [],
             "objectJudgments": [{"name": "Laptop_01(Clone)", "risk": "high", "requiredClearance": "large"}],
             "judgmentVotes": {"Laptop_01(Clone)": v}} for v in (["high/large"] * 3, ["high/large", "high/large", "medium/medium"])]
    log = tmp_path / "votes.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    out = subprocess.run([sys.executable, "tools/summarize_experiments.py", str(log)], capture_output=True, text=True,
                         cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))).stdout
    assert "다수결 전 개별 호출 판단: Laptop high/largex5 medium/mediumx1 (만장일치 1/2)" in out


def test_summarize_reports_votes_per_stage(tmp_path):
    import os, subprocess, sys
    def row(stage, votes):
        final = max(set(votes), key=votes.count).split("/")
        return {"mode": "object-judgment", "model": "m", "temperature": 0.0, "ablation": [], "variant": [], "stageId": stage,
                "stars": 3, "obstacleSafetyScore": 100.0, "insideTargetZone": True, "nearest": [],
                "objectJudgments": [{"name": "Phone_01(Clone)", "risk": final[0], "requiredClearance": final[1]}],
                "judgmentVotes": {"Phone_01(Clone)": votes}}
    rows = [row(1, ["medium/medium"] * 3), row(3, ["high/large", "high/large", "medium/medium"])]
    log = tmp_path / "sv.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    out = subprocess.run([sys.executable, "tools/summarize_experiments.py", str(log)], capture_output=True, text=True,
                         cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))).stdout
    assert "Stage 1: Phone medium/mediumx1 || 개별 호출: Phone medium/mediumx3 (만장일치 1/1)" in out
    assert "Stage 3: Phone high/largex1 || 개별 호출: Phone high/largex2 medium/mediumx1 (만장일치 0/1)" in out


@pytest.mark.object_mode
def test_object_diag_warns_when_no_candidate_inside_zone(monkeypatch, capsys):
    payload = zone_payload(0.8)
    payload["targetZone"] = {"centerX": -0.9, "centerZ": -0.5, "sizeX": 0.1, "sizeZ": 0.1}    # 후보 대표점이 하나도 없는 위치
    result, _ = _object_flow(monkeypatch, payload, [judge("Phone_01(Clone)", "high", "large")])
    assert result["isTargetReached"] is False
    assert "목표 구역(중심 -0.90, -0.50) 안에 후보 대표점이 없어" in capsys.readouterr().out


@pytest.mark.object_mode
def test_object_mode_result_carries_ai_judgments(monkeypatch):
    result, _ = _object_flow(monkeypatch, zone_payload(0.8), [judge("Phone_01(Clone)", "high", "large", "스마트폰")])
    assert result["aiJudgments"] == [{"displayName": "스마트폰", "risk": "high", "requiredClearance": "large", "clearanceMeters": 1.0,
                                      "hazardType": "", "workArea": "", "relation": "", "contextFit": "", "contextBasis": ""}]                 # 거리만 판단한 응답: 종류·작업 공간 없음



@pytest.mark.object_mode
def test_object_mode_drops_numbers_from_display_names(monkeypatch):
    result, _ = _object_flow(monkeypatch, zone_payload(0.8), [judge("Phone_01(Clone)", "high", "large", "스마트폰 01")])
    assert result["aiJudgments"][0]["displayName"] == "스마트폰"
    assert evaluator.plain_display_name(judge("Phone_01(Clone)", "high", "large", "노트북_02")).displayName == "노트북"
    assert evaluator.plain_display_name(judge("Phone_01(Clone)", "high", "large", "123")).displayName == "123"   # 숫자뿐이면 그대로

def test_new_object_types_in_hint_categories(payload):
    scene = ScenePayload.model_validate({"regions": [region("R", 0, 0, [("Tablet_01", 0.3), ("Tumbler_01", 0.3), ("Notebook_01", 0.3)])],
                                         "objects": [obj("Tablet_01", semantic("Tablet", 0.5, "Glass", fragile=True)),
                                                     obj("Tumbler_01", semantic("Tumbler", 0.5, "Metal", liquid=True)),
                                                     obj("Notebook_01", semantic("OpenNotebook", 0.3, "Paper"))]})
    assert evaluator.hint_category("Tablet_01", scene) == "전자기기가"
    assert evaluator.hint_category("Tumbler_01", scene) == "음료가 든 물건이"
    assert evaluator.hint_category("Notebook_01", scene) is None



# ---------------- 다요인 판단 (위험 종류, 작업 공간, 가장자리) ----------------
def cjudge(name, risk_level="low", clearance="none", work="none", hazard="none", display="물건"):
    return ObjectContextJudgment(objectName=name, displayName=display, isElectronic=hazard == "electrical",
                                 basis="근거 문장입니다.", hazardType=hazard,
                                 risk=risk_level, requiredClearance=clearance, workArea=work)


def test_work_area_penalty_stays_on_player_side_when_rotated():
    j = cjudge("Laptop", work="large")                               # 깊이 0.35 m, 최대 감점 50
    def obj(yaw):
        return SceneObjectDto.model_validate({"objectName": "Laptop", "position": {"x": 0, "y": 0, "z": 0},
                                              "sizeMeters": {"x": 0.3, "y": 0.02, "z": 0.2}, "yawDegrees": yaw})
    p = lambda x, z: evaluator.Vector3Dto(x=x, y=0, z=z)
    assert evaluator.work_area_penalty(j, obj(0), p(0, -0.2)) == 50.0                      # 플레이어 쪽(-Z) 작업 공간 안
    assert evaluator.work_area_penalty(j, obj(0), p(0, 0.3)) == 0.0                        # 뒤쪽
    assert evaluator.work_area_penalty(j, obj(0), p(0.25, -0.2)) == pytest.approx(25.0)    # 옆으로 0.05 m 벗어남
    assert evaluator.work_area_penalty(j, obj(180), p(0, -0.2)) == pytest.approx(50.0)     # 돌려도 플레이어 쪽 그대로
    assert evaluator.work_area_penalty(j, obj(180), p(0, 0.2)) == 0.0
    assert evaluator.work_area_penalty(j, obj(90), p(-0.2, 0)) == 0.0                      # 옆으로 돌지 않는다
    assert evaluator.work_area_penalty(j, obj(90), p(0, -0.3)) == pytest.approx(50.0)      # 90도: 바닥 Z 반폭 0.15 앞
    assert evaluator.work_area_penalty(j, obj(90), p(0.2, -0.3)) == pytest.approx(25.0)    # 90도: 폭 0.2 + 양옆 0.05 밖 0.05
    assert evaluator.work_area_penalty(cjudge("Laptop", work="none"), obj(0), p(0, -0.2)) == 0.0
    assert evaluator.work_area_penalty(j, obj(None), p(0, -0.2)) == 50.0                   # 방향을 몰라도 회전 0으로 계산
    assert evaluator.work_area_penalty(judge("Laptop", "high", "large"), obj(0), p(0, -0.2)) == 0.0   # 거리만 판단(이전 방식)


def _edge_scene(x, z, size=(0.08, 0.02, 0.16), yaw=0.0, placed=True):
    return ScenePayload.model_validate({
        "supports": [{"supportName": "Table_01", "sizeMeters": {"x": 2.0, "y": 0.05, "z": 1.2}, "center": {"x": 0, "y": 0.7, "z": 0}}],
        "objects": [{"objectName": "Phone_01(Clone)", "position": {"x": x, "y": 0.75, "z": z},
                     "semantic": {"objectType": "Phone"}, "playerPlaced": placed, "yawDegrees": yaw,
                     "sizeMeters": {"x": size[0], "y": size[1], "z": size[2]}}],
        "regions": [region("Table_01.R0", 0.0, 0.0, [])]})


def test_object_edge_deduction_for_player_objects():
    assert evaluator.object_edge_deduction(_edge_scene(0.0, 0.0)) == (0.0, "")                 # 가운데: 감점 없음
    assert evaluator.object_edge_deduction(_edge_scene(0.86, 0.0))[0] == 0.0                   # 바깥면이 가장자리에서 0.1 m
    # 바깥면이 가장자리에 닿음 (여유 0): 0.3 x 낮은 물건 0.6 x 15 = 2.7
    assert evaluator.object_edge_deduction(_edge_scene(0.96, 0.0)) == (2.7, "Phone_01(Clone)")
    # 중심이 가장자리 (절반 걸침): 1 x 0.6 x 15 = 9
    assert evaluator.object_edge_deduction(_edge_scene(1.0, 0.0))[0] == 9.0
    # 좁고 높은 물건(텀블러)은 1배: 중심이 앞 가장자리(z = -0.6)
    assert evaluator.object_edge_deduction(_edge_scene(0.0, -0.6, size=(0.08, 0.2, 0.08)))[0] == 15.0
    # 돌리면 바닥의 월드 폭으로: 90도 돌린 휴대폰의 X 반폭 0.08, 바깥면이 가장자리
    assert evaluator.object_edge_deduction(_edge_scene(0.92, 0.0, yaw=90))[0] == 2.7
    assert evaluator.object_edge_deduction(_edge_scene(1.0, 0.0, placed=False))[0] == 0.0       # 고정 물건은 감점 없음


def test_object_edge_deduction_lowers_total_and_breakdown():
    scene = _edge_scene(1.0, 0.0)
    variant = frozenset({"safety-first", "additive-score"})
    sc = evaluator.score_regions_by_judgment(scene, {}, None, variant)[0]
    assert sc["points"]["objectEdge"] == -9.0
    assert sc["total"] == pytest.approx(91.0)                      # 100 - 9
    items = evaluator.score_breakdown(sc["points"])
    assert items[-1] == {"key": "objectEdge", "label": "물건 걸침 (테이블 끝)", "points": -9.0, "max": 0.0}
    clean = evaluator.score_regions_by_judgment(_edge_scene(0.0, 0.3), {}, None, variant)[0]
    assert all(i["key"] != "objectEdge" for i in evaluator.score_breakdown(clean["points"]))


def test_edge_penalty_uses_support_bounds():
    scene = ScenePayload.model_validate({
        "supports": [{"supportName": "Table_01", "sizeMeters": {"x": 2.0, "y": 0.05, "z": 1.2}, "center": {"x": 0, "y": 0.7, "z": 0}}],
        "regions": [region("Table_01.R0", 0.86, 0.01, []), region("Table_01.R1", 0.0, 0.0, [])]})
    edge = TargetEdgeJudgment(basis="b", edgeSensitivity="high")
    scored = {sc["id"]: sc for sc in evaluator.score_regions_by_judgment(scene, {}, edge)}
    assert scored["Table_01.R0"]["edge"][0] == pytest.approx(0.14)
    assert scored["Table_01.R0"]["safety"] == 89.0                    # 25 x (1 - 0.14 / 0.25) = 11 감점
    assert scored["Table_01.R1"]["safety"] == 100.0
    low = {sc["id"]: sc for sc in evaluator.score_regions_by_judgment(scene, {}, TargetEdgeJudgment(basis="b", edgeSensitivity="low"))}
    assert low["Table_01.R0"]["safety"] == 100.0
    no_center = ScenePayload.model_validate({"regions": [region("Table_01.R0", 0.99, 0.0, [])]})
    assert evaluator.score_regions_by_judgment(no_center, {}, edge)[0]["safety"] == 100.0   # 지지면 정보 없음: 감점 없음


def test_aggregate_work_area_and_edge():
    def resp(work, edge):
        return LLMContextJudgment(targetJudgment=TargetEdgeJudgment(basis=edge, edgeSensitivity=edge),
                                  objectJudgments=[cjudge("Laptop", "high", "large", work)])
    responses = [resp("large", "high"), resp("none", "medium"), resp("large", "low")]
    merged = evaluator.aggregate_judgments(responses)
    assert merged[0].workArea == "large"
    assert evaluator.aggregate_target(responses).edgeSensitivity == "medium"   # 모두 다르면 가운데
    assert evaluator.aggregate_target([LLMObjectJudgment(objectJudgments=[])]) is None


@pytest.mark.object_mode
def test_context_judgment_flow_work_area_hint_and_result(monkeypatch, tmp_path):
    evaluator.reset_hint_state()
    payload = zone_payload(0.9)
    payload["objects"][0]["position"] = {"x": 0.74, "y": 0, "z": 0.2}   # 스마트폰 앞쪽(-Z)이 구역 안 대표점(0.74, 0.01)을 향함
    payload["objects"][0]["yawDegrees"] = 0
    response = LLMContextJudgment(
        targetJudgment=TargetEdgeJudgment(basis="뜨거운 액체가 든 컵입니다.", edgeSensitivity="medium"),
        objectJudgments=[cjudge("Phone_01(Clone)", "low", "none", "large", "electrical", "스마트폰 01")])
    calls = []

    async def fake_request(system_prompt, user_prompt):
        calls.append(system_prompt)
        return response
    monkeypatch.setattr(evaluator, "request_llm_evaluation", fake_request)
    monkeypatch.delenv("PLACEMENT_PROMPT_VARIANT", raising=False)
    log = tmp_path / "w.jsonl"
    monkeypatch.setenv("PLACEMENT_LOG_FILE", str(log))
    results = [asyncio.run(evaluator.evaluate_puzzle_stage_with_llm(payload)) for _ in range(3)]
    assert "작업 공간" in calls[0] and "가장자리" in calls[0]
    assert all(r["selectedRegionId"] == "Table_01.R1" for r in results)          # 작업 공간 감점 50 -> 구역 밖이 이김
    assert "쓰는 사람에게 필요한 앞쪽 공간" in results[1]["reasoning"]
    assert "스마트폰의 앞쪽(쓰는 공간)이 목표 구역 쪽을 향하고 있어요" in results[2]["reasoning"]
    assert results[0]["aiJudgments"] == [{"displayName": "스마트폰", "risk": "low", "requiredClearance": "none",
                                          "clearanceMeters": 0.0, "hazardType": "침수·전기", "workArea": "large",
                                          "relation": "", "contextFit": "", "contextBasis": ""}]
    assert results[0]["edgeSensitivity"] == "medium"
    rec = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
    assert rec["objectJudgments"][0]["workArea"] == "large" and rec["targetJudgment"]["edgeSensitivity"] == "medium"
    assert rec["zoneBest"]["work"] == [{"name": "Phone_01(Clone)", "penalty": 50.0}]



def test_summarize_shows_hazard_and_work_area(tmp_path):
    import os, subprocess, sys
    def row(ctx, work):
        return {"mode": "object-judgment", "model": "m", "temperature": 0.0, "ablation": [], "variant": [], "stageId": 6,
                "stars": 3, "obstacleSafetyScore": 90.0, "insideTargetZone": True, "nearest": [],
                "context": {"spatialContext": ctx, "activityContext": "x"},
                "targetJudgment": {"edgeSensitivity": "high", "basis": "b"},
                "objectJudgments": [{"name": "Laptop_02", "risk": "high", "requiredClearance": "large",
                                     "hazardType": "electrical", "workArea": work}]}
    log = tmp_path / "f.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in [row("Office", "large"), row("Dining", "none")]), encoding="utf-8")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = subprocess.run([sys.executable, "tools/summarize_experiments.py", str(log)], capture_output=True, text=True, cwd=root).stdout
    assert "물건별 위험 종류/작업 공간: Laptop electrical/largex1 electrical/nonex1" in out
    assert "컵 가장자리 민감도 highx2" in out
    assert "위험 종류/작업 공간: Laptop electrical/largex1" in out          # 맥락별



@pytest.mark.object_mode
def test_diag_warns_when_electronic_object_is_not_electrical_hazard(monkeypatch, capsys):
    evaluator.reset_hint_state()
    odd = cjudge("Phone_01(Clone)", "medium", "medium", "none", "breakage", "스마트폰").model_copy(update={"isElectronic": True})
    response = LLMContextJudgment(targetJudgment=TargetEdgeJudgment(basis="b", edgeSensitivity="low"), objectJudgments=[odd])

    async def fake_request(system_prompt, user_prompt):
        return response
    monkeypatch.setattr(evaluator, "request_llm_evaluation", fake_request)
    monkeypatch.delenv("PLACEMENT_PROMPT_VARIANT", raising=False)
    asyncio.run(evaluator.evaluate_puzzle_stage_with_llm(zone_payload(0.9)))
    out = capsys.readouterr().out
    assert "전자기기 / 종류 충돌·파손" in out
    assert "경고: 전자기기로 판단했지만 위험 종류가 침수·전기가 아님" in out and "Phone_01(Clone)" in out



def test_judgment_input_rounds_sizes_so_rotation_noise_keeps_cache_key():
    a, b = zone_payload(0.5), zone_payload(0.5)
    a["objects"][0]["sizeMeters"] = {"x": 0.08000001, "y": 0.015, "z": 0.16000002}
    b["objects"][0]["sizeMeters"] = {"x": 0.07999999, "y": 0.0149999, "z": 0.1599998}
    pa = evaluator.build_object_judgment_user_prompt(ScenePayload.model_validate(a))
    pb = evaluator.build_object_judgment_user_prompt(ScenePayload.model_validate(b))
    assert pa == pb and '"sizeMeters":{"x":0.08,"y":0.015,"z":0.16}' in pa



# ---------------- 장면 기록과 재평가 ----------------
@pytest.mark.object_mode
def test_scene_logging_and_replay_compares_conditions(monkeypatch, tmp_path):
    import importlib, os, sys as _sys
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _sys.path.insert(0, os.path.join(root, "tools"))
    replay = importlib.import_module("replay_experiments")

    async def fake_request(system_prompt, user_prompt):
        if evaluator.response_model() is LLMContextJudgment:
            return LLMContextJudgment(targetJudgment=TargetEdgeJudgment(basis="b", edgeSensitivity="low"),
                                      objectJudgments=[cjudge("Phone_01(Clone)", "low", "none", "none", "electrical")])
        return LLMObjectJudgment(objectJudgments=[judge("Phone_01(Clone)", "high", "large", "스마트폰")])
    monkeypatch.setattr(evaluator, "request_llm_evaluation", fake_request)
    monkeypatch.delenv("PLACEMENT_PROMPT_VARIANT", raising=False)
    monkeypatch.delenv("PLACEMENT_ABLATION", raising=False)

    log = tmp_path / "play.jsonl"
    monkeypatch.setenv("PLACEMENT_LOG_FILE", str(log))
    monkeypatch.setenv("PLACEMENT_LOG_SCENE", "1")
    asyncio.run(evaluator.evaluate_puzzle_stage_with_llm(zone_payload(0.4)))      # 플레이 기록 (장면 포함)
    assert "scene" in json.loads(log.read_text(encoding="utf-8").splitlines()[0])

    rows = replay.load_scenes(str(log))
    out = tmp_path / "play_replay.jsonl"
    conditions = [replay.parse_condition("multi"), replay.parse_condition("distance"),
                  replay.parse_condition("variant=distance-only;ablation=context+semantic")]
    results = replay.run_replay(rows, conditions, str(out))
    assert results["multi"][0]["isTargetReached"] is True                  # 낮음 판단: 구역 안 그대로
    assert results["distance"][0]["isTargetReached"] is False              # 높음·1.0 m: 0.4 m는 구역 밖이 이김
    recs = [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines()]
    assert [r["replay"]["condition"] for r in recs] == ["multi", "distance", "variant=distance-only;ablation=context+semantic"]
    assert recs[1]["variant"] == ["distance-only"] and recs[2]["ablation"] == ["context", "semantic"]
    assert all("scene" not in r for r in recs)
    assert os.environ.get("PLACEMENT_LOG_FILE") == str(log)                # 환경 변수 복원
    text = "\n".join(replay.describe(rows, results))
    assert "조건에 따라 결과(별·구역 안 여부)가 달라진 장면: 1/1" in text
    assert replay.load_scenes(str(out)) == []                              # 재평가 기록은 다시 재평가하지 않음
    with pytest.raises(ValueError):
        replay.parse_condition("nonsense")



def test_replay_stage_context_reads_stage_data_and_replaces_scene_meta():
    import importlib, os, sys as _sys
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _sys.path.insert(0, os.path.join(root, "tools"))
    replay = importlib.import_module("replay_experiments")
    contexts = replay.stage_contexts()
    assert len(contexts) == 12                    # 스테이지 11·12 (쌍 스테이지) 포함
    assert contexts[6][0] == "Office" and "노트북" in contexts[6][1]          # 상황 문장 (유니코드 이스케이프 해석)
    assert contexts[9][0] == "Dining" and "식기 트레이" in contexts[9][1]
    rows = [{"stageId": 6, "scene": {"meta": {"spatialContext": "Dining", "activityContext": "Eating Meal"}}},
            {"stageId": 99, "scene": {"meta": {"spatialContext": "Dining"}}}]
    out = replay.with_stage_context(rows, contexts)
    assert out[0]["scene"]["meta"]["activityContext"] == contexts[6][1] and out[0]["_stageContext"]
    assert rows[0]["scene"]["meta"]["activityContext"] == "Eating Meal"        # 원본은 그대로
    assert out[1] is rows[1]


# ---------------- 응답 지연 측정 (timing) ----------------
def test_fallback_response_reports_fallback_timing(payload, monkeypatch):
    async def broken_llm(system_prompt, user_prompt):
        raise RuntimeError("API down")

    monkeypatch.setattr(evaluator, "request_llm_evaluation", broken_llm)
    with TestClient(main.app).websocket_connect("/ws/placement") as ws:
        ws.send_text(json.dumps(payload))
        result = ws.receive_json()

    assert result["timing"]["path"] == "fallback"
    assert result["timing"]["llmSeconds"] == 0.0 and result["timing"]["llmCalls"] == 0
    assert result["timing"]["serverSeconds"] < 0.1        # 비기능 요구사항: 폴백 처리 0.1초 이내 (LLM 예외까지의 대기 제외)


def test_fail_response_has_no_timing(monkeypatch):
    with TestClient(main.app).websocket_connect("/ws/placement") as ws:
        ws.send_text(json.dumps({"targetZone": {"centerX": 0, "centerZ": 0, "sizeX": 0.4, "sizeZ": 0.4}, "regions": []}))
        result = ws.receive_json()
    assert result["status"] == "fail" and "timing" not in result


# ---------------- 함께 쓰는 관계 (affordance 변형) ----------------
def ajudge(name, relation="nearby", clearance="small", display="식기 트레이"):
    from schemas import ObjectAffordanceJudgment
    return ObjectAffordanceJudgment(objectName=name, displayName=display, isElectronic=False, basis="식사하며 함께 씁니다.",
                                    hazardType="breakage", risk="low", requiredClearance=clearance, workArea="none",
                                    relation=relation)


def test_affordance_variant_is_opt_in_and_keeps_default_prompt(monkeypatch):
    from schemas import LLMAffordanceJudgment
    monkeypatch.delenv("PLACEMENT_PROMPT_VARIANT", raising=False)
    assert evaluator.response_model() is LLMContextJudgment
    assert evaluator.prompt_fingerprint().startswith("5670eb88")          # 기본 다요인 판단 문장은 그대로
    default_prompt = evaluator.build_object_judgment_prompt(ScenePayload.model_validate(zone_payload(0.9)))
    assert "함께 쓰는 관계" not in default_prompt
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "affordance")
    assert evaluator.response_model() is LLMAffordanceJudgment
    assert "factors=hazard+clearance+workArea+edge+relation" in evaluator.prompt_fingerprint()
    prompt = evaluator.build_object_judgment_prompt(ScenePayload.model_validate(zone_payload(0.9)), frozenset(),
                                                    frozenset({"affordance"}))
    assert "4. 함께 쓰는 관계" in prompt and prompt.startswith(default_prompt.split("[작성 지침]")[0].rstrip("\n"))
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "affordance,distance-only")   # 거리만 판단에는 관계를 붙이지 않는다
    assert evaluator.response_model() is LLMObjectJudgment


def test_nearby_penalty_grows_outside_the_near_range():
    from schemas import SceneObjectDto
    tray = SceneObjectDto.model_validate({"objectName": "PlateTray_02", "sizeMeters": {"x": 0.4, "y": 0.03, "z": 0.3}})
    j = ajudge("PlateTray_02")                                    # 필요 거리 small 0.3 + 절반 0.2 + 0.35 = 0.85 m까지 감점 없음
    assert evaluator.nearby_limit(j, tray) == pytest.approx(0.85)
    assert evaluator.nearby_penalty(j, tray, 0.5) == 0.0
    assert evaluator.nearby_penalty(j, tray, 0.85) == 0.0
    assert evaluator.nearby_penalty(j, tray, 1.0) == pytest.approx(10.0)    # 0.15 m 넘음 / 0.3 m -> 절반
    assert evaluator.nearby_penalty(j, tray, 1.6) == pytest.approx(20.0)    # 최대
    assert evaluator.nearby_penalty(ajudge("PlateTray_02", relation="none"), tray, 1.6) == 0.0
    assert evaluator.nearby_penalty(cjudge("PlateTray_02"), tray, 1.6) == 0.0   # 관계를 판단하지 않는 기본 방식


def test_scoring_applies_nearby_penalty_to_safety():
    scene = ScenePayload.model_validate(zone_payload(1.5, plant=0.3))   # R0(구역 안): 화분 0.3 m, R1(구역 밖): 화분 1.2 m
    judgments = {"Plant_01(Clone)": ajudge("Plant_01(Clone)", clearance="none", display="화분")}   # 크기 없음 -> 0.35 m까지
    scored = {sc["id"]: sc for sc in evaluator.score_regions_by_judgment(scene, judgments)}
    assert scored["Table_01.R0"]["near"] == [] and scored["Table_01.R0"]["safety"] == 100.0
    assert scored["Table_01.R1"]["near"][0][2] == pytest.approx(20.0)   # 0.85 m 넘음 -> 최대 20
    assert scored["Table_01.R1"]["safety"] == pytest.approx(80.0)


def test_relation_votes_majority():
    from schemas import LLMAffordanceJudgment
    def resp(rel):
        return LLMAffordanceJudgment(targetJudgment=TargetEdgeJudgment(basis="b", edgeSensitivity="high"),
                                     objectJudgments=[ajudge("PlateTray_02", relation=rel)])
    merged = evaluator.aggregate_judgments([resp("nearby"), resp("none"), resp("nearby")])
    assert merged[0].relation == "nearby"
    merged = evaluator.aggregate_judgments([resp("none"), resp("none"), resp("nearby")])
    assert merged[0].relation == "none"


@pytest.mark.object_mode
def test_affordance_flow_reports_relation_and_near_penalty(monkeypatch, tmp_path):
    from schemas import LLMAffordanceJudgment
    evaluator.reset_hint_state()
    response = LLMAffordanceJudgment(targetJudgment=TargetEdgeJudgment(basis="b", edgeSensitivity="low"),
                                     objectJudgments=[ajudge("Plant_01(Clone)", clearance="none", display="화분 02"),
                                                      cjudge_aff("Phone_01(Clone)")])

    async def fake_request(system_prompt, user_prompt):
        assert "4. 함께 쓰는 관계" in system_prompt
        return response
    monkeypatch.setattr(evaluator, "request_llm_evaluation", fake_request)
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "affordance")
    monkeypatch.setenv("PLACEMENT_JUDGMENT_CACHE", "0")
    log = tmp_path / "a.jsonl"
    monkeypatch.setenv("PLACEMENT_LOG_FILE", str(log))
    result = asyncio.run(evaluator.evaluate_puzzle_stage_with_llm(zone_payload(1.5, plant=1.0)))
    relations = {j["displayName"]: j["relation"] for j in result["aiJudgments"]}
    assert relations == {"화분": "nearby", "스마트폰": "none"}
    rec = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
    assert {j["name"]: j["relation"] for j in rec["objectJudgments"]} == {"Plant_01(Clone)": "nearby", "Phone_01(Clone)": "none"}
    assert rec["near"] and rec["near"][0]["name"] == "Plant_01(Clone)"            # 구역 안 자리도 화분에서 1.0 m -> 감점
    assert rec["relationVotes"]["Plant_01(Clone)"] == ["nearby"] * evaluator.judgment_votes()


def cjudge_aff(name):
    from schemas import ObjectAffordanceJudgment
    return ObjectAffordanceJudgment(objectName=name, displayName="스마트폰", isElectronic=True, basis="b", hazardType="electrical",
                                    risk="low", requiredClearance="none", workArea="none", relation="none")


def test_near_issue_hint_names_the_object_from_the_third_failure():
    judgments = {"PlateTray_02": ajudge("PlateTray_02")}
    scored = [{"inside": False, "details": [], "near": []},
              {"inside": True, "details": [("PlateTray_02", 1.2, 0.0)], "near": [("PlateTray_02", 1.2, 20.0)]}]
    assert evaluator.zone_near_issue(scored, judgments) == "PlateTray_02"
    scene = ScenePayload.model_validate(zone_payload(0.9))
    assert "함께 쓰는 물건이 목표 구역에서 너무 멀리" in evaluator.failure_hint(2, [], judgments, scene, None, "PlateTray_02")
    assert "식기 트레이를 목표 구역 가까이로 옮겨 보세요" in evaluator.failure_hint(3, [], judgments, scene, None, "PlateTray_02")
    assert "앞쪽" in evaluator.failure_hint(3, [], judgments, scene, "PlateTray_02", "PlateTray_02")   # 작업 공간 힌트가 우선


def test_summarize_shows_relation_by_context(tmp_path):
    import os, subprocess, sys
    def row(ctx, relation):
        return {"mode": "object-judgment", "model": "m", "temperature": 0.0, "ablation": [], "variant": ["affordance"],
                "stageId": 9, "stars": 3, "obstacleSafetyScore": 90.0, "insideTargetZone": True, "nearest": [],
                "context": {"spatialContext": ctx, "activityContext": "x"},
                "objectJudgments": [{"name": "PlateTray_02", "risk": "low", "requiredClearance": "small",
                                     "hazardType": "breakage", "workArea": "large", "relation": relation}],
                "relationVotes": {"PlateTray_02": [relation] * 3}, "near": []}
    log = tmp_path / "r.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in [row("Dining", "nearby"), row("Office", "none")]), encoding="utf-8")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = subprocess.run([sys.executable, "tools/summarize_experiments.py", str(log)], capture_output=True, text=True, cwd=root).stdout
    assert "물건별 함께 쓰는 관계: PlateTray nearbyx1 nonex1 (관계 만장일치 2/2)" in out
    assert "함께 쓰는 관계: PlateTray nearbyx1" in out          # 맥락별


def test_nearby_penalty_uses_the_closest_used_together_object():
    payload = zone_payload(1.5, plant=1.0)
    payload["objects"].append({"objectName": "Tray_02", "semantic": {"objectType": "Plate"}})
    for r, d in zip(payload["regions"], (0.2, 1.5)):          # R0(구역 안): 트레이 옆, R1: 둘 다 멂
        r["distancesToObjects"].append({"objectName": "Tray_02", "distance": d})
    scene = ScenePayload.model_validate(payload)
    judgments = {"Plant_01(Clone)": ajudge("Plant_01(Clone)", clearance="none", display="화분"),
                 "Tray_02": ajudge("Tray_02", clearance="none")}
    scored = {sc["id"]: sc for sc in evaluator.score_regions_by_judgment(scene, judgments)}
    assert scored["Table_01.R0"]["near"] == [] and scored["Table_01.R0"]["safety"] == 100.0   # 화분은 멀어도 트레이가 가까움
    assert len(scored["Table_01.R1"]["near"]) == 1 and scored["Table_01.R1"]["safety"] == pytest.approx(80.0)


# ---------------- 맥락 적합도 + 하드 제약 (context-score 변형) ----------------
def fjudge(name, fit="attract_close", risk_level="low", clearance="small", display="식기 트레이"):
    from schemas import ObjectContextFitJudgment
    return ObjectContextFitJudgment(objectName=name, displayName=display, isElectronic=False, basis="식사하며 함께 씁니다.",
                                    hazardType="breakage", risk=risk_level, requiredClearance=clearance, workArea="none",
                                    contextBasis="식사하며 함께 씁니다.", contextFit=fit)


def test_context_score_variant_is_opt_in(monkeypatch):
    from schemas import LLMContextFitJudgment
    monkeypatch.delenv("PLACEMENT_PROMPT_VARIANT", raising=False)
    assert evaluator.prompt_fingerprint().startswith("5670eb88")
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "context-score")
    assert evaluator.response_model() is LLMContextFitJudgment
    assert "weights=0.3/0.5/0.2, hard-constraint" in evaluator.prompt_fingerprint()
    prompt = evaluator.build_object_judgment_prompt(ScenePayload.model_validate(zone_payload(0.9)), frozenset(),
                                                    frozenset({"context-score"}))
    assert "4. 맥락 적합도" in prompt and "함께 쓰는 관계" not in prompt
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "context-score,affordance")          # 둘 다면 맥락 적합도가 우선
    assert evaluator.response_model() is LLMContextFitJudgment


def test_context_fit_ranges():
    from schemas import SceneObjectDto
    tray = SceneObjectDto.model_validate({"objectName": "T", "sizeMeters": {"x": 0.4, "y": 0.03, "z": 0.3}})   # 절반 0.2 m
    close, reach, avoid = (fjudge("T", clearance="none"), fjudge("T", "attract_reach", clearance="none"),
                           fjudge("T", "avoid", clearance="none"))
    assert evaluator.context_fit(close, tray, 0.3) == 1.0                    # 간격 0.1 m: 바로 옆 범위 안
    assert evaluator.context_fit(close, tray, 0.525) == pytest.approx(0.5)   # 간격 0.325 = 범위 끝 0.2 + 0.125 -> 절반
    assert evaluator.context_fit(close, tray, 1.0) == 0.0
    assert evaluator.context_fit(reach, tray, 0.25) == pytest.approx(0.8)    # 간격 0.05: 범위 시작 0.1보다 0.05 가까움
    assert evaluator.context_fit(avoid, tray, 0.45) == pytest.approx(0.5)    # 간격 0.25 / 0.5
    assert evaluator.context_fit(avoid, tray, 0.9) == 1.0
    assert evaluator.context_fit(fjudge("T", "neutral"), tray, 0.3) is None
    assert evaluator.context_fit(cjudge("T"), tray, 0.3) is None             # 맥락 적합도를 판단하지 않는 기본 방식
    assert evaluator.context_fit(fjudge("T"), tray, 0.25) == pytest.approx(0.8)   # 필요 거리 0.3 m -> 범위가 간격 0.1~0.3 m로 밀림
    laptop = fjudge("L", "attract_reach", "high", "large")                   # 필요 거리 1.0 m -> 범위가 간격 0.8~1.15 m로 밀림
    assert evaluator.context_fit(laptop, tray, 0.5) == 0.0                   # 위험 거리 안쪽으로는 끌어당기지 않음
    assert evaluator.context_fit(laptop, tray, 1.1) == 1.0


def test_context_score_weights_env(monkeypatch):
    monkeypatch.setenv("PLACEMENT_SCORE_WEIGHTS", "3,5,2")
    assert evaluator.context_score_weights() == (0.3, 0.5, 0.2)
    monkeypatch.setenv("PLACEMENT_SCORE_WEIGHTS", "0.3,0.7")              # 잘못된 값 -> 기본값
    assert evaluator.context_score_weights() == (0.3, 0.5, 0.2)


def test_context_score_changes_selection_and_hard_constraint_excludes_dangerous_spot():
    # R0(구역 안): 화분(끌림)이 0.1 m, 스마트폰(위험 높음, 1.0 m) 0.4 m -> 하드 제약(0.5 m 미만) 위반
    # R1(구역 밖): 둘 다 멂
    scene = ScenePayload.model_validate(zone_payload(0.4, phone_distance_far=1.5, plant=0.1))
    judgments = {"Plant_01(Clone)": fjudge("Plant_01(Clone)", clearance="none", display="화분"),
                 "Phone_01(Clone)": fjudge("Phone_01(Clone)", "neutral", "high", "large", "스마트폰")}
    v = frozenset({"context-score"})
    scored = evaluator.score_regions_by_judgment(scene, judgments, None, v)
    by_id = {sc["id"]: sc for sc in scored}
    assert by_id["Table_01.R0"]["violations"] and by_id["Table_01.R0"]["excluded"]
    assert scored[0]["id"] == "Table_01.R1"                                   # 맥락은 좋아도 위험한 자리는 뽑히지 않음
    assert by_id["Table_01.R0"]["context"] == 100.0 and by_id["Table_01.R1"]["context"] == 0.0
    # 위험이 하드 제약 밖(0.6 m)이면 맥락 점수가 구역 안 자리를 끌어올린다
    scene = ScenePayload.model_validate(zone_payload(0.6, phone_distance_far=1.5, plant=0.1))
    scored = evaluator.score_regions_by_judgment(scene, judgments, None, v)
    assert not scored[0]["violations"] and scored[0]["id"] == "Table_01.R0"


def test_hard_constraint_falls_back_when_every_spot_violates():
    scene = ScenePayload.model_validate(zone_payload(0.2, phone_distance_far=0.3))
    judgments = {"Phone_01(Clone)": fjudge("Phone_01(Clone)", "neutral", "high", "large", "스마트폰")}
    scored = evaluator.score_regions_by_judgment(scene, judgments, None, frozenset({"context-score"}))
    assert all(sc["violations"] for sc in scored) and not any(sc["excluded"] for sc in scored)


def test_context_votes_majority():
    from schemas import LLMContextFitJudgment
    def resp(fit):
        return LLMContextFitJudgment(targetJudgment=TargetEdgeJudgment(basis="b", edgeSensitivity="high"),
                                     objectJudgments=[fjudge("T", fit)])
    assert evaluator.aggregate_judgments([resp("attract_close"), resp("neutral"), resp("attract_close")])[0].contextFit == "attract_close"
    assert evaluator.aggregate_judgments([resp("attract_close"), resp("neutral"), resp("avoid")])[0].contextFit == "neutral"


@pytest.mark.object_mode
def test_context_score_flow_records_scores(monkeypatch, tmp_path):
    from schemas import LLMContextFitJudgment
    evaluator.reset_hint_state()
    response = LLMContextFitJudgment(targetJudgment=TargetEdgeJudgment(basis="b", edgeSensitivity="low"),
                                     objectJudgments=[fjudge("Plant_01(Clone)", clearance="none", display="화분 02"),
                                                      fjudge("Phone_01(Clone)", "neutral", "high", "large", "스마트폰")])

    async def fake_request(system_prompt, user_prompt):
        assert "4. 맥락 적합도" in system_prompt
        return response
    monkeypatch.setattr(evaluator, "request_llm_evaluation", fake_request)
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "context-score")
    monkeypatch.setenv("PLACEMENT_JUDGMENT_CACHE", "0")
    log = tmp_path / "c.jsonl"
    monkeypatch.setenv("PLACEMENT_LOG_FILE", str(log))
    result = asyncio.run(evaluator.evaluate_puzzle_stage_with_llm(zone_payload(0.4, phone_distance_far=1.5, plant=0.1)))
    assert result["selectedRegionId"] == "Table_01.R1"
    assert {j["displayName"]: j["contextFit"] for j in result["aiJudgments"]} == {"화분": "attract_close", "스마트폰": "neutral"}
    rec = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
    assert rec["excludedCount"] == 1 and rec["hardFallback"] is False and rec["weights"] == [0.3, 0.5, 0.2]
    assert rec["safetyOnlyBest"] in {"Table_01.R0", "Table_01.R1"} and rec["contextScore"] == 0.0
    assert rec["contextVotes"]["Plant_01(Clone)"] == ["attract_close"] * evaluator.judgment_votes()


def test_summarize_and_replay_report_context_score_effect(tmp_path):
    import os, subprocess, sys
    def row(ctx, fit, selected, safety_best):
        return {"mode": "object-judgment", "model": "m", "temperature": 0.0, "ablation": [], "variant": ["context-score"],
                "stageId": 9, "stars": 3, "obstacleSafetyScore": 90.0, "insideTargetZone": True, "nearest": [],
                "context": {"spatialContext": ctx, "activityContext": "x"}, "selectedRegionId": selected,
                "safetyOnlyBest": safety_best, "contextScore": 80.0, "excludedCount": 1,
                "objectJudgments": [{"name": "PlateTray_02", "risk": "low", "requiredClearance": "small",
                                     "hazardType": "breakage", "workArea": "large", "contextFit": fit}],
                "contextVotes": {"PlateTray_02": [fit] * 3}}
    log = tmp_path / "c.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in [row("Dining", "attract_close", "R1", "R0"),
                                                      row("Office", "neutral", "R2", "R2")]), encoding="utf-8")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = subprocess.run([sys.executable, "tools/summarize_experiments.py", str(log)], capture_output=True, text=True, cwd=root).stdout
    assert "물건별 맥락 적합도: PlateTray attract_closex1 neutralx1 (만장일치 2/2)" in out
    assert "맥락 점수로 선택 자리가 바뀐 제출 1/2" in out and "하드 제약으로 제외된 후보가 있던 제출 2/2" in out

    sys.path.insert(0, os.path.join(root, "tools"))
    import replay_experiments
    res = lambda rid: {"selectedRegionId": rid, "isTargetReached": True, "stars": 3, "totalScore": 90.0,
                       "metrics": {"obstacleSafetyScore": 90.0}}
    lines = replay_experiments.describe([{"stageId": 1}, {"stageId": 2}],
                                        {"multi": [res("A"), res("B")], "context-score": [res("A"), res("C")]})
    assert "   multi 대비 context-score: 선택 자리가 바뀐 장면 1/2" in lines


# ---------------- 이 브랜치의 기본 평가 ----------------
@pytest.mark.branch_default
def test_branch_default_is_safety_first_and_multi_factor_restores_previous(monkeypatch):
    from schemas import LLMContextFitJudgment
    monkeypatch.delenv("PLACEMENT_PROMPT_VARIANT", raising=False)
    assert evaluator.active_prompt_variants() == frozenset({"safety-first", "additive-score", "risk-no-context",
                                                            "ontology-floor", "work-separate"})   # V3 (docs/ontology.md 6-6)
    assert evaluator.context_votes() == 5 and evaluator.risk_judgment_ablation(frozenset(), evaluator.active_prompt_variants()) == {"context"}
    assert evaluator.response_model() is LLMContextJudgment                       # 위험 판단만 (맥락 판단은 따로)
    assert "additive 30/30/10/10/20" in evaluator.prompt_fingerprint()
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "safety-first")              # 곱해서 깎는 안전 우선 (비교)
    assert evaluator.active_prompt_variants() == frozenset({"safety-first"})
    monkeypatch.delenv("PLACEMENT_PROMPT_VARIANT", raising=False)
    assert "contextFit(separate)" in evaluator.prompt_fingerprint()
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "multi-factor")              # 이전 기본
    assert evaluator.response_model() is LLMContextJudgment
    assert evaluator.prompt_fingerprint().startswith("5670eb88")
    for other in ("distance-only", "affordance", "per-candidate-scoring"):        # 다른 방식을 지정하면 기본을 더하지 않음
        monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", other)
        assert "safety-first" not in evaluator.active_prompt_variants()
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "attribute-line")             # 방식이 아닌 변형만 지정하면 기본을 더함
    assert evaluator.active_prompt_variants() == frozenset({"attribute-line"}) | evaluator.DEFAULT_PROMPT_VARIANTS
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "safety-first,additive-score")               # 이전 기본 (위험 판단에 맥락 포함)
    assert evaluator.context_votes() == 3 and evaluator.prompt_fingerprint().startswith("09f7a84a")


def test_first_failure_hint_points_to_context_when_no_hazard():
    judgments = {"PlateTray_02": ajudge("PlateTray_02")}
    scene = ScenePayload.model_validate(zone_payload(0.9))
    assert "함께 쓰는 물건이 어디 있는지" in evaluator.failure_hint(1, [], judgments, scene, None, "PlateTray_02")
    assert "꺼려지는 물건" in evaluator.failure_hint(1, ["PlateTray_02"], judgments, scene, None, "PlateTray_02")


@pytest.mark.branch_default
def test_selection_rule_describes_context_score(monkeypatch):
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "context-score")
    rule = evaluator.describe_selection_rule()
    assert "하드 제약" in rule and "맥락 적합도 x 0.2" in rule and "안전 x 0.5" in rule


@pytest.mark.branch_default
def test_selection_rule_describes_safety_first(monkeypatch):
    monkeypatch.delenv("PLACEMENT_PROMPT_VARIANT", raising=False)
    monkeypatch.setenv("PLACEMENT_SAFETY_DISTANCE", "0.8")
    assert evaluator.describe_selection_rule().startswith("안전 우선 + 점수 쌓기")       # 기본
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "safety-first")
    rule = evaluator.describe_selection_rule()
    assert rule.startswith("안전 우선") and "0.8 m 이상 = 허용" in rule and "0.4 m 미만 = 금지" in rule
    assert "safety-first D=0.8m" in evaluator.prompt_fingerprint()
    prompt = evaluator.build_object_judgment_prompt(ScenePayload.model_validate(zone_payload(0.9)), frozenset(),
                                                    frozenset({"safety-first"}))
    assert "4. 위험 판단 원칙" in prompt and "안전성을 우선" in prompt and "contextFit" not in prompt
    ctx = evaluator.build_object_judgment_prompt(ScenePayload.model_validate(zone_payload(0.9)), frozenset(),
                                                 frozenset({"context-score"}))
    assert "위험 판단 원칙" not in ctx and "4. 맥락 적합도" in ctx


def test_server_filters_attract_for_high_risk_and_same_use_objects():
    from schemas import SceneObjectDto
    cup = ScenePayload.model_validate(zone_payload(0.9)).targetObject                  # 액체가 든 커피컵
    tumbler = SceneObjectDto.model_validate({"objectName": "T", "semantic": {"objectType": "Tumbler", "containsLiquid": True}})
    tray = SceneObjectDto.model_validate({"objectName": "P", "semantic": {"objectType": "Plate"}})
    assert evaluator.effective_context_fit(fjudge("P", "attract_reach", "high", "large"), tray, cup) == "neutral"   # 위험 높음
    assert evaluator.effective_context_fit(fjudge("T", "attract_reach", "low", "none"), tumbler, cup) == "neutral"  # 같은 용도
    assert evaluator.effective_context_fit(fjudge("P", "attract_close", "medium", "medium"), tray, cup) == "attract_close"
    assert evaluator.effective_context_fit(fjudge("T", "avoid", "high", "large"), tumbler, cup) == "avoid"          # 피함은 그대로


def test_partial_hint_names_context_when_safety_is_fine():
    scene = ScenePayload.model_validate(zone_payload(0.9))
    chosen = {"inside": True, "total": 80.0, "safety": 97.0, "context": 25.0}
    assert "함께 쓰는 물건과 컵 사이의 거리" in evaluator.player_reasoning(chosen, 2, 0, [], {}, scene)
    chosen.update(safety=70.0)
    assert "신경 쓰이는 물건" in evaluator.player_reasoning(chosen, 2, 0, [], {}, scene)


def test_context_partial_hint_names_the_cause_and_the_object_on_repeat():
    from types import SimpleNamespace as NS
    judgments = {"Phone": NS(displayName="휴대폰"), "Laptop": NS(displayName="노트북")}
    attract = {"inside": True, "total": 80.0, "safety": 97.0, "context": 30.0,
               "contextDetails": [("Phone", 1.4, 0.3, "attract_reach")]}
    avoid = {"inside": True, "total": 80.0, "safety": 97.0, "context": 20.0,
             "contextDetails": [("Phone", 0.9, 1.0, "attract_reach"), ("Laptop", 0.1, 0.2, "avoid")]}
    first = evaluator.context_partial_hint(attract, judgments, 1)
    assert "너무 멀어요" in first and "휴대폰" not in first                  # 처음에는 방향만
    again = evaluator.context_partial_hint(attract, judgments, 2, frozenset({"Phone"}))
    assert "휴대폰을" in again and "0.8 m" in again                          # 다시: 이름, 정책 물건이면 정책 거리 바로 바깥
    assert "떨어뜨려" in evaluator.context_partial_hint(avoid, judgments, 1)   # 피함 물건이 점수를 정하면 떨어뜨리라고
    assert "노트북을" in evaluator.context_partial_hint(avoid, judgments, 2)
    assert evaluator.context_partial_hint({"context": 20.0}, judgments, 1) == evaluator.CONTEXT_PARTIAL_HINT


def test_context_hint_does_not_ask_to_move_fixed_objects_and_gives_the_reason():
    from types import SimpleNamespace as NS
    scene = ScenePayload.model_validate({
        "meta": {"spatialContext": "Office"},
        "objects": [{"objectName": "Laptop_02", "semantic": {"objectType": "Laptop"}},                 # 고정 물건
                    {"objectName": "Book_01(Clone)", "semantic": {"objectType": "Book"}, "playerPlaced": True}]})
    judgments = {"Laptop_02": NS(displayName="노트북", contextBasis="업무 중 노트북 옆에서 커피를 마십니다."),
                 "Book_01(Clone)": NS(displayName="책", contextBasis="업무와 관계없는 책입니다.")}
    far = {"contextDetails": [("Laptop_02", 1.4, 0.3, "attract_close")]}
    hint = evaluator.context_partial_hint(far, judgments, 2, frozenset({"Laptop_02"}), scene)
    assert "옮길 수 없으니" in hint and "노트북을 옮겨" not in hint and "업무 중" in hint
    assert "AI의 판단: 업무 중 노트북 옆에서 커피를 마십니다" in hint
    near_book = {"contextDetails": [("Laptop_02", 0.9, 1.0, "attract_close"), ("Book_01(Clone)", 0.1, 0.2, "avoid")]}
    hint = evaluator.context_partial_hint(near_book, judgments, 2, frozenset({"Laptop_02"}), scene)
    assert "책을 컵 자리에서 조금 더 떨어뜨려" in hint and "업무와 관계없는 책입니다" in hint
    assert evaluator.failure_hint(3, ["Laptop_02"], judgments, scene) == evaluator.failure_hint(1, [], judgments, scene)


def test_register_partial_counts_repeats_on_the_same_stage():
    evaluator.reset_hint_state()
    evaluator.register_attempt(3, True)
    assert evaluator.register_partial(3, True) == 1
    evaluator.register_attempt(3, True)
    assert evaluator.register_partial(3, True) == 2
    evaluator.register_attempt(3, True)
    assert evaluator.register_partial(3, False) == 0                        # 3★면 처음부터
    evaluator.register_attempt(4, True)
    assert evaluator.register_partial(4, True) == 1                         # 스테이지가 바뀌면 처음부터


# ---------------- 안전 우선 (safety-first, 이 브랜치 기본) ----------------
def sjudge(name, fit="attract_reach", risk_level="high", clearance="large", hazard="electrical", display="스마트폰"):
    from schemas import ObjectContextFitJudgment
    return ObjectContextFitJudgment(objectName=name, displayName=display, isElectronic=hazard == "electrical", basis="b",
                                    hazardType=hazard, risk=risk_level, requiredClearance=clearance, workArea="none",
                                    contextBasis="업무 중 함께 씁니다.", contextFit=fit)


def test_policy_objects_come_from_the_server_table_not_llm_hazard():
    payload = zone_payload(0.9)
    scene = ScenePayload.model_validate(payload)
    assert evaluator.policy_objects(scene) == frozenset({"Phone_01(Clone)"})          # Plant, Table은 일반 물체
    assert evaluator.policy_class(scene.objects[0], scene.targetObject) == "액체 노출 취약 전자기기"
    payload["targetObject"]["semantic"]["containsLiquid"] = False                     # 빈 컵: 액체 노출 위험 없음
    assert evaluator.policy_objects(ScenePayload.model_validate(payload)) == frozenset()


def test_region_tiers_follow_policy_distance():
    r = ScenePayload.model_validate(zone_payload(0.9)).regions[0]
    policy = frozenset({"Phone_01(Clone)"})
    assert evaluator.region_tier(r, policy, 1.0)[0] == "RISKY"           # 0.9 < 1.0
    assert evaluator.region_tier(r, policy, 0.8)[0] == "ALLOWED"
    assert evaluator.region_tier(r, policy, 2.0)[0] == "FORBIDDEN"       # 0.9 < 1.0 (= 2.0 x 0.5)
    assert evaluator.region_tier(r, frozenset(), 1.0) == ("ALLOWED", [])


def test_safety_first_selects_only_allowed_and_context_starts_beyond_d(monkeypatch):
    monkeypatch.delenv("PLACEMENT_SAFETY_DISTANCE", raising=False)                     # 기본 D = 0.8 m
    scene = ScenePayload.model_validate(zone_payload(0.7, phone_distance_far=1.0))
    variant = frozenset({"safety-first"})
    judgments = {"Phone_01(Clone)": sjudge("Phone_01(Clone)", hazard="breakage", risk_level="low", clearance="none")}
    scored = evaluator.score_regions_by_judgment(scene, judgments, variant=variant)
    by = {sc["id"]: sc for sc in scored}
    assert by["Table_01.R0"]["tier"] == "RISKY" and by["Table_01.R0"]["excluded"]   # LLM이 파손·낮음으로 봐도 정책 적용
    assert by["Table_01.R1"]["tier"] == "ALLOWED" and not by["Table_01.R1"]["excluded"]
    assert scored[0]["id"] == "Table_01.R1"                                # 구역 밖이라도 허용 후보만
    assert by["Table_01.R1"]["safety"] == 100.0                            # 정책 물건은 부드러운 안전 감점에서 빠진다
    assert by["Table_01.R1"]["context"] == pytest.approx(100.0)            # 간격 0.92: D 너머 손 닿는 범위 (0.72~1.07)
    judgments = {"Phone_01(Clone)": sjudge("Phone_01(Clone)", fit="avoid")}
    by = {sc["id"]: sc for sc in evaluator.score_regions_by_judgment(scene, judgments, variant=variant)}
    assert by["Table_01.R1"]["context"] == pytest.approx(66.7, abs=0.1)    # 피함: D 바깥에서부터 0.3 m: (0.92 - 0.72) / 0.3
    judgments = {"Phone_01(Clone)": sjudge("Phone_01(Clone)", fit="attract_close")}
    by = {sc["id"]: sc for sc in evaluator.score_regions_by_judgment(scene, judgments, variant=variant)}
    assert by["Table_01.R1"]["context"] == pytest.approx(100.0)            # 정책 물건의 바로 옆 끌림도 D 너머 손 닿는 범위


def test_safety_first_returns_no_safe_placement_when_nothing_allowed(monkeypatch, tmp_path):
    from schemas import LLMContextFitOnly, ObjectContextFitOnly, ObjectContextJudgment
    evaluator.reset_hint_state()
    risk = ObjectContextJudgment(objectName="Phone_01(Clone)", displayName="스마트폰", isElectronic=True, basis="b",
                                 hazardType="breakage", risk="medium", requiredClearance="medium", workArea="none")
    response = LLMContextJudgment(targetJudgment=TargetEdgeJudgment(basis="b", edgeSensitivity="low"), objectJudgments=[risk])
    calls = []

    async def fake_request(system_prompt, user_prompt):
        assert "4. 위험 판단 원칙" in system_prompt and "contextFit" not in system_prompt
        calls.append("risk")
        return response

    async def fake_context(system_prompt, user_prompt):
        assert "안전은 이미 해결되어 있습니다" in system_prompt and '"objectType":"Phone"' in user_prompt
        calls.append("context")
        return LLMContextFitOnly(objectJudgments=[ObjectContextFitOnly(objectName="Phone_01(Clone)", contextBasis="c",
                                                                       contextFit="attract_reach")])
    monkeypatch.setattr(evaluator, "request_llm_evaluation", fake_request)
    monkeypatch.setattr(evaluator, "request_context_fit_evaluation", fake_context)
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "safety-first")
    monkeypatch.setenv("PLACEMENT_JUDGMENT_CACHE", "0")
    log = tmp_path / "s.jsonl"
    monkeypatch.setenv("PLACEMENT_LOG_FILE", str(log))
    monkeypatch.delenv("PLACEMENT_SAFETY_DISTANCE", raising=False)
    progress = []

    async def on_progress(stage):
        progress.append(stage)
    token = evaluator.PROGRESS_CALLBACK.set(on_progress)          # main.py가 WebSocket으로 보내는 진행 알림
    try:
        result = asyncio.run(evaluator.evaluate_puzzle_stage_with_llm(zone_payload(0.7, phone_distance_far=0.6)))
    finally:
        evaluator.PROGRESS_CALLBACK.reset(token)
    assert progress[0] == "start" and sorted(progress[1:]) == ["context", "risk", "work"]
    assert result["noSafePlacement"] is True and result["stars"] == 0 and result["selectedRegionId"] == ""
    assert "0.8 m 이상 떨어진 자리" in result["reasoning"] and "스마트폰" in result["reasoning"]
    rec = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
    assert rec["safetyFirst"]["noSafePlacement"] and rec["safetyFirst"]["allowed"] == 0
    # 기록도 Unity 응답과 같게 선택 없음 (제외된 1위 후보는 참고로만)
    assert rec["selectedRegionId"] == "" and rec["isTargetReached"] is False and rec["totalScore"] == 0.0
    assert rec["safetyFirst"]["points"] is None and rec["bestExcluded"]["regionId"].startswith("Table_01.R")
    assert rec["safetyFirst"]["policyObjects"] == ["Phone_01(Clone)"]                # LLM은 파손으로 봤지만 정책 표로 적용
    assert sorted(set(calls)) == ["context", "risk"] and calls.count("context") == evaluator.judgment_votes()
    # 'AI 판단 보기' 오버레이: 정책 물건과 정책 거리, 모든 후보가 제외 단계이고 선택된 후보는 없다
    ov = result["overlay"]
    assert ov["policyDistance"] == 0.8 and [o["objectName"] for o in ov["objects"] if o["policy"]] == ["Phone_01(Clone)"]
    assert ov["candidates"] and all(c["tier"] in ("RISKY", "FORBIDDEN") and not c["selected"] for c in ov["candidates"])
    assert rec["contextVotes"]["Phone_01(Clone)"] == ["attract_reach"] * evaluator.judgment_votes()
    assert [j["contextFit"] for j in rec["objectJudgments"]] == ["attract_reach"]

    monkeypatch.setenv("PLACEMENT_SAFETY_DISTANCE", "0.6")                # 기준을 낮추면 구역 안 자리가 허용
    result = asyncio.run(evaluator.evaluate_puzzle_stage_with_llm(zone_payload(0.7, phone_distance_far=0.6)))
    assert "noSafePlacement" not in result and result["selectedRegionId"] == "Table_01.R0"


def test_safety_first_treats_same_use_liquid_container_attract_as_neutral():
    payload = zone_payload(1.5, phone_distance_far=1.5)
    payload["objects"].append({"objectName": "Tumbler_01", "semantic": {"objectType": "Tumbler", "containsLiquid": True},
                               "sizeMeters": {"x": 0.08, "y": 0.2, "z": 0.08}})
    for r, d in zip(payload["regions"], (1.2, 0.2)):           # R0(구역 안): 텀블러에서 멂, R1: 텀블러 바로 옆
        r["distancesToObjects"].append({"objectName": "Tumbler_01", "distance": d})
    scene = ScenePayload.model_validate(payload)
    tumbler = next(o for o in scene.objects if o.objectName == "Tumbler_01")
    assert evaluator.same_use_container(tumbler, scene.targetObject)                       # 둘 다 음료 용기, 액체 있음
    j = sjudge("Tumbler_01", fit="attract_close", hazard="spill", risk_level="low", clearance="none", display="텀블러")
    assert evaluator.applied_context_fit(j, tumbler, scene.targetObject) == "neutral"
    avoid = sjudge("Tumbler_01", fit="avoid", hazard="spill", risk_level="low", clearance="none")
    assert evaluator.applied_context_fit(avoid, tumbler, scene.targetObject) == "avoid"    # 피함은 그대로
    scored = evaluator.score_regions_by_judgment(scene, {"Tumbler_01": j}, variant=frozenset({"safety-first"}))
    assert scored[0]["id"] == "Table_01.R0" and scored[0]["context"] == 100.0             # 텀블러 쪽으로 끌리지 않는다
    payload["objects"][-1]["semantic"]["containsLiquid"] = False                          # 빈 텀블러는 분류 표 대상 아님
    empty = ScenePayload.model_validate(payload)
    assert not evaluator.same_use_container(empty.objects[-1], empty.targetObject)
    assert evaluator.policy_objects(scene) == frozenset({"Phone_01(Clone)"})              # 텀블러는 정책 물건이 아님


def test_additive_score_sums_item_points_within_allowed_candidates():
    from schemas import TargetEdgeJudgment as Edge
    scene = ScenePayload.model_validate(zone_payload(1.0, phone_distance_far=1.5, plant=0.3))
    judgments = {"Phone_01(Clone)": sjudge("Phone_01(Clone)", fit="neutral"),
                 "Plant_01(Clone)": sjudge("Plant_01(Clone)", fit="neutral", hazard="breakage", risk_level="medium",
                                           clearance="medium", display="화분")}
    variant = frozenset({"safety-first", "additive-score"})
    by = {sc["id"]: sc for sc in evaluator.score_regions_by_judgment(scene, judgments, Edge(basis="b", edgeSensitivity="low"),
                                                                     variant)}
    r0 = by["Table_01.R0"]
    assert r0["tier"] == "ALLOWED"                                     # 스마트폰 1.0 m >= 0.8 m
    pts = r0["points"]
    assert pts["distance"] == pytest.approx(20.0)                     # 화분(정책 아님, 중간) 1 - 2/3 x (1 - 0.3/0.6) -> 30 x 2/3
    assert pts["edge"] == 10.0 and pts["context"] == 20.0 and pts["work"] == 10.0
    assert r0["total"] == pytest.approx(sum(pts.values()))
    assert r0["safety"] == pytest.approx(100.0 * (20.0 + 10.0 + 10.0) / 50.0)
    assert "점수 쌓기" in evaluator.describe_selection_rule(variant)


def test_additive_distance_weights_risk_absolutely(monkeypatch):
    scene = ScenePayload.model_validate(zone_payload(1.0, phone_distance_far=1.5, plant=0.0))   # 화분 바로 옆
    variant = frozenset({"safety-first", "additive-score"})

    def distance_points(risk):
        j = {"Plant_01(Clone)": sjudge("Plant_01(Clone)", fit="neutral", hazard="breakage", risk_level=risk, clearance="medium")}
        return {sc["id"]: sc for sc in evaluator.score_regions_by_judgment(scene, j, None, variant)}["Table_01.R0"]["points"]["distance"]
    assert distance_points("low") == pytest.approx(20.0) and distance_points("high") == 0.0   # 기본: 위험 낮음은 1/3만 깎임
    monkeypatch.setenv("PLACEMENT_ADDITIVE_DISTANCE", "relative")                            # 상대 가중: 혼자면 위험과 무관
    assert distance_points("low") == 0.0 and distance_points("high") == 0.0


def test_additive_result_sends_score_breakdown(monkeypatch, tmp_path):
    from schemas import LLMContextFitOnly, ObjectContextFitOnly, ObjectContextJudgment
    evaluator.reset_hint_state()
    risk = ObjectContextJudgment(objectName="Phone_01(Clone)", displayName="스마트폰", isElectronic=True, basis="b",
                                 hazardType="electrical", risk="high", requiredClearance="large", workArea="none")

    async def fake_request(system_prompt, user_prompt):
        return LLMContextJudgment(targetJudgment=TargetEdgeJudgment(basis="b", edgeSensitivity="low"), objectJudgments=[risk])

    async def fake_context(system_prompt, user_prompt):
        return LLMContextFitOnly(objectJudgments=[ObjectContextFitOnly(objectName="Phone_01(Clone)", contextBasis="c",
                                                                       contextFit="neutral")])
    monkeypatch.setattr(evaluator, "request_llm_evaluation", fake_request)
    monkeypatch.setattr(evaluator, "request_context_fit_evaluation", fake_context)
    monkeypatch.setenv("PLACEMENT_JUDGMENT_CACHE", "0")
    monkeypatch.setenv("PLACEMENT_LOG_FILE", str(tmp_path / "a.jsonl"))
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "safety-first,additive-score")
    result = asyncio.run(evaluator.evaluate_puzzle_stage_with_llm(zone_payload(1.0, phone_distance_far=1.5)))
    items = result["scoreBreakdown"]
    assert [i["key"] for i in items] == ["proximity", "distance", "work", "edge", "context"]
    assert [i["max"] for i in items] == [30.0, 30.0, 10.0, 10.0, 20.0]
    assert sum(i["points"] for i in items) == pytest.approx(result["totalScore"], abs=0.3)
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "safety-first")                  # 곱해서 깎는 방식은 보내지 않음
    assert "scoreBreakdown" not in asyncio.run(evaluator.evaluate_puzzle_stage_with_llm(zone_payload(1.0, phone_distance_far=1.5)))


def test_risk_no_context_splits_activity_out_of_the_risk_call(monkeypatch, tmp_path):
    from schemas import LLMContextFitWork, ObjectContextFitWork, ObjectContextJudgment
    evaluator.reset_hint_state()
    risk = ObjectContextJudgment(objectName="Phone_01(Clone)", displayName="스마트폰", isElectronic=True, basis="b",
                                 hazardType="electrical", risk="high", requiredClearance="large", workArea="none")
    seen = {}

    async def fake_request(system_prompt, user_prompt):
        seen["risk_user"] = user_prompt
        return LLMContextJudgment(targetJudgment=TargetEdgeJudgment(basis="b", edgeSensitivity="low"), objectJudgments=[risk])

    async def fake_context(system_prompt, user_prompt, response_format=None):
        seen["context_user"], seen["format"] = user_prompt, response_format
        return LLMContextFitWork(objectJudgments=[ObjectContextFitWork(objectName="Phone_01(Clone)", contextBasis="c",
                                                                       contextFit="neutral", workArea="large")])
    monkeypatch.setattr(evaluator, "request_llm_evaluation", fake_request)
    monkeypatch.setattr(evaluator, "request_context_fit_evaluation", fake_context)
    monkeypatch.setenv("PLACEMENT_JUDGMENT_CACHE", "0")
    log = tmp_path / "r.jsonl"
    monkeypatch.setenv("PLACEMENT_LOG_FILE", str(log))
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "safety-first,additive-score,risk-no-context")
    asyncio.run(evaluator.evaluate_puzzle_stage_with_llm(zone_payload(1.0, phone_distance_far=1.5)))
    assert "spatialContext" not in seen["risk_user"] and "spatialContext" in seen["context_user"]   # 활동 문장은 맥락 판단에만
    assert seen["format"] is LLMContextFitWork
    rec = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
    assert rec["objectJudgments"][0]["workArea"] == "large"                        # 작업 공간은 맥락 판단에서
    assert "작업 공간(workArea)도" in evaluator.build_context_fit_prompt(frozenset({"safety-first", "risk-no-context"}))


def test_work_separate_asks_work_area_in_a_third_call(monkeypatch, tmp_path):
    from schemas import (LLMContextFitOnly, LLMWorkAreaOnly, ObjectContextFitOnly, ObjectContextJudgment,
                         ObjectWorkAreaOnly)
    evaluator.reset_hint_state()
    risk = ObjectContextJudgment(objectName="Phone_01(Clone)", displayName="스마트폰", isElectronic=True, basis="b",
                                 hazardType="electrical", risk="high", requiredClearance="large", workArea="none")
    formats = []

    async def fake_request(system_prompt, user_prompt):
        return LLMContextJudgment(targetJudgment=TargetEdgeJudgment(basis="b", edgeSensitivity="low"), objectJudgments=[risk])

    async def fake_context(system_prompt, user_prompt, response_format=LLMContextFitOnly):
        formats.append(response_format)
        if response_format is LLMWorkAreaOnly:
            return LLMWorkAreaOnly(objectJudgments=[ObjectWorkAreaOnly(objectName="Phone_01(Clone)", workBasis="w", workArea="small")])
        assert "작업 공간(workArea)도" not in system_prompt                         # 맥락 판단 호출은 맥락만
        return LLMContextFitOnly(objectJudgments=[ObjectContextFitOnly(objectName="Phone_01(Clone)", contextBasis="c",
                                                                       contextFit="neutral")])
    monkeypatch.setattr(evaluator, "request_llm_evaluation", fake_request)
    monkeypatch.setattr(evaluator, "request_context_fit_evaluation", fake_context)
    monkeypatch.setenv("PLACEMENT_JUDGMENT_CACHE", "0")
    monkeypatch.setenv("PLACEMENT_CONTEXT_VOTES", "5")
    log = tmp_path / "w.jsonl"
    monkeypatch.setenv("PLACEMENT_LOG_FILE", str(log))
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "safety-first,additive-score,risk-no-context,work-separate")
    asyncio.run(evaluator.evaluate_puzzle_stage_with_llm(zone_payload(1.0, phone_distance_far=1.5)))
    assert formats.count(LLMWorkAreaOnly) == 5 and formats.count(LLMContextFitOnly) == 5      # 맥락·작업 공간 각 5회
    rec = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
    assert rec["objectJudgments"][0]["workArea"] == "small" and rec["workVotes"]["Phone_01(Clone)"] == ["small"] * 5


def test_fallback_applies_policy_filter_under_safety_first(monkeypatch):
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "safety-first,additive-score")
    monkeypatch.delenv("PLACEMENT_SAFETY_DISTANCE", raising=False)
    near = zone_payload(0.7, phone_distance_far=1.0)                     # 구역 안 R0은 스마트폰 0.7 m (< 0.8 m)
    result = main.evaluate_puzzle_stage(near, ScenePayload.model_validate(near))
    assert result["selectedRegionId"] == "Table_01.R1" and "noSafePlacement" not in result
    none_safe = zone_payload(0.7, phone_distance_far=0.6)                # 모든 후보가 0.8 m 안
    result = main.evaluate_puzzle_stage(none_safe, ScenePayload.model_validate(none_safe))
    assert result["noSafePlacement"] is True and result["selectedRegionId"] == "" and result["stars"] == 0
    monkeypatch.setenv("PLACEMENT_PROMPT_VARIANT", "multi-factor")                  # 안전 우선이 아니면 이전 대체 평가 그대로
    assert main.evaluate_puzzle_stage(none_safe, ScenePayload.model_validate(none_safe))["selectedRegionId"] != ""
