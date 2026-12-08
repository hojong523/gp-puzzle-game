"""
main.py
- FastAPI 앱 및 /ws/placement WebSocket 엔드포인트
- Unity ScenePayload(SpatialContext + ObjectSemantic[] + Region[]) 검증 후 LLM 평가 우선 호출,
  예외 발생 시 규칙 기반 폴백(evaluate_puzzle_stage)으로 라우팅
"""
import json
import math
import time

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from evaluator import (
    LAST_LLM_STATS,
    PROGRESS_CALLBACK,
    build_semantic_index,
    describe_ablation,
    describe_prompt_variant,
    describe_response_schema,
    describe_llm_settings,
    experiment_log_path,
    evaluate_puzzle_stage_with_llm,
    get_region_centroid,
    is_electronic_object,
    is_inside_target_zone,
    parse_scene_payload,
    parse_target_zone,
    prompt_fingerprint,
    log_scene_enabled,
    reset_hint_state,
    describe_judgment_cache,
    describe_judgment_votes,
    proximity_score,
    SCORE_WEIGHTS,
    describe_selection_rule,
    active_prompt_variants,
    policy_objects,
    safety_distance,
    safety_first_enabled,
)
from schemas import ScenePayload, StageEvaluationResult, StageMetrics, TargetZoneDto

app = FastAPI()


# -------------------------------------------------------------
# 비상용 규칙 기반 평가 함수 (Fallback)
# -------------------------------------------------------------
def evaluate_puzzle_stage(data: dict, scene: ScenePayload = None) -> dict:
    payload = data.get("payload", data)
    regions = payload.get("regions", [])
    target_zone = payload.get("targetZone", {})

    if not regions:
        return {"status": "fail", "reason": "No regions found"}

    target_cx, target_cz, target_sx, target_sz = parse_target_zone(target_zone)

    # ObjectSemantic.objectType 기반 전자기기 판정 (semantic 정보가 없는 객체는 기존 이름 기반 판정 사용)
    semantic_index = build_semantic_index(scene) if scene is not None else {}

    # 1) Region 선택: 전자기기와의 거리에 더 큰 가중치를 두어 선택 가중치 계산
    evaluated_regions = []
    for r in regions:
        distances = r.get("distancesToObjects", [])
        selection_weight = 50.0
        for obj in distances:
            d = float(obj.get("distance", 0.0))
            name = obj.get("objectName", "")
            if is_electronic_object(name, semantic_index):
                selection_weight += (d * 30.0)
            else:
                selection_weight += (d * 10.0)
        evaluated_regions.append((selection_weight, r))

    evaluated_regions.sort(key=lambda x: x[0], reverse=True)

    # 안전 우선(기본)이면 대체 평가에도 같은 정책 필터를 적용한다: 서버 온톨로지의 정책 물건에서
    # 정책 거리 D 안의 후보는 빼고, 남는 후보가 없으면 컵을 놓지 않는다 (LLM 판단 없이도 정해지는 규칙).
    policy = policy_objects(scene) if scene is not None and safety_first_enabled(active_prompt_variants()) else frozenset()
    if policy:
        distance = safety_distance()
        evaluated_regions = [(w, r) for w, r in evaluated_regions
                             if all(float(o.get("distance", 0.0)) >= distance
                                    for o in r.get("distancesToObjects", []) if o.get("objectName") in policy)]
        if not evaluated_regions:
            return fallback_no_safe_placement(distance)
    best_weight, selected_region = evaluated_regions[0]

    # 2) Coordinate Injection: 선택된 Region의 centroid 좌표 사용
    target_pos = get_region_centroid(selected_region)

    is_target_reached = is_inside_target_zone(target_pos, target_cx, target_cz, target_sx, target_sz)

    # 3) 점수 산출
    # 근접도: LLM 경로·진단과 같은 목표 구역 기준 근접도 점수
    center_score = proximity_score(target_pos, TargetZoneDto(centerX=target_cx, centerZ=target_cz,
                                                             sizeX=target_sx, sizeZ=target_sz))

    min_dist_to_obstacle = 999.0
    for obj in selected_region.get("distancesToObjects", []):
        d = float(obj.get("distance", 0.0))
        if d < min_dist_to_obstacle:
            min_dist_to_obstacle = d
    obstacle_safety_score = min(100.0, (min_dist_to_obstacle / 0.5) * 100.0) if min_dist_to_obstacle != 999.0 else 100.0

    weight_center, weight_safety = SCORE_WEIGHTS   # LLM 경로와 같은 총점 가중치
    total_score = round((center_score * weight_center) + (obstacle_safety_score * weight_safety), 1)

    stars = 0
    if is_target_reached:
        if total_score >= 85.0:
            stars = 3
        elif total_score >= 60.0:
            stars = 2
        else:
            stars = 1

    result = StageEvaluationResult(
        status="success",
        selectedRegionId=selected_region.get("regionId", ""),
        targetPlacementPos=target_pos,
        isTargetReached=is_target_reached,
        metrics=StageMetrics(
            centerProximityScore=round(center_score, 1),
            obstacleSafetyScore=round(obstacle_safety_score, 1),
        ),
        totalScore=total_score,
        stars=stars,
        reasoning="Fallback rule-based evaluation",
    )
    return result.model_dump()


