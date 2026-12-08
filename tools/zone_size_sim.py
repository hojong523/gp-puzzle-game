"""
tools/zone_size_sim.py
- 쌍 스테이지(11 식사 / 12 공부)의 목표 구역 크기를 바꿨을 때 맥락이 결과를 얼마나 바꾸는지 보는 **시뮬레이션**이다.
  게임의 StageData는 바꾸지 않는다.
- LLM을 다시 부르지 않는다. LLM 판단에는 물건 위치가 들어가지 않으므로(같은 물건 구성이면 판단 캐시도 같은 판단을 쓴다),
  Unity 플레이 기록에 남은 스테이지 11·12의 판단을 그대로 쓰고, 무작위 배치마다 서버 규칙(V3 기본)만 다시 적용한다.
- 배치: 노트·책·노트북을 테이블 위에 무작위로 놓는다 (게임 규칙과 같게: 테이블 안, 서로 겹치지 않음, 목표 구역과 겹치지 않음).
  Region 대표점은 pair_scenes.py의 Unity 근사(0.4 m 격자)를 쓴다. 같은 배치를 11과 12에 똑같이 쓴다.

사용: python tools/zone_size_sim.py experiment_logs/unity_v3.jsonl [--n 2000] [--seed 7]
"""
import argparse
import json
import math
import os
import random
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.environ.setdefault("OPENAI_API_KEY", "offline")   # LLM을 부르지 않는다 (클라이언트 생성용)

import evaluator  # noqa: E402
from pair_scenes import TABLE_X, TABLE_Z, footprint, regions  # noqa: E402
from rescore_safety import judgments_of  # noqa: E402
from schemas import ScenePayload  # noqa: E402

VARIANT = evaluator.DEFAULT_PROMPT_VARIANTS
# 이름: (중심 x, z, 크기 x, z). 격자 대표점 x = 0.74, 0.34, ..., z = -0.39, 0.01, 0.41 (pair_scenes.py)
ZONES = {
    "현재 0.4x0.4": (0.74, 0.01, 0.4, 0.4),
    "가로 0.8x0.4": (0.54, 0.01, 0.8, 0.4),
    "세로 0.4x0.8": (0.74, -0.19, 0.4, 0.8),
    "넓게 0.8x0.8": (0.54, -0.19, 0.8, 0.8),
}


def stage_record(rows, stage):
    for r in rows:
        if r.get("stageId") == stage and r.get("objectJudgments") and r.get("scene"):
            return r
    raise SystemExit(f"스테이지 {stage} 기록이 없습니다.")


def overlaps(a, b, margin=0.0):
    return not (a[1] + margin <= b[0] or b[1] + margin <= a[0] or a[3] + margin <= b[2] or b[3] + margin <= a[2])


def random_layout(rng, objects, zone_rect):
    """게임 규칙과 같은 무작위 배치 (테이블 안, 물건끼리·목표 구역과 겹치지 않음). 실패하면 None."""
    placed, rects = [], []
    for o in objects:
        for _ in range(200):
            yaw = rng.choice((0.0, 90.0))
            x, z = rng.uniform(-TABLE_X, TABLE_X), rng.uniform(-TABLE_Z, TABLE_Z)
            rect = footprint(o["sizeMeters"], x, z, yaw)
            if rect[0] < -TABLE_X or rect[1] > TABLE_X or rect[2] < -TABLE_Z or rect[3] > TABLE_Z:
                continue
            if overlaps(rect, zone_rect) or any(overlaps(rect, q) for q in rects):
                continue
            placed.append({**o, "position": {"x": x, "y": 0.07, "z": z}, "yawDegrees": yaw})
            rects.append(rect)
            break
        else:
            return None
    return placed


def scene_of(base, placed, zone, record):
    cx, cz, sx, sz = zone
    table = [o for o in base["objects"] if o["semantic"]["objectType"] == "Table"]
    return ScenePayload.model_validate({
        **base, "meta": record["scene"]["meta"],
        "targetZone": {"centerX": cx, "centerZ": cz, "sizeX": sx, "sizeZ": sz},
        "objects": placed + table, "regions": regions(placed)})


def evaluate(scene, judgments, target):
    scored = evaluator.score_regions_by_judgment(scene, judgments, target, VARIANT)
    c = scored[0]
    inside_ids = [s["id"] for s in scored if s["inside"] and not s["excluded"]]
    if c["excluded"]:
        return {"id": "", "inside": False, "stars": 0, "total": 0.0, "noSafe": True, "insideAllowed": inside_ids, "point": None}
    stars = evaluator._baseline_stars(c["inside"], c["total"]) if c["inside"] else 0
    region = next(r for r in scene.regions if r.regionId == c["id"])
    return {"id": c["id"], "inside": c["inside"], "stars": stars, "total": c["total"], "noSafe": False,
            "insideAllowed": inside_ids, "point": (region.centroid.x, region.centroid.z)}


