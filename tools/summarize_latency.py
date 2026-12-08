"""
응답 지연·프레임률 측정 결과 요약 (비기능 요구사항: 제출 → 컵 하강 시작 3.0초 이내, 드래그 중 60 FPS 이상).

입력: Unity가 플레이 중 기록한 latency_results.csv (프로젝트 폴더, LatencyRecorder.cs)
실행: python tools/summarize_latency.py [latency_results.csv ...] [--limit 3.0] [--markdown]
      (사용자 테스트: python tools/summarize_latency.py Builds/Windows/latency_results_P*.csv)

경로(path)별로 나눠 요약한다.
  llm      : LLM 호출 (같은 물건 구성의 첫 제출, 3회 동시 호출 다수결)
  cache    : 판단 재사용 (같은 물건 구성의 재제출, LLM 호출 없음)
  fallback : LLM 호출 실패 후 규칙 기반 폴백
  rule     : 판단할 주변 물건 없음 (LLM 호출 없음)
"""
import argparse
import csv
import statistics
import sys
from pathlib import Path

PATH_LABELS = {
    "llm": "LLM 호출 (첫 제출)",
    "cache": "판단 재사용 (재제출)",
    "fallback": "규칙 기반 폴백",
    "rule": "주변 물건 없음",
}
PATH_ORDER = ["llm", "cache", "fallback", "rule"]
FPS_TARGET = 60.0


def number(row, key):
    value = (row.get(key) or "").strip()
    return float(value) if value else None


def percentile(values, p):
    values = sorted(values)
    if not values:
        return None
    k = (len(values) - 1) * p / 100.0
    lo, hi = int(k), min(int(k) + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (k - lo)


def stats(values):
    return {
        "n": len(values),
        "mean": statistics.mean(values),
        "median": statistics.median(values),
        "p95": percentile(values, 95),
        "max": max(values),
    }


def load(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def summarize(rows, limit, markdown):
    out = []
    by_path = {}
    for row in rows:
        by_path.setdefault(row.get("path") or "unknown", []).append(row)
    paths = [p for p in PATH_ORDER if p in by_path] + sorted(p for p in by_path if p not in PATH_ORDER)

    out.append(f"측정 {len(rows)}회 · 기준: 제출 → 컵 하강 시작 {limit:.1f}초 이내")
    out.append("")
    out.append("## 1. 제출 → 컵 하강 시작 (플레이어가 기다리는 시간)")
    out.append("")
    out.append("| 경로 | 횟수 | 평균 | 중앙값 | 95% | 최대 | 기준 이내 |")
    out.append("|---|---|---|---|---|---|---|")
    for p in paths:
        values = [v for v in (number(r, "submitToDescentSeconds") for r in by_path[p]) if v is not None]
        if not values:
            continue
        s = stats(values)
        ok = sum(1 for v in values if v <= limit)
        out.append(f"| {PATH_LABELS.get(p, p)} | {s['n']} | {s['mean']:.2f}초 | {s['median']:.2f}초 | {s['p95']:.2f}초 | {s['max']:.2f}초 "
                   f"| {ok}/{s['n']} ({ok / s['n'] * 100:.0f}%) |")
    out.append("")

    out.append("## 2. 구간별 평균 (초)")
    out.append("")
    out.append("| 경로 | Unity 준비 | 왕복 | 서버 처리 | (그중 LLM) | 통신 | 대기 표시 유지 | 제출 → 응답 |")
    out.append("|---|---|---|---|---|---|---|---|")
    for p in paths:
        group = by_path[p]

        def mean(key):
            values = [v for v in (number(r, key) for r in group) if v is not None]
            return f"{statistics.mean(values):.2f}" if values else "-"

        out.append(f"| {PATH_LABELS.get(p, p)} | {mean('prepSeconds')} | {mean('roundTripSeconds')} | {mean('serverSeconds')} "
                   f"| {mean('llmSeconds')} | {mean('networkSeconds')} | {mean('holdSeconds')} | {mean('submitToResponseSeconds')} |")
    out.append("")
    out.append("- Unity 준비: 제출 클릭 → 서버로 전송 (Region 추출, 장면 직렬화)")
    out.append("- 왕복: 전송 → 응답 수신 = 서버 처리 + 통신")
    out.append("- 대기 표시 유지: 응답 수신 → 컵 하강 시작. 대기 문구를 최소 1초 보여 주는 설정(minWaitingStatusSeconds) 때문에, "
               "응답이 1초 안에 오면 1초까지 기다린다.")
    out.append("")

    fps_rows = [r for r in rows if number(r, "dragFrames") and number(r, "dragFpsAvg") is not None]
    out.append("## 3. 드래그 중 프레임률")
    out.append("")
    if fps_rows:
        frames = sum(number(r, "dragFrames") for r in fps_rows)
        # 전체 평균 FPS = 전체 프레임 수 / 전체 시간 (제출 간 구간별 평균을 프레임 수로 가중)
        seconds = sum(number(r, "dragFrames") / number(r, "dragFpsAvg") for r in fps_rows if number(r, "dragFpsAvg"))
        lows = [number(r, "dragFps1PctLow") for r in fps_rows if number(r, "dragFps1PctLow") is not None]
        below = sum(1 for r in fps_rows if number(r, "dragFpsAvg") < FPS_TARGET)
        out.append(f"- 측정 구간 {len(fps_rows)}개, 프레임 {int(frames)}개")
        out.append(f"- 평균 {frames / seconds:.1f} FPS · 구간 평균의 최저 {min(number(r, 'dragFpsAvg') for r in fps_rows):.1f} FPS · "
                   f"1% low 최저 {min(lows):.1f} FPS")
        out.append(f"- 구간 평균이 {FPS_TARGET:.0f} FPS 미만인 구간: {below}/{len(fps_rows)}")
    else:
        out.append("- 기록 없음 (드래그 중 프레임이 기록되지 않았다)")
    out.append("")
    out.append("측정 환경(Unity Editor / 빌드, PC 사양)을 결과서에 함께 적는다. Editor는 빌드보다 프레임률이 낮게 나온다.")

    text = "\n".join(out)
    if not markdown:
        text = text.replace("## ", "")
    return text


def main():
    parser = argparse.ArgumentParser(description="latency_results.csv 요약")
    parser.add_argument("files", nargs="*", default=["latency_results.csv"],
                        help="하나 이상 (사용자 테스트: Builds/Windows/latency_results_P*.csv)")
    parser.add_argument("--limit", type=float, default=3.0, help="제출 → 컵 하강 시작 기준 (초, 기본 3.0)")
    parser.add_argument("--markdown", action="store_true", help="결과서에 붙일 마크다운 제목 유지")
    args = parser.parse_args()

    rows = []
    for name in args.files or ["latency_results.csv"]:
        path = Path(name)
        if not path.exists():
            sys.exit(f"{path}가 없습니다. Unity에서 스테이지를 플레이해 제출하면 프로젝트 폴더에 생성됩니다.")
        rows += load(path)
    if not rows:
        sys.exit("측정 기록이 없습니다.")
    print(summarize(rows, args.limit, args.markdown))


if __name__ == "__main__":
    main()
