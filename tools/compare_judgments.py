"""
tools/compare_judgments.py
- 재평가 기록(replay_experiments.py 출력)의 LLM 판단을 조건별로 비교한다. 온톨로지 사실(ontology-facts) 효과 확인용.
  * 개별 호출 일치: 다수결 전 3회 호출이 물건마다 모두 같았던 비율 (위험 정도/필요 거리, 맥락 판단)
  * 반복 실행 일치: 같은 장면·같은 조건을 두 번 돌렸을 때 다수결 판단이 같았던 비율 (기록 파일을 여러 개 주면)
  * 지식과의 일치: 정책 관계(침수·감전)가 있는 물건을 hazardType electrical로 판단한 비율, 종이류를 spill 또는 electrical로 본 비율
  * 클래스별 위험 정도 분포, 결과(구역 안·별), 응답 시간
- 장면 물건 종류는 기록의 objectJudgments 이름에서 알 수 없으므로 입력 장면 파일에서 찾는다 (replay.index).

사용: python tools/compare_judgments.py experiment_logs/run_scene.jsonl experiment_logs/replay_R_real_r1.jsonl experiment_logs/replay_R_real_r2.jsonl --limit 30 --stage-context
"""
import argparse
import json
import os
import sys
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.environ.setdefault("OPENAI_API_KEY", "offline")

import ontology  # noqa: E402
from replay_experiments import load_scenes  # noqa: E402


def pct(a, b):
    return f"{a}/{b} ({100 * a / b:.0f}%)" if b else "-"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenes")
    parser.add_argument("replays", nargs="+")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--stage", type=int, default=None)
    parser.add_argument("--stage-context", action="store_true", help="(순서 맞춤용, 점수에는 영향 없음)")
    args = parser.parse_args()
    rows = load_scenes(args.scenes, args.stage, args.limit)

    # cond -> run -> index -> record
    data = defaultdict(lambda: defaultdict(dict))
    for run, path in enumerate(args.replays):
        for line in open(path, encoding="utf-8"):
            rec = json.loads(line)
            data[rec["replay"]["condition"]][run][rec["replay"]["index"]] = rec

    for cond, runs in data.items():
        types = {}
        votes_same = votes_all = fit_same = fit_all = 0
        policy_ok = policy_all = paper_ok = paper_all = 0
        risk_by_class = defaultdict(Counter)
        fit_by_class = defaultdict(Counter)
        inside = stars = Counter()
        seconds, n_rec = [], 0
        inside, star_count = 0, Counter()
        for run, recs in runs.items():
            for idx, rec in recs.items():
                n_rec += 1
                objs = {o["objectName"]: o["semantic"]["objectType"] for o in rows[idx]["scene"]["objects"]}
                types.update(objs)
                for name, vs in (rec.get("judgmentVotes") or {}).items():
                    votes_all += 1
                    votes_same += len(set(vs)) == 1
                for name, vs in (rec.get("contextVotes") or {}).items():
                    if name in objs:
                        fit_all += 1
                        fit_same += len(set(vs)) == 1
                for j in rec["objectJudgments"]:
                    t = objs.get(j["name"], "Unknown")
                    cls = ontology.CLASSES[ontology.class_of(t)][1]
                    risk_by_class[cls][j["risk"]] += 1
                    if j.get("contextFit"):
                        fit_by_class[cls][j["contextFit"]] += 1
                    if ontology.is_a(t, "ElectricalItem"):
                        policy_all += 1
                        policy_ok += j.get("hazardType") == "electrical"
                    if ontology.is_a(t, "PaperItem"):
                        paper_all += 1
                        paper_ok += j.get("hazardType") in ("spill", "electrical")
                inside += bool(rec.get("insideTargetZone"))
                star_count[rec.get("stars", 0)] += 1
                if (rec.get("llm") or {}).get("seconds") is not None:
                    seconds.append(rec["llm"]["seconds"])
        print(f"=== 조건 {cond}: 기록 {n_rec}개 ({len(runs)}회 실행)")
        print(f"  개별 호출 일치 (위험/필요 거리): {pct(votes_same, votes_all)} | 맥락 판단: {pct(fit_same, fit_all)}")
        print(f"  전기 물건을 electrical로 판단: {pct(policy_ok, policy_all)} | 종이류를 젖음(spill)·침수로 판단: {pct(paper_ok, paper_all)}")
        if len(runs) >= 2:
            a, b = list(runs.values())[:2]
            same = total = 0
            for idx in set(a) & set(b):
                ja = {j["name"]: (j["risk"], j["requiredClearance"], j.get("contextFit")) for j in a[idx]["objectJudgments"]}
                jb = {j["name"]: (j["risk"], j["requiredClearance"], j.get("contextFit")) for j in b[idx]["objectJudgments"]}
                for name in set(ja) & set(jb):
                    total += 1
                    same += ja[name] == jb[name]
            print(f"  반복 실행 일치 (위험·필요 거리·맥락 판단 모두): {pct(same, total)}")
        print(f"  결과: 구역 안 {inside}/{n_rec} | 별 " + " ".join(f"{s}★x{star_count[s]}" for s in (3, 2, 1, 0))
              + (f" | LLM 시간 평균 {sum(seconds) / len(seconds):.1f}초" if seconds else ""))
        print("  클래스별 위험 정도: " + "; ".join(f"{c} " + " ".join(f"{k}x{v}" for k, v in sorted(cnt.items()))
                                         for c, cnt in sorted(risk_by_class.items())))
        print("  클래스별 맥락 판단: " + "; ".join(f"{c} " + " ".join(f"{k}x{v}" for k, v in sorted(cnt.items()))
                                         for c, cnt in sorted(fit_by_class.items())))


if __name__ == "__main__":
    main()
