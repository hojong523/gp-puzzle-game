"""
tools/rescore_floor.py
- 온톨로지 하한(ontology-floor) 비교: 기록된 LLM 판단에 서버 하한 규칙을 적용했을 때 결과가 어떻게 바뀌는지 본다.
  LLM을 다시 부르지 않는다. 하한은 결정적인 규칙이라, 판단의 일관성은 원래 판단의 일관성을 그대로 따른다.
- 비교: 같은 판단으로 (a) 기본 (b) 기본 + 하한. 참고로 --prompt-replay에 온톨로지 사실을 LLM에 준 재평가 기록을 주면 그 결과도 같이 보여 준다.
- 입력 장면 순서는 replay_experiments.py와 같다 (replay.index).

사용: python tools/rescore_floor.py experiment_logs/run_scene.jsonl --limit 30 \\
        --replay experiment_logs/replay_R_real_r1.jsonl --replay experiment_logs/replay_R_real_r2.jsonl --condition default \\
        --prompt-replay experiment_logs/replay_S_real_r1.jsonl --prompt-replay experiment_logs/replay_S_real_r2.jsonl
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
import ontology  # noqa: E402
from replay_experiments import load_scenes  # noqa: E402
from rescore_safety import judgments_of  # noqa: E402
from schemas import ScenePayload  # noqa: E402

BASE = frozenset({"safety-first", "additive-score"})


def score(scene, judgments, target):
    scored = evaluator.score_regions_by_judgment(scene, judgments, target, BASE)
    c = scored[0]
    if c.get("excluded"):
        return {"id": "", "inside": False, "stars": 0, "total": 0.0}
    stars = evaluator._baseline_stars(c["inside"], c["total"])
    return {"id": c["id"], "inside": c["inside"], "stars": stars if c["inside"] else 0, "total": c["total"]}


def summary(name, results):
    stars = Counter(r["stars"] for r in results)
    print(f"  {name:28} 구역 안 {sum(r['inside'] for r in results)}/{len(results)} | 별 "
          + " ".join(f"{s}★x{stars[s]}" for s in (3, 2, 1, 0)))


def paper_view(rows, idx, judgments):
    objs = {o["objectName"]: o["semantic"]["objectType"] for o in rows[idx]["scene"]["objects"]}
    return Counter((j.hazardType, j.risk, j.requiredClearance) for n, j in judgments.items()
                   if ontology.is_a(objs.get(n, ""), "PaperItem"))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenes")
    parser.add_argument("--replay", action="append", required=True, help="하한을 적용할 판단의 재평가 기록 (여러 번 가능)")
    parser.add_argument("--condition", default="default")
    parser.add_argument("--prompt-replay", action="append", default=[], help="참고: 온톨로지 사실을 LLM에 준 재평가 기록")
    parser.add_argument("--prompt-condition", default="ontology")
    parser.add_argument("--physical", action="store_true", help="물건 지식 하한(physical_floor)을 쓴다 (구조 분리 risk-no-context 판단에)")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--stage", type=int, default=None)
    args = parser.parse_args()
    rows = load_scenes(args.scenes, args.stage, args.limit)

    base, floor, raised, changed = [], [], Counter(), []
    paper_before, paper_after = Counter(), Counter()
    for path in args.replay:
        for line in open(path, encoding="utf-8"):
            rec = json.loads(line)
            if rec["replay"]["condition"] != args.condition:
                continue
            idx = rec["replay"]["index"]
            scene = ScenePayload.model_validate(rows[idx]["scene"])
            judgments, target = judgments_of(rec)
            floored, ups = evaluator.apply_ontology_floors(judgments, scene, physical=args.physical)
            a, b = score(scene, judgments, target), score(scene, floored, target)
            base.append(a)
            floor.append(b)
            raised[len(ups) > 0] += 1
            paper_before += paper_view(rows, idx, judgments)
            paper_after += paper_view(rows, idx, floored)
            if a["id"] != b["id"] or a["stars"] != b["stars"]:
                changed.append((os.path.basename(path), idx, scene.stageId, a, b, ups))
    prompt = []
    paper_prompt = Counter()
    for path in args.prompt_replay:
        for line in open(path, encoding="utf-8"):
            rec = json.loads(line)
            if rec["replay"]["condition"] != args.prompt_condition:
                continue
            idx = rec["replay"]["index"]
            scene = ScenePayload.model_validate(rows[idx]["scene"])
            judgments, target = judgments_of(rec)
            prompt.append(score(scene, judgments, target))
            paper_prompt += paper_view(rows, idx, judgments)

    print(f"기록 {len(base)}개 (판단: {args.condition}), 하한을 올린 장면 {raised[True]}/{len(base)}")
    summary("기본", base)
    summary("기본 + 온톨로지 하한 (서버 규칙)", floor)
    if prompt:
        summary("온톨로지 사실을 LLM에 줌 (참고)", prompt)
    same = sum(a["id"] == b["id"] for a, b in zip(base, floor))
    print(f"기본 대비 하한: 같은 자리 {same}/{len(base)}, 별이 바뀐 장면 {sum(a['stars'] != b['stars'] for a, b in zip(base, floor))}")
    fmt = lambda c: ", ".join(f"{h}/{r}/{cl} x{n}" for (h, r, cl), n in sorted(c.items()))  # noqa: E731
    print(f"종이류 판단 (종류/정도/필요 거리): 기본 [{fmt(paper_before)}] -> 하한 [{fmt(paper_after)}]"
          + (f" | LLM에 줌 [{fmt(paper_prompt)}]" if prompt else ""))
    if changed:
        print("결과가 바뀐 장면:")
        for path, idx, stage, a, b, ups in changed:
            print(f"  {path} #{idx} stage{stage}: {a['id'] or '배치 불가'} {a['stars']}★ {a['total']:.1f} -> "
                  f"{b['id'] or '배치 불가'} {b['stars']}★ {b['total']:.1f} (올린 판단: "
                  + ", ".join(f"{u['name']} {u['from']}→{u['to']}" for u in ups) + ")")


if __name__ == "__main__":
    main()
