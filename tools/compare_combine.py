"""
tools/compare_combine.py
- 점수 합치는 방식 비교: 곱해서 깎는 방식(safety-first 기본) vs 점수 쌓기(additive-score).
- LLM 없이 비교한다. 스테이지 1~12의 물건으로 무작위 배치 장면을 만들고, 판단은 check_stages.py와 같은 가정을 쓴다
  (전자기기·액체 = 위험 높음/1.0 m, 그 외 = 위험 중간/0.6 m, 작업 공간·맥락 판단 가정, 컵의 가장자리 민감도 높음).
  같은 판단을 두 방식에 넣으므로, 차이는 합치는 방식에서만 나온다.
- 장면: 물건(고정 물건 포함)이 겹치지 않고 테이블 안에 놓인 배치. Region 대표점은 pair_scenes.py와 같은 0.4 m 격자 근사.
  실제 플레이 장면이 아니라 시뮬레이션 장면이다.
- 출력: 두 방식이 같은 자리를 고른 비율, 구역 안 선택 수, 별 분포, 선택이 갈린 장면의 항목별 차이.

사용: python tools/compare_combine.py [--scenes 40] [--seed 1]
"""
import argparse
import os
import random
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.environ.setdefault("OPENAI_API_KEY", "offline")   # LLM을 부르지 않는다 (클라이언트 생성용)

import evaluator  # noqa: E402
import check_stages as cs  # noqa: E402
from pair_scenes import regions  # noqa: E402
from schemas import ObjectContextFitJudgment, ScenePayload, TargetEdgeJudgment  # noqa: E402

MULT = frozenset({"safety-first"})
ADD = frozenset({"safety-first", "additive-score"})
TARGET = {"objectName": "CoffeeCup_01", "semantic": {"objectType": "CoffeeCup", "temperature": "Hot", "containsLiquid": True,
                                                    "isFragile": True, "material": "Ceramic"},
          "sizeMeters": {"x": 0.08, "y": 0.1, "z": 0.08}}
SUPPORT = {"supportName": "Table_01", "sizeMeters": {"x": 2.0, "y": 0.1, "z": 1.2}, "center": {"x": 0.0, "y": 0.0, "z": 0.0}}


def random_layout(stage, rng):
    """고정 물건 + 플레이어 물건을 겹치지 않게 놓는다 (목표 구역은 비움). 실패하면 None."""
    zx, zz = stage["zone"]
    rects = [(zx, zz, cs.ZONE, cs.ZONE)] + [(x, z, w, d) for _, x, z, w, d, _ in stage["fixed"]]
    placed = [(info, x, z, yaw) for info, x, z, _, _, yaw in stage["fixed"]]
    for item in stage["items"]:
        yaw = rng.choice((0, 90, 180, 270))
        w, d = item["size"] if yaw in (0, 180) else item["size"][::-1]
        for _ in range(60):
            x = rng.uniform(-cs.TABLE_X + w / 2, cs.TABLE_X - w / 2)
            z = rng.uniform(-cs.TABLE_Z + d / 2, cs.TABLE_Z - d / 2)
            if not any(cs.overlap((x, z, w, d), o) for o in rects):
                break
        else:
            return None
        rects.append((x, z, w, d))
        placed.append((item, x, z, yaw))
    return placed


def build_scene(stage, number, placed):
    objects = []
    for k, (item, x, z, yaw) in enumerate(placed):
        objects.append({"objectName": f"{item['name']}_{k:02d}", "position": {"x": x, "y": 0.07, "z": z},
                        "semantic": {"objectType": item["type"], "containsLiquid": item["liquid"]},
                        "sizeMeters": {"x": item["size"][0], "y": 0.1, "z": item["size"][1]}, "yawDegrees": float(yaw)})
    zx, zz = stage["zone"]
    return ScenePayload.model_validate({
        "stageId": number, "targetZone": {"centerX": zx, "centerZ": zz, "sizeX": cs.ZONE, "sizeZ": cs.ZONE},
        "meta": {"sceneId": f"combine-{number}", "spatialContext": stage["context"], "activityContext": ""},
        "targetObject": TARGET, "supports": [SUPPORT],
        "objects": objects + [{"objectName": "Table_01", "semantic": {"objectType": "Table"},
                               "sizeMeters": {"x": 2.0, "y": 0.1, "z": 1.2}, "yawDegrees": 0.0}],
        "regions": regions(objects),
    }), objects


def assumed_judgments(stage, objects):
    out = {}
    for o in objects:
        item = {"type": o["semantic"]["objectType"], "liquid": o["semantic"]["containsLiquid"]}
        pen, clr = cs.judgment(item, False)
        risk = "high" if pen == cs.MAX_PENALTY["high"] else "medium"
        clearance = "large" if clr >= 1.0 else "medium"
        out[o["objectName"]] = ObjectContextFitJudgment(
            objectName=o["objectName"], displayName=item["type"], isElectronic=item["type"] in cs.ELECTRONIC, basis="가정",
            hazardType="electrical" if item["type"] in cs.ELECTRONIC else "breakage", risk=risk,
            requiredClearance=clearance, workArea=cs.work_level(item, False), contextBasis="가정",
            contextFit=cs.CONTEXT_ASSUME.get(stage["context"], {}).get(item["type"], "neutral"))
    return out