def fallback_no_safe_placement(distance: float) -> dict:
    """대체 평가에서 허용 후보가 없을 때: 좌표를 주입하지 않고 배치 불가를 알린다 (LLM 경로의 noSafePlacement와 같은 형식)."""
    result = StageEvaluationResult(
        status="success", selectedRegionId="", targetPlacementPos={"x": 0.0, "y": 0.0, "z": 0.0}, isTargetReached=False,
        metrics=StageMetrics(centerProximityScore=0.0, obstacleSafetyScore=0.0), totalScore=0.0, stars=0,
        reasoning="\n".join([
            "• 목표 위치: AI가 컵을 놓을 안전한 자리를 찾지 못해 컵을 놓지 않았습니다.",
            f"• 힌트: 전자기기에서 {distance:g} m 이상 떨어진 자리가 목표 구역 근처에 있어야 해요.",
            "• 종합 판정: 안전한 자리가 없어 별점을 획득하지 못했습니다.",
        ]),
    ).model_dump()
    result["noSafePlacement"] = True
    return result


def describe_result(result: dict) -> str:
    """콘솔 출력용 요약. 실패 응답({"status": "fail", "reason": ...})에는 점수 필드가 없으므로 따로 처리한다."""
    if result.get("status") == "fail":
        return f"Failed: {result.get('reason', 'unknown')}"
    return f"Clear: {result.get('isTargetReached')}, Stars: {result.get('stars')}, Score: {result.get('totalScore')}"


def response_timing(server_seconds: float, fallback: bool) -> dict:
    """응답 지연 측정용 서버 처리 시간. Unity가 제출부터 컵 하강까지의 시간과 함께 기록한다(latency_results.csv).
    path: llm(LLM 호출) / cache(같은 물건 구성의 판단 재사용) / fallback(규칙 기반 폴백) / rule(판단할 물건 없음)"""
    stats = LAST_LLM_STATS
    if fallback:
        path = "fallback"
    elif stats.get("cached"):
        path = "cache"
    elif stats.get("seconds") is not None:
        path = "llm"
    else:
        path = "rule"
    return {
        "path": path,
        "serverSeconds": round(server_seconds, 4),
        "llmSeconds": float(stats.get("seconds") or 0.0) if path == "llm" else 0.0,
        "llmCalls": int(stats.get("calls") or (1 if path == "llm" else 0)),
    }


# -------------------------------------------------------------
# 웹소켓 엔드포인트 (LLM 우선 호출 + Fallback)
# -------------------------------------------------------------
@app.websocket("/ws/placement")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    print("[Server] Unity Client Connected.")
    reset_hint_state()      # 실패 힌트 단계와 물건별 판단 캐시는 Play(연결)마다 처음부터
    print(f"[Server] Prompt fingerprint: {prompt_fingerprint()}")
    print(f"[Server] LLM input condition: {describe_ablation()}")
    print(f"[Server] Prompt variant: {describe_prompt_variant()}")
    print(f"[Server] LLM response schema: {describe_response_schema()}")
    print(f"[Server] LLM settings: {describe_llm_settings()}")
    print(f"[Server] Selection rule: {describe_selection_rule()}")
    print(f"[Server] Judgment cache: {describe_judgment_cache()}")
    print(f"[Server] Judgment votes: {describe_judgment_votes()}")
    print(f"[Server] Experiment log: {experiment_log_path() or '꺼짐 (PLACEMENT_LOG_FILE 미설정)'}")
    if experiment_log_path():
        print(f"[Server] Scene in log: {'켜짐 (재평가 도구용 장면 데이터 포함)' if log_scene_enabled() else '꺼짐 (PLACEMENT_LOG_SCENE 미설정)'}")
    try:
        while True:
            raw_text = await websocket.receive_text()
            data = json.loads(raw_text)

            # 요청 payload 검증 (SpatialContext / ObjectSemantic[] / Region[])
            try:
                scene = parse_scene_payload(data)
            except ValidationError as e:
                print(f"[Server Warning] 잘못된 ScenePayload 형식: {e.error_count()}개 오류")
                await websocket.send_text(json.dumps({"status": "fail", "reason": "Invalid scene payload"}))
                continue

            # 1차 시도: OpenAI LLM 기반 평가
            started = time.perf_counter()
            fallback = False
            LAST_LLM_STATS.clear()

            async def send_progress(stage: str) -> None:
                # Unity 대기 문구: 세 판단(위험 / 맥락 / 작업 공간)이 끝날 때마다 알린다
                await websocket.send_text(json.dumps({"type": "progress", "payload": {"stage": stage, "message": ""}}))

            progress_token = PROGRESS_CALLBACK.set(send_progress)
            try:
                result = await evaluate_puzzle_stage_with_llm(data, scene)
                print(f"[Server (LLM)] Evaluated. {describe_result(result)}")
                if "reasoning" in result:
                    print(f" -> Reason: {result['reasoning']}")
            # 2차 시도: API 실패 시 기존 규칙 기반으로 자동 폴백
            except Exception as e:
                print(f"[Server Warning] LLM 평가 실패 ({e}). 규칙 기반 평가로 대체합니다.")
                fallback = True
                LAST_LLM_STATS.clear()      # 실패한 LLM 호출의 기록은 쓰지 않는다
                started_fallback = time.perf_counter()
                result = evaluate_puzzle_stage(data, scene)
                print(f"[Server (Fallback)] Evaluated in {(time.perf_counter() - started_fallback) * 1000:.1f} ms. {describe_result(result)}")
            finally:
                PROGRESS_CALLBACK.reset(progress_token)

            if result.get("status") != "fail":
                result["timing"] = response_timing(time.perf_counter() - started, fallback)
            await websocket.send_text(json.dumps(result))

    except WebSocketDisconnect:
        print("[Server] Unity Disconnected.")


if __name__ == "__main__":
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