def nearest_paper(point, placed):
    papers = [o for o in placed if o["semantic"]["objectType"] in ("OpenNotebook", "Book")]
    return min(math.hypot(point[0] - o["position"]["x"], point[1] - o["position"]["z"]) for o in papers)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("log")
    parser.add_argument("--n", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--out", help="배치별 결과 JSONL")
    args = parser.parse_args()

    rows = [json.loads(line) for line in open(args.log, encoding="utf-8")]
    rec11, rec12 = stage_record(rows, 11), stage_record(rows, 12)
    j11, t11 = judgments_of(rec11)
    j12, t12 = judgments_of(rec12)
    base = rec11["scene"]
    objects = [o for o in base["objects"] if o["semantic"]["objectType"] != "Table"]
    assert sorted(o["objectName"] for o in objects) == sorted(j11) == sorted(j12), "11과 12의 물건 구성이 다릅니다"

    # 확인: 기록된 실제 장면을 같은 규칙으로 다시 계산하면 기록과 같은 선택이 나와야 한다
    for rec, j, t in ((rec11, j11, t11), (rec12, j12, t12)):
        res = evaluate(ScenePayload.model_validate(rec["scene"]), j, t)
        print(f"[확인] 스테이지 {rec['stageId']} 기록 {rec['selectedRegionId']} {rec['totalScore']} -> 재계산 {res['id']} {res['total']}")
    print("판단 11:", {k: v.contextFit for k, v in j11.items()})
    print("판단 12:", {k: v.contextFit for k, v in j12.items()})

    out = open(args.out, "w", encoding="utf-8") if args.out else None
    print(f"\n무작위 배치 {args.n}개 (구역마다 같은 seed {args.seed}, 게임 배치 규칙 적용)\n")
    header = ("구역", "구역 안 허용 후보(평균)", "자리 다름", "구역 안 두 자리 다름", "별 다름", "12가 종이에 더 가까움*",
              "3★ 11/12", "배치 불가 11/12")
    print(" | ".join(header))
    for name, zone in ZONES.items():
        cx, cz, sx, sz = zone
        zone_rect = (cx - sx / 2, cx + sx / 2, cz - sz / 2, cz + sz / 2)
        rng = random.Random(args.seed)
        c = Counter()
        inside_counts = []
        n = 0
        while n < args.n:
            placed = random_layout(rng, objects, zone_rect)
            if placed is None:
                continue
            n += 1
            r11 = evaluate(scene_of(base, placed, zone, rec11), j11, t11)
            r12 = evaluate(scene_of(base, placed, zone, rec12), j12, t12)
            inside_counts.append(len(r11["insideAllowed"]))
            diff = r11["id"] != r12["id"]
            c["diff"] += diff
            c["diffInside"] += diff and r11["inside"] and r12["inside"]
            c["stars"] += r11["stars"] != r12["stars"]
            if diff and r11["point"] and r12["point"]:
                c["diffBoth"] += 1
                c["closer12"] += nearest_paper(r12["point"], placed) < nearest_paper(r11["point"], placed)
            c["s11"] += r11["stars"] == 3
            c["s12"] += r12["stars"] == 3
            c["no11"] += r11["noSafe"]
            c["no12"] += r12["noSafe"]
            if out:
                out.write(json.dumps({"zone": name, "layout": [(o["objectName"], round(o["position"]["x"], 3),
                                      round(o["position"]["z"], 3), o["yawDegrees"]) for o in placed],
                                      "s11": r11, "s12": r12}, ensure_ascii=False) + "\n")
        pct = lambda k: f"{100 * c[k] / n:.1f}%"
        closer = f"{c['closer12']}/{c['diffBoth']}" if c["diffBoth"] else "-"
        print(f"{name} | {sum(inside_counts) / n:.2f} | {pct('diff')} | {pct('diffInside')} | {pct('stars')} | {closer} | "
              f"{pct('s11')} / {pct('s12')} | {pct('no11')} / {pct('no12')}")
    print("\n* 자리가 다른 배치 중, 12(공부)의 자리가 노트·책 중 가까운 것에 11(식사)보다 더 가까운 비율")
    if out:
        out.close()


if __name__ == "__main__":
    main()
