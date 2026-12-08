"""
규칙 기반 폴백 평가의 서버 내부 처리 시간 측정 (비기능 요구사항: 0.1초 이내, LLM 예외가 나기까지의 대기 시간 제외).

LLM은 호출하지 않는다. main.evaluate_puzzle_stage()만 반복 실행해 시간을 잰다.
  - 실험 기록(PLACEMENT_LOG_SCENE=1로 기록한 JSONL)을 주면 기록된 실제 장면들로 측정한다.
  - 주지 않으면 합성 장면(Region 40개 × 주변 물건 8개)으로 측정한다.

실행: python tools/measure_fallback.py [experiment_logs/run_multi.jsonl] [--repeat 200] [--limit 0.1]
"""
import argparse
import json
import os
import statistics
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("OPENAI_API_KEY", "measure-fallback-dummy-key")   # evaluator가 import 시 클라이언트를 만든다 (호출 없음)

try:
    import main
except ModuleNotFoundError as e:
    sys.exit(f"모듈을 찾을 수 없습니다 ({e.name}). 가상환경을 켠 뒤 실행하세요: .venv\\Scripts\\activate")


def synthetic_scene(regions=40, objects=8):
    names = [f"Laptop_{i:02d}(Clone)" if i % 2 == 0 else f"Book_{i:02d}(Clone)" for i in range(objects)]
    return {
        "stageId": 0,
        "targetZone": {"centerX": 0.62, "centerZ": 0.03, "sizeX": 0.4, "sizeZ": 0.4},
        "meta": {"spatialContext": "Dining", "activityContext": "Eating Meal"},
        "regions": [{
            "regionId": f"Table_01.R{r}", "supportType": "Table",
            "centroid": {"x": -0.9 + 0.045 * r, "y": 0.75, "z": 0.3 * ((r % 5) - 2)},
            "physicalProperties": {"isFlat": True, "isDeformable": False},
            "distancesToObjects": [{"objectName": n, "distance": 0.1 + 0.07 * ((r + k) % 13)} for k, n in enumerate(names)],
        } for r in range(regions)],
    }


def load_logged_scenes(path):
    scenes = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if row.get("scene") and not row.get("replay"):
                scenes.append(row["scene"])
    return scenes


def main_cli():
    parser = argparse.ArgumentParser(description="규칙 기반 폴백 처리 시간 측정")
    parser.add_argument("log", nargs="?", help="장면 데이터가 든 실험 기록(JSONL). 없으면 합성 장면")
    parser.add_argument("--repeat", type=int, default=200, help="장면마다 반복 횟수 (기본 200)")
    parser.add_argument("--limit", type=float, default=0.1, help="기준 (초, 기본 0.1)")
    args = parser.parse_args()

    scenes = load_logged_scenes(args.log) if args.log else [synthetic_scene()]
    if not scenes:
        sys.exit("기록에 장면 데이터가 없습니다. PLACEMENT_LOG_SCENE=1로 기록한 파일을 지정하거나, 인자 없이 합성 장면으로 측정하세요.")

    times = []
    for data in scenes:
        scene = main.parse_scene_payload(data)
        main.evaluate_puzzle_stage(dict(data), scene)        # 첫 실행(캐시·임포트 영향)은 제외
        for _ in range(args.repeat):
            started = time.perf_counter()
            main.evaluate_puzzle_stage(dict(data), scene)
            times.append(time.perf_counter() - started)

    times.sort()
    p95 = times[int(0.95 * (len(times) - 1))]
    over = sum(1 for t in times if t > args.limit)
    source = f"기록된 장면 {len(scenes)}개" if args.log else "합성 장면 1개 (Region 40 × 물건 8)"
    print(f"규칙 기반 폴백 처리 시간 · {source} × {args.repeat}회 = {len(times)}회")
    print(f"평균 {statistics.mean(times) * 1000:.3f} ms · 중앙값 {statistics.median(times) * 1000:.3f} ms · "
          f"95% {p95 * 1000:.3f} ms · 최대 {times[-1] * 1000:.3f} ms")
    print(f"기준 {args.limit * 1000:.0f} ms 초과: {over}/{len(times)}  →  {'만족' if over == 0 else '불만족'}")


if __name__ == "__main__":
    main_cli()
