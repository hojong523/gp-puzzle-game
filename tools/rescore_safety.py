"""
tools/rescore_safety.py
- 안전 우선(safety-first) 재평가 기록의 LLM 판단을 그대로 두고 (정책 물건은 서버 정책 표로 장면에서 정한다), 정책 거리 D만 바꿔 서버 규칙으로 다시 계산한다.
  LLM을 다시 부르지 않으므로 D의 효과만 분리해서 볼 수 있다 (판단 변동이 섞이지 않음).
- 입력: replay_experiments.py의 출력(JSONL)과 그 입력 장면 파일. 기록의 replay.index로 장면을 찾는다.
- 출력: D마다 허용 후보 수, 배치 불가 장면 수, 구역 안 선택 수, 별 분포, 기준 D 대비 선택이 바뀐 장면 수.
  D는 정책값이며 사고 확률이 아니다. 이 도구는 "기준을 바꾸면 무엇이 달라지는가"만 보여 준다.

사용: python tools/rescore_safety.py experiment_logs/replay_M_real.jsonl experiment_logs/run_scene.jsonl --limit 30 [--distances 0.8,1.0,0.6]
"""
import argparse
import json
import os
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import evaluator  # noqa: E402
from replay_experiments import load_scenes  # noqa: E402
from schemas import ObjectContextFitJudgment, ScenePayload, TargetEdgeJudgment  # noqa: E402

VARIANT = frozenset({"safety-first"})


def judgments_of(record: dict) -> tuple:
    judgments = {}
    for j in record.get("objectJudgments", []):
        judgments[j["name"]] = ObjectContextFitJudgment(
            objectName=j["name"], displayName=j.get("displayName", j["name"]), isElectronic=j.get("isElectronic", False),
            basis=j.get("basis", ""), hazardType=j.get("hazardType", "none"), risk=j["risk"],
            requiredClearance=j["requiredClearance"], workArea=j.get("workArea", "none"),
            contextBasis=j.get("contextBasis", ""), contextFit=j.get("contextFit", "neutral"))
    t = record.get("targetJudgment")
    target = TargetEdgeJudgment(basis=t.get("basis", ""), edgeSensitivity=t["edgeSensitivity"]) if t else None
    return judgments, target


def rescore(scene: ScenePayload, judgments: dict, target, distance: float) -> dict:
    os.environ["PLACEMENT_SAFETY_DISTANCE"] = str(distance)
    scored = evaluator.score_regions_by_judgment(scene, judgments, target, VARIANT)
    chosen = scored[0]
    tiers = Counter(sc["tier"] for sc in scored)
    if chosen["excluded"]:
        return {"noSafe": True, "id": "", "inside": False, "stars": 0, "tiers": tiers}
    stars = evaluator._baseline_stars(chosen["inside"], chosen["total"])
    return {"noSafe": False, "id": chosen["id"], "inside": chosen["inside"], "stars": stars if chosen["inside"] else 0,
            "tiers": tiers}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("replay")
    parser.add_argument("scenes")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--stage", type=int, default=None)
    parser.add_argument("--condition", default="safety-first", help="재계산할 기록의 조건 이름 (기본 safety-first)")
    parser.add_argument("--distances", default="0.8,1.0,0.6")
    args = parser.parse_args()

    scenes = load_scenes(args.scenes, args.stage, args.limit)
    records = [json.loads(line) for line in open(args.replay, encoding="utf-8") if line.strip()]
    records = [r for r in records if (r.get("replay") or {}).get("condition") == args.condition]
    distances = [float(d) for d in args.distances.split(",")]
    base = distances[0]
    rows = []
    for r in records:
        row = scenes[r["replay"]["index"]]
        scene = ScenePayload.model_validate(row["scene"])
        judgments, target = judgments_of(r)
        rows.append({"label": f"#{r['replay']['index']} stage{scene.stageId}",
                     "policy": sorted(evaluator.policy_objects(scene)),
                     "by": {d: rescore(scene, judgments, target, d) for d in distances}})

    print(f"기록 {len(rows)}개 ({args.condition}, LLM 판단 고정, 정책 거리만 변경)")
    print(f"정책 물건이 있는 장면: {sum(1 for x in rows if x['policy'])}/{len(rows)}")
    for d in distances:
        res = [x["by"][d] for x in rows]
        allowed = sum(x["tiers"].get("ALLOWED", 0) for x in res)
        total = sum(sum(x["tiers"].values()) for x in res)
        stars = Counter(x["stars"] for x in res)
        changed = sum(1 for x in rows if x["by"][d]["id"] != x["by"][base]["id"]) if d != base else 0
        print(f"D={d:g} m: 허용 후보 {allowed}/{total} | 배치 불가 {sum(x['noSafe'] for x in res)} | "
              f"구역 안 선택 {sum(x['inside'] for x in res)} | 별 " + " ".join(f"{s}★x{stars[s]}" for s in (3, 2, 1, 0)) +
              (f" | D={base:g} 대비 선택이 바뀐 장면 {changed}" if d != base else ""))
    print("\n장면별 (선택 Region / 배치 불가 = -):")
    for x in rows:
        cells = " | ".join(f"D={d:g}: {(x['by'][d]['id'] or '-')} {x['by'][d]['stars']}★" for d in distances)
        print(f"  {x['label']:<16} 정책 물건 {','.join(x['policy']) or '-':<40} {cells}")


if __name__ == "__main__":
    main()
