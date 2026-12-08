"""
tools/summarize_user_test.py
- 사용자 테스트 서버 기록 요약: 참가자마다 기록 파일 하나(PLACEMENT_LOG_FILE=experiment_logs/user_P01.jsonl 등)를 받아
  스테이지별 클리어율, 클리어까지의 시도 횟수, 최고 별, 배치 불가 횟수, 첫 제출 LLM 대기 시간을 낸다.
- 시도 = 서버 기록 한 줄(제출 한 번). 클리어 = 별 1개 이상. 참가자 이름은 파일 이름(P01 등)만 쓴다.
- LLM 호출이 실패해 대체 평가로 처리된 제출은 기록에 남지 않으므로 세지 않는다 (서버 콘솔의 Fallback 줄로 확인).

사용: python tools/summarize_user_test.py experiment_logs/user_P*.jsonl
"""
import argparse
import json
import os
import statistics as st
from collections import defaultdict


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("logs", nargs="+")
    args = parser.parse_args()
    stages = defaultdict(lambda: {"players": 0, "cleared": 0, "attempts_to_clear": [], "best": [], "noSafe": 0})
    waits = []
    for path in args.logs:
        who = os.path.splitext(os.path.basename(path))[0]
        per = defaultdict(list)
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    rec = json.loads(line)
                    per[rec["stageId"]].append(rec)
        for stage, recs in per.items():
            s = stages[stage]
            s["players"] += 1
            first_clear = next((i + 1 for i, r in enumerate(recs) if r["stars"] > 0), None)
            if first_clear:
                s["cleared"] += 1
                s["attempts_to_clear"].append(first_clear)
            s["best"].append(max(r["stars"] for r in recs))
            s["noSafe"] += sum(1 for r in recs if r.get("safetyFirst", {}).get("noSafePlacement"))
            waits += [r["llm"]["seconds"] for r in recs if r.get("llm") and not r["llm"].get("cached") and r["llm"].get("seconds")]
        print(f"{who}: 스테이지 {len(per)}개, 제출 {sum(len(v) for v in per.values())}회")
    print("\n스테이지 | 참가자 | 클리어 | 클리어까지 시도 (평균) | 최고 별 (평균) | 3★ 참가자 | 배치 불가")
    for stage in sorted(stages):
        s = stages[stage]
        tries = f"{st.mean(s['attempts_to_clear']):.1f}" if s["attempts_to_clear"] else "-"
        print(f"{stage} | {s['players']} | {s['cleared']}/{s['players']} | {tries} | {st.mean(s['best']):.1f} | "
              f"{sum(1 for b in s['best'] if b == 3)} | {s['noSafe']}")
    if waits:
        print(f"\n첫 제출 LLM 대기 시간: 중앙값 {st.median(waits):.1f}초, 최대 {max(waits):.1f}초 ({len(waits)}회)")


if __name__ == "__main__":
    main()
