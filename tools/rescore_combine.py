"""
tools/rescore_combine.py
- 점수 합치는 방식 비교 (실제 LLM 판단): 기록된 LLM 판단을 그대로 두고 서버 규칙만 두 방식으로 다시 계산한다.
  곱해서 깎기(safety-first 기본) vs 점수 쌓기(additive-score, 거리 합치기는 PLACEMENT_ADDITIVE_DISTANCE).
  LLM을 다시 부르지 않으므로 차이는 합치는 방식에서만 나온다. 정책 거리 필터는 두 방식이 같다.
- 입력:
  * 장면 기록(PLACEMENT_LOG_SCENE=1, 예: run_scene.jsonl): 각 줄에 장면과 그때의 판단이 함께 있다.
    이전 방식의 기록이면 맥락 판단(contextFit)이 없어 모두 무관(neutral)으로 계산한다.
  * --replay: replay_experiments.py의 출력. 판단은 재평가 기록에서, 장면은 입력 장면 파일에서(replay.index) 가져온다.

사용: python tools/rescore_combine.py experiment_logs/run_scene.jsonl --limit 30
      python tools/rescore_combine.py experiment_logs/run_scene.jsonl --limit 30 --stage-context --replay experiment_logs/replay_Q_real.jsonl
"""
import argparse
import json
import os
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.environ.setdefault("OPENAI_API_KEY", "offline")   # LLM을 부르지 않는다 (클라이언트 생성용)

import evaluator  # noqa: E402
from replay_experiments import load_scenes  # noqa: E402
from rescore_safety import judgments_of  # noqa: E402
from schemas import ScenePayload  # noqa: E402

MULT = frozenset({"safety-first"})
ADD = frozenset({"safety-first", "additive-score"})
KEYS = ("proximity", "distance", "work", "edge", "context")


def score(scene, judgments, target, variant):
    scored = evaluator.score_regions_by_judgment(scene, judgments, target, variant)
    chosen = scored[0]
    if chosen.get("excluded"):
        return {"id": "", "inside": False, "stars": 0, "total": 0.0, "sc": chosen, "all": scored}
    stars = evaluator._baseline_stars(chosen["inside"], chosen["total"])
    return {"id": chosen["id"], "inside": chosen["inside"], "stars": stars if chosen["inside"] else 0,
            "total": chosen["total"], "sc": chosen, "all": {sc["id"]: sc for sc in scored}}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenes")
    parser.add_argument("--replay", help="판단을 가져올 재평가 기록 (없으면 장면 기록 자신의 판단)")
    parser.add_argument("--condition", default="safety-first")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--stage", type=int, default=None)
    parser.add_argument("--stage-context", action="store_true", help="재평가를 --stage-context로 돌렸으면 함께 준다 (장면 순서 맞춤용, 점수에는 영향 없음)")
    args = parser.parse_args()

    rows = load_scenes(args.scenes, args.stage, args.limit)
    pairs = []
    if args.replay:
        for line in open(args.replay, encoding="utf-8"):
            rec = json.loads(line)
            if (rec.get("replay") or {}).get("condition") == args.condition:
                pairs.append((rows[rec["replay"]["index"]], rec))
    else:
        pairs = [(row, row) for row in rows]

    results = []
    for row, rec in pairs:
        scene = ScenePayload.model_validate(row["scene"])
        judgments, target = judgments_of(rec)
        results.append({"stage": scene.stageId, "m": score(scene, judgments, target, MULT),
                        "a": score(scene, judgments, target, ADD),
                        "fits": Counter(j.contextFit for j in judgments.values())})

    n = len(results)
    src = f"재평가 기록 {args.replay} ({args.condition})" if args.replay else "장면 기록에 함께 있는 판단 (맥락 판단 없음 = 무관)"
    print(f"장면 {n}개, 판단: {src}, 정책 거리 {evaluator.safety_distance():g} m, "
          f"쌓기 거리 합치기 {evaluator.additive_distance_mode()}")
    same = sum(r["m"]["id"] == r["a"]["id"] for r in results)
    print(f"두 방식이 같은 자리를 고름: {same}/{n}")
    for key, name in (("m", "곱해서 깎기"), ("a", "점수 쌓기")):
        stars = Counter(r[key]["stars"] for r in results)
        print(f"  {name:6} 구역 안 {sum(r[key]['inside'] for r in results)}/{n} | 별 "
              + " ".join(f"{s}★x{stars[s]}" for s in (3, 2, 1, 0))
              + f" | 배치 불가 {sum(1 for r in results if not r[key]['id'])}")
    both = [r for r in results if r["m"]["id"] and r["m"]["id"] == r["a"]["id"]]
    if both:
        print(f"같은 자리를 고른 장면의 총점 평균: 곱셈 {sum(r['m']['total'] for r in both) / len(both):.1f}, "
              f"쌓기 {sum(r['a']['total'] for r in both) / len(both):.1f} | 별이 오른 장면 "
              f"{sum(r['a']['stars'] > r['m']['stars'] for r in both)}, 내린 장면 {sum(r['a']['stars'] < r['m']['stars'] for r in both)}")
    print("\n장면별 (곱셈 선택 별 총점 | 쌓기 선택 별 총점 [근접/거리/작업/가장자리/맥락]):")
    for k, r in enumerate(results):
        m, a = r["m"], r["a"]
        pts = a["sc"].get("points") or {}
        mark = "" if m["id"] == a["id"] else "  <- 갈림"
        print(f"  #{k:2d} stage{r['stage']:<3} {m['id'] or '배치 불가':12} {m['stars']}★ {m['total']:5.1f} | "
              f"{a['id'] or '배치 불가':12} {a['stars']}★ {a['total']:5.1f} [{'/'.join(f'{pts.get(x, 0):.0f}' for x in KEYS)}]{mark}")
        if mark and m["id"] and a["id"]:
            pm = a["all"][m["id"]].get("points") or {}
            print(f"        곱셈이 고른 자리를 쌓기로 계산하면 {sum(pm.values()):.1f} [{'/'.join(f'{pm.get(x, 0):.0f}' for x in KEYS)}], "
                  f"쌓기가 고른 자리를 곱셈으로 계산하면 {m['all'][a['id']]['total']:.1f} (안전 {m['all'][a['id']]['safety']:.1f})")


if __name__ == "__main__":
    main()
