"""
tools/pair_rubric.py
- 안전 우선 맥락 쌍(pair_scenes.py의 "desk")의 평가: 같은 배치에서 맥락만 바꾼 두 장면을 세 가지로 본다.
  1. 안전: 두 장면 모두 허용(ALLOWED) 후보를 골랐는가 (배치 불가 없음)
  2. 변화: 맥락에 따라 선택한 Region이 달라졌는가
  3. 적절성: 선택이 그 맥락에서 더 적절한가. 서버 점수와 다른 기준(사람 자리에서의 거리)으로 미리 정한 기준표로 본다.
     - 사람 자리 S: 노트북 앞쪽 테이블 가장자리 (노트북 x, z = -0.6). 노트북 앞(-Z)에 앉는다고 본다.
     - drink(작업하며 마심): 허용 후보 중 S에서 가장 가까운 거리 + 0.15 m 안이면 적절 (손이 닿기 쉬운 안전한 자리)
     - focus(작업 집중, 나중에 마심): 허용 후보 중 S에서 가장 가까운 거리 + 0.3 m 이상이면 적절 (작업 자리에서 비켜 둠)
     기준표는 실험 전에 정한 것이고, 연구자가 정한 기준이다. 사람 평가로 확인해야 한다 (한계).
  "달라졌다"만으로 성공으로 보지 않는다. 1·2·3을 모두 만족한 쌍만 "맥락에 맞게 달라짐"으로 센다.
- 입력: replay_experiments.py 출력(JSONL)과 장면 파일. --assume이면 LLM 없이 판단 가정(drink: 노트북 손 닿는 곳 끌림,
  focus: 노트북 피함)으로 서버 규칙만 계산한다 (설계 확인용).

사용: python tools/pair_rubric.py experiment_logs/pair_desk.jsonl --replay experiment_logs/replay_N_desk_r1.jsonl
      python tools/pair_rubric.py experiment_logs/pair_desk.jsonl --assume
"""
import argparse
import json
import math
import os
import sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import evaluator  # noqa: E402
from schemas import ObjectContextFitJudgment, ScenePayload  # noqa: E402

SEAT_Z = -0.6
DRINK_TOLERANCE, FOCUS_MARGIN = 0.15, 0.3
ASSUME = {"drink": {"Laptop": "attract_reach"}, "focus": {"Laptop": "avoid"}}


def seat(scene: ScenePayload):
    laptop = next(o for o in scene.objects if o.semantic.objectType == "Laptop")
    return laptop.position.x, SEAT_Z


def allowed_reach(scene: ScenePayload, distance: float) -> dict:
    policy = evaluator.policy_objects(scene)
    sx, sz = seat(scene)
    return {r.regionId: math.hypot(r.centroid.x - sx, r.centroid.z - sz) for r in scene.regions
            if evaluator.region_tier(r, policy, distance)[0] == "ALLOWED"}


def appropriate(context: str, chosen: str, reach: dict):
    if not chosen or chosen not in reach:
        return False
    best = min(reach.values())
    if context == "drink":
        return reach[chosen] <= best + DRINK_TOLERANCE
    if context == "focus":
        return reach[chosen] >= best + FOCUS_MARGIN
    return None


def assumed_choice(scene: ScenePayload, context: str) -> str:
    judgments = {}
    for o in scene.objects:
        t = o.semantic.objectType
        if t == "Table":
            continue
        fit = ASSUME[context].get(t, "neutral")
        judgments[o.objectName] = ObjectContextFitJudgment(
            objectName=o.objectName, displayName=t, isElectronic=t == "Laptop", basis="가정",
            hazardType="electrical" if t == "Laptop" else "none", risk="high" if t == "Laptop" else "low",
            requiredClearance="large" if t == "Laptop" else "none", workArea="large" if t == "Laptop" else "small",
            contextBasis="가정", contextFit=fit)
    scored = evaluator.score_regions_by_judgment(scene, judgments, None, frozenset({"safety-first"}))
    return "" if scored[0]["excluded"] else scored[0]["id"]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenes")
    parser.add_argument("--replay")
    parser.add_argument("--condition", default="safety-first")
    parser.add_argument("--assume", action="store_true")
    args = parser.parse_args()
    rows = [json.loads(line) for line in open(args.scenes, encoding="utf-8") if line.strip()]
    distance = evaluator.safety_distance()
    choices = {}                                  # (layout, context) -> (chosen, contextFit of laptop)
    if args.assume:
        for row in rows:
            scene = ScenePayload.model_validate(row["scene"])
            choices[(row["layout"], row["contextName"])] = (assumed_choice(scene, row["contextName"]), ASSUME[row["contextName"]]["Laptop"])
    else:
        for line in open(args.replay, encoding="utf-8"):
            rec = json.loads(line)
            if rec["replay"]["condition"] != args.condition:
                continue
            row = rows[rec["replay"]["index"]]
            distance = rec.get("safetyFirst", {}).get("distance", distance)
            fit = next((j.get("contextFit", "") for j in rec["objectJudgments"] if j["name"].startswith("Laptop")), "")
            no_safe = rec.get("safetyFirst", {}).get("noSafePlacement")
            choices[(row["layout"], row["contextName"])] = ("" if no_safe else rec["selectedRegionId"], fit)

    by_layout = defaultdict(dict)
    for row in rows:
        by_layout[row["layout"]][row["contextName"]] = row
    print(f"정책 거리 {distance:g} m, 기준: drink = 사람 자리에서 가장 가까운 허용 후보 + {DRINK_TOLERANCE} m 안, "
          f"focus = + {FOCUS_MARGIN} m 이상")
    passed = 0
    for layout, ctx in by_layout.items():
        res = {}
        for name, row in ctx.items():
            scene = ScenePayload.model_validate(row["scene"])
            reach = allowed_reach(scene, distance)
            chosen, fit = choices.get((layout, name), ("", ""))
            res[name] = (chosen, appropriate(name, chosen, reach), reach, fit)
        safe = all(r[0] and r[0] in r[2] for r in res.values())
        differ = len({r[0] for r in res.values()}) > 1
        fits = all(r[1] for r in res.values())
        passed += safe and differ and fits
        print(f"{layout:7} 1.안전 {'O' if safe else 'X'} | 2.변화 {'O' if differ else 'X'} | 3.적절 {'O' if fits else 'X'}")
        for name, (chosen, ok, reach, fit) in res.items():
            r = f"{reach[chosen]:.2f} m" if chosen in reach else "-"
            print(f"         {name:6} 노트북 맥락 판단 {fit or '-':14} 선택 {chosen or '배치 불가':13} 사람 자리까지 {r:7} "
                  f"(허용 후보 {len(reach)}개, 가장 가까운 {min(reach.values()):.2f} m) 적절 {'O' if ok else 'X'}")
    print(f"맥락에 맞게 달라진 쌍(1·2·3 모두): {passed}/{len(by_layout)}")


if __name__ == "__main__":
    main()