def result(scored):
    chosen = scored[0]
    if chosen.get("excluded"):
        return {"id": "", "inside": False, "stars": 0, "sc": chosen}
    stars = evaluator._baseline_stars(chosen["inside"], chosen["total"])
    return {"id": chosen["id"], "inside": chosen["inside"], "stars": stars if chosen["inside"] else 0, "sc": chosen}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scenes", type=int, default=40, help="스테이지마다 만들 무작위 장면 수")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--show", type=int, default=8, help="선택이 갈린 장면을 몇 개 자세히 보여 줄지")
    args = parser.parse_args()
    os.environ.pop("PLACEMENT_SAFETY_DISTANCE", None)
    rng = random.Random(args.seed)
    guids = cs.guid_index()
    catalog = cs.read(os.path.join(ROOT, "Assets", "_Project", "Resources", "StageCatalog.asset"))
    paths = [guids[g] for g in cs.re.findall(r"- \{fileID: 11400000, guid: ([0-9a-f]{32}), type: 2\}", catalog)]
    edge = TargetEdgeJudgment(basis="가정", edgeSensitivity="high")
    rows, per_stage = [], {}
    for number, path in enumerate(paths, 1):
        stage = cs.stage_info(path, guids)
        made = 0
        while made < args.scenes:
            placed = random_layout(stage, rng)
            if placed is None:
                continue
            scene, objects = build_scene(stage, number, placed)
            judgments = assumed_judgments(stage, objects)
            m = result(evaluator.score_regions_by_judgment(scene, judgments, edge, MULT))
            a = result(evaluator.score_regions_by_judgment(scene, judgments, edge, ADD))
            a_scored = {sc["id"]: sc for sc in evaluator.score_regions_by_judgment(scene, judgments, edge, ADD)}
            rows.append({"stage": number, "m": m, "a": a, "a_scored": a_scored})
            made += 1
        per_stage[number] = stage["context"]

    n = len(rows)
    same = sum(r["m"]["id"] == r["a"]["id"] for r in rows)
    print(f"장면 {n}개 (스테이지 12개 x {args.scenes}, 판단 가정 고정, 정책 거리 {evaluator.safety_distance():g} m)")
    print(f"두 방식이 같은 자리를 고름: {same}/{n} ({100 * same / n:.0f}%)")
    for key, name in (("m", "곱해서 깎기 (기본)"), ("a", "점수 쌓기")):
        stars = Counter(r[key]["stars"] for r in rows)
        print(f"  {name:12} 구역 안 {sum(r[key]['inside'] for r in rows)}/{n} | 별 "
              + " ".join(f"{s}★x{stars[s]}" for s in (3, 2, 1, 0))
              + f" | 배치 불가 {sum(1 for r in rows if not r[key]['id'])}")
    both = [r for r in rows if r["m"]["id"] and r["m"]["id"] == r["a"]["id"]]
    if both:
        dm = sum(r["m"]["sc"]["total"] for r in both) / len(both)
        da = sum(r["a"]["sc"]["total"] for r in both) / len(both)
        up = sum(r["a"]["stars"] > r["m"]["stars"] for r in both)
        down = sum(r["a"]["stars"] < r["m"]["stars"] for r in both)
        print(f"같은 자리를 고른 장면의 총점 평균: 곱셈 {dm:.1f}, 쌓기 {da:.1f} | 별이 오른 장면 {up}, 내린 장면 {down}")
        many = [r for r in both if sum(1 for _, _, p in r["m"]["sc"]["details"] if p > 0.5) >= 2]
        if many:
            print(f"  그중 감점받는 물건이 둘 이상인 장면 {len(many)}개: 총점 평균 곱셈 "
                  f"{sum(r['m']['sc']['total'] for r in many) / len(many):.1f}, 쌓기 {sum(r['a']['sc']['total'] for r in many) / len(many):.1f}")
    print("스테이지별 같은 자리 비율:")
    for number in per_stage:
        sub = [r for r in rows if r["stage"] == number]
        print(f"  Stage {number:2d} <{per_stage[number]}>: {sum(r['m']['id'] == r['a']['id'] for r in sub)}/{len(sub)}")

    diff = [r for r in rows if r["m"]["id"] != r["a"]["id"] and r["m"]["id"] and r["a"]["id"]]
    print(f"\n선택이 갈린 장면 {len(diff)}개: 점수 쌓기 기준 항목별 점수 (근접/거리/작업/가장자리/맥락)")
    keys = ("proximity", "distance", "work", "edge", "context")
    gain = Counter()
    for r in diff:
        pm = r["a_scored"][r["m"]["id"]]["points"]
        pa = r["a"]["sc"]["points"]
        for k in keys:
            gain[k] += pa[k] - pm[k]
    if diff:
        print("  점수 쌓기가 고른 자리 - 곱셈이 고른 자리 (평균): "
              + ", ".join(f"{k} {gain[k] / len(diff):+.1f}" for k in keys))
    for r in diff[:args.show]:
        pm = r["a_scored"][r["m"]["id"]]["points"]
        pa = r["a"]["sc"]["points"]
        fmt = lambda p: "/".join(f"{p[k]:.0f}" for k in keys)  # noqa: E731
        print(f"  Stage {r['stage']:2d}: 곱셈 {r['m']['id']:12} {r['m']['stars']}★ 안전 {r['m']['sc']['safety']:5.1f} [{fmt(pm)}] | "
              f"쌓기 {r['a']['id']:12} {r['a']['stars']}★ [{fmt(pa)}]")


if __name__ == "__main__":
    main()
