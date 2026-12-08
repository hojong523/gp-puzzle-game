"""
tools/pair_eval_score.py
- 사람 평가지(pair_eval_sheet.py) 응답 채점: 질문마다 평가자가 고른 자리(A / B / 0 = 차이 없음)와 AI의 선택을 비교한다.
- 응답 CSV: 첫 줄 "rater,1-1,1-2,...", 줄마다 평가자 한 명. 칸 값은 A, B, 0(차이 없음) 중 하나, 비우면 무응답.
- 출력: 질문별 다수 의견과 AI 일치, 평가자별 일치율, 쌍(문항)별로 두 상황 모두 AI와 같은 쪽을 고른 평가자 비율,
  "차이 없음" 비율 (맥락 차이를 사람이 느끼는지).

사용: python tools/pair_eval_score.py docs/human_eval/responses.csv [--key docs/human_eval/answer_key.json]
"""
import argparse
import csv
import json
import os
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("responses")
    parser.add_argument("--key", default=os.path.join(ROOT, "docs", "human_eval", "answer_key.json"))
    args = parser.parse_args()
    key = {q["question"]: q for q in json.load(open(args.key, encoding="utf-8"))["questions"]}
    with open(args.responses, encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if any((v or "").strip() for k, v in r.items() if k != "rater")]

    per_q = defaultdict(Counter)
    per_rater = {}
    for r in rows:
        hit = total = 0
        for qid, q in key.items():
            v = (r.get(qid) or "").strip().upper()
            if v not in ("A", "B", "0"):
                continue
            per_q[qid][v] += 1
            total += 1
            hit += v == q["aiChoice"]
        per_rater[r["rater"]] = (hit, total)

    print(f"평가자 {len(rows)}명, 질문 {len(key)}개\n")
    print("질문 | 쌍/배치/맥락 | AI | A / B / 차이 없음 | 다수 의견 | 일치")
    agree = 0
    for qid, q in key.items():
        c = per_q[qid]
        major = c.most_common(1)[0][0] if c else "-"
        same = major == q["aiChoice"]
        agree += same
        print(f"{qid} | {q['pair']}/{q['layout']}/{q['context']} | {q['aiChoice']} | {c['A']} / {c['B']} / {c['0']} | {major} | {'O' if same else 'X'}")
    print(f"\n다수 의견과 AI 일치: {agree}/{len(key)}")
    answered = sum(sum(c.values()) for c in per_q.values())
    print(f"'차이 없음' 비율: {sum(c['0'] for c in per_q.values())}/{answered}")
    print("\n평가자별 AI 일치 (차이 없음 포함한 응답 수 기준):")
    for rater, (hit, total) in per_rater.items():
        print(f"  {rater}: {hit}/{total}")
    # 쌍(문항) 단위: 두 상황 모두 AI와 같은 쪽을 고른 평가자 비율
    items = defaultdict(list)
    for qid in key:
        items[qid.split("-")[0]].append(qid)
    print("\n문항별: 두 상황 모두 AI와 같은 쪽을 고른 평가자")
    for n, qids in items.items():
        both = sum(all((r.get(q) or "").strip().upper() == key[q]["aiChoice"] for q in qids) for r in rows)
        q0 = key[qids[0]]
        print(f"  문항 {n} ({q0['pair']}/{q0['layout']}): {both}/{len(rows)}")


if __name__ == "__main__":
    main()
