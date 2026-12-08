"""
tools/summarize_survey.py
- 사용자 테스트 설문 요약 (docs/human_eval/survey_responses_template.csv 형식).
  열: participant, S1 ~ S12 (1~5, 안 씀 = NA, 빈칸 = 무응답), used_ai_view (Y/N), note
- 출력: 문항별 응답 수, 평균, 분포(1~5), 안 씀 수, 묶음(A~D)별 평균. 참가자 수가 적으므로 분포를 그대로 함께 본다.

사용: python tools/summarize_survey.py docs/human_eval/survey_responses.csv [--markdown]
"""
import argparse
import csv
import statistics as st

ITEMS = [f"S{i}" for i in range(1, 13)]
GROUPS = [("A. AI 판단의 이해", ITEMS[0:3]), ("B. 설명 장치", ITEMS[3:7]), ("C. 사용성", ITEMS[7:10]), ("D. 재미", ITEMS[10:12])]
TEXT = {
    "S1": "AI가 컵을 놓은 위치가 납득되었다",
    "S2": "AI가 어떤 물건을 위험하게 보는지 알게 되었다",
    "S3": "상황에 따라 AI의 판단이 달라진다고 느꼈다",
    "S4": "항목별 점수가 다음 배치에 도움이 되었다",
    "S5": "실패 힌트가 도움이 되었다",
    "S6": "AI 판단 보기와 테이블 표시가 이해되었다",
    "S7": "'앞' 화살표를 보고 방향을 정했다",
    "S8": "놓기·돌리기·되돌리기 조작이 쉬웠다",
    "S9": "물건이 놓이지 않을 때 이유를 알 수 있었다",
    "S10": "기다리는 시간이 불편하지 않았다",
    "S11": "게임이 재미있었다",
    "S12": "다시 해 보고 싶다",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("responses")
    parser.add_argument("--markdown", action="store_true", help="결과서용 마크다운 표")
    args = parser.parse_args()
    with open(args.responses, encoding="utf-8-sig", newline="") as f:
        rows = [r for r in csv.DictReader(f) if (r.get("participant") or "").strip()]
    if not rows:
        raise SystemExit("응답이 없습니다.")

    scores, na = {}, {}
    for item in ITEMS:
        vals, n_na = [], 0
        for r in rows:
            v = (r.get(item) or "").strip().upper()
            if v == "NA":
                n_na += 1
            elif v:
                vals.append(int(float(v)))
        scores[item], na[item] = vals, n_na

    print(f"참가자 {len(rows)}명")
    used = sum(1 for r in rows if (r.get("used_ai_view") or "").strip().upper() == "Y")
    print(f"'AI 판단 보기'를 쓴 참가자 (진행자 관찰): {used} / {len(rows)}")
    print()
    if args.markdown:
        print("| 문항 | 내용 | 응답 | 평균 | 분포 (1/2/3/4/5) | 안 씀 |")
        print("|---|---|---|---|---|---|")
    for item in ITEMS:
        vals = scores[item]
        mean = f"{st.mean(vals):.1f}" if vals else "-"
        dist = "/".join(str(vals.count(k)) for k in range(1, 6))
        if args.markdown:
            print(f"| {item} | {TEXT[item]} | {len(vals)} | {mean} | {dist} | {na[item]} |")
        else:
            print(f"{item:>4}  응답 {len(vals)}  평균 {mean:>4}  분포 {dist}  안 씀 {na[item]}  ({TEXT[item]})")
    print()
    for name, items in GROUPS:
        vals = [v for i in items for v in scores[i]]
        print(f"{name}: 평균 {st.mean(vals):.1f} (응답 {len(vals)}개)" if vals else f"{name}: 응답 없음")


if __name__ == "__main__":
    main()
