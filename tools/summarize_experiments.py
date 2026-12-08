"""PLACEMENT_LOG_FILE로 남긴 실험 기록(JSONL)을 조건별, 거리별로 요약한다.

사용: python tools/summarize_experiments.py experiment_logs/run1.jsonl [--bin 0.1]
조건(방식, 모델, temperature, ablation, variant)마다, 가장 가까운 객체까지의 거리를 --bin 간격으로 묶어
안전 점수 평균/최소/최대, 별점 분포, 거리 판단·위험도 분포를 표로 출력한다. 읽기 전용이다.
물건별 판단 방식(기본) 기록은 '목표 구역 자리'에서 가장 가까운 물건까지의 거리로 묶고(컵이 구역 밖으로 가도 같은 배치끼리 묶이도록),
물건별 판단 분포(위험·필요 거리)와 평균 LLM 응답 시간을 함께 보여 준다.
"""
import argparse
import json
import math
import os
import sys
from collections import Counter, defaultdict


def load(path):
    rows = []
    if not os.path.isfile(path):
        sys.exit(f"기록 파일을 찾을 수 없습니다: {os.path.abspath(path)}\n"
                 "서버를 실행한 창에서 PLACEMENT_LOG_FILE을 설정했는지, 설정 후 평가(Submit)를 1회 이상 했는지 확인하세요.\n"
                 "서버 접속 로그의 'Experiment log:' 줄에 경로가 표시되어야 합니다.")
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                print(f"[경고] {n}번째 줄을 건너뜁니다 (JSON 오류)", file=sys.stderr)
    return rows


def condition(row):
    mode = row.get("mode", "per-candidate")
    return (f"mode={mode} model={row.get('model')} temp={row.get('temperature')} "
            f"ablation={','.join(row.get('ablation') or []) or '-'} variant={','.join(row.get('variant') or []) or '-'}"
            f" prompt={(row.get('fingerprint') or '-').split()[0]}")     # 같은 조건이라도 프롬프트(판단 방식)가 다르면 따로 묶는다


def bucket(distance, size):
    return round(math.floor(distance / size + 0.5) * size, 3)      # 반올림(0.5는 올림). 파이썬 round()의 짝수 반올림 회피


def object_key(name):
    """'Phone_01(Clone)' -> 'Phone' (같은 종류의 물건끼리 판단 분포를 묶는다)."""
    base = (name or "").replace("(Clone)", "")
    return base.split("_")[0] if "_" in base else base


def context_label(row):
    """'Office/Working'. 맥락을 기록하기 전의 기록은 '-'."""
    ctx = row.get("context") or {}
    return f"{ctx.get('spatialContext') or '-'}/{ctx.get('activityContext') or '-'}" if ctx else "-"


def reference_distance(row):
    """묶음 기준 거리. 물건별 판단 방식이면 목표 구역 자리에서 가장 가까운 물건, 아니면 선택 자리에서 가장 가까운 물건."""
    zone = row.get("zoneBest")
    if zone and zone.get("objects"):
        return min(o["distance"] for o in zone["objects"])
    nearest = row.get("nearest") or []
    return nearest[0]["distance"] if nearest else None


def judgment_distribution(rows):
    """물건 종류별 (위험·필요 거리) 판단 횟수."""
    dist = defaultdict(Counter)
    for r in rows:
        for j in r.get("objectJudgments") or []:
            dist[object_key(j["name"])][f"{j['risk']}/{j['requiredClearance']}"] += 1
    return dist


def factor_distribution(rows):
    """다요인 판단: 물건 종류별 (위험 종류·작업 공간) 횟수와 컵의 가장자리 민감도 횟수. 이전 기록(거리만)은 빠진다."""
    dist, edge = defaultdict(Counter), Counter()
    for r in rows:
        for j in r.get("objectJudgments") or []:
            if "workArea" in j:
                dist[object_key(j["name"])][f"{j['hazardType']}/{j['workArea']}"] += 1
        if r.get("targetJudgment"):
            edge[r["targetJudgment"]["edgeSensitivity"]] += 1
    return dist, edge


def relation_distribution(rows):
    """함께 쓰는 관계 (affordance 변형): 물건 종류별 relation 횟수와, 다수결 전 개별 호출 관계의 만장일치 수."""
    dist, unanimous, total = defaultdict(Counter), 0, 0
    for r in rows:
        for j in r.get("objectJudgments") or []:
            if "relation" in j:
                dist[object_key(j["name"])][j["relation"]] += 1
        for votes in (r.get("relationVotes") or {}).values():
            if len(votes) >= 2:
                total += 1
                unanimous += len(set(votes)) == 1
    return dist, unanimous, total


def context_fit_distribution(rows):
    """맥락 적합도 (context-score 변형): 물건 종류별 contextFit 횟수, 개별 호출 만장일치, 점수 구조 효과.
    effect: (같은 판단으로 기존 점수 구조였다면 다른 자리를 골랐을 제출 수, 하드 제약으로 제외된 후보가 있던 제출 수, 기록 수)"""
    dist, unanimous, total = defaultdict(Counter), 0, 0
    changed = excluded = scored = 0
    for r in rows:
        for j in r.get("objectJudgments") or []:
            if "contextFit" in j:
                dist[object_key(j["name"])][j["contextFit"]] += 1
        for votes in (r.get("contextVotes") or {}).values():
            if len(votes) >= 2:
                total += 1
                unanimous += len(set(votes)) == 1
        if "contextScore" in r:
            scored += 1
            changed += r.get("safetyOnlyBest") not in (None, r.get("selectedRegionId"))
            excluded += (r.get("excludedCount") or 0) > 0
    return dist, unanimous, total, (changed, excluded, scored)


def vote_distribution(rows):
    """다수결 전 개별 호출 판단 분포와 만장일치 수 (물건 x 제출 단위). 호출이 1번인 기록은 제외."""
    dist, unanimous, total = defaultdict(Counter), 0, 0
    for r in rows:
        for name, votes in (r.get("judgmentVotes") or {}).items():
            if len(votes) < 2:
                continue
            dist[object_key(name)].update(votes)
            total += 1
            unanimous += len(set(votes)) == 1
    return dist, unanimous, total


def fmt_counter(counter):
    return " ".join(f"{k}x{v}" for k, v in sorted(counter.items(), key=lambda kv: str(kv[0]))) or "-"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("logfile")
    parser.add_argument("--bin", type=float, default=0.1, help="거리 묶음 간격(m), 기본 0.1")
    parser.add_argument("--stage", type=int, help="이 스테이지 번호(stageId)의 기록만 집계")
    args = parser.parse_args()

    groups = defaultdict(lambda: defaultdict(list))
    for row in load(args.logfile):
        if args.stage is not None and row.get("stageId") != args.stage:
            continue
        key = bucket(reference_distance(row), args.bin) if reference_distance(row) is not None else None
        groups[condition(row)][key].append(row)

    for cond, buckets in groups.items():
        print(f"\n== {cond}")
        rows = [r for b in buckets.values() for r in b]
        zoned = [r for r in rows if r.get("insideTargetZone") is not None]
        checked = [r for r in rows if "selectedIsLLMBest" in r]
        summary = []
        if zoned:
            summary.append(f"구역 안 선택 {sum(1 for r in zoned if r['insideTargetZone'])}/{len(zoned)}")
        if checked:
            summary.append(f"LLM 후보 채점 최고점과 선택 일치 {sum(1 for r in checked if r['selectedIsLLMBest'])}/{len(checked)}")
        corrected = [r for r in rows if "selectionCorrected" in r]
        if corrected:
            summary.append(f"선택 보정 {sum(1 for r in corrected if r['selectionCorrected'])}/{len(corrected)}")
        judged = [r for r in rows if "judgmentContradictions" in r]
        if judged:
            summary.append(f"판단-점수 모순 있는 평가 {sum(1 for r in judged if r['judgmentContradictions'])}/{len(judged)}")
        called = [r for r in rows if (r.get("llm") or {}).get("seconds") is not None and not r["llm"].get("cached")]
        cached = sum(1 for r in rows if (r.get("llm") or {}).get("cached"))
        if cached:
            summary.append(f"판단 재사용(캐시) {cached}/{len(rows)}")
        seconds = [r["llm"]["seconds"] for r in called]
        if seconds:
            outs = [r["llm"].get("outputTokens") for r in called if r["llm"].get("outputTokens") is not None]
            summary.append(f"LLM 응답 평균 {sum(seconds) / len(seconds):.2f}초 (최대 {max(seconds):.2f}초"
                           + (f", 출력 평균 {sum(outs) / len(outs):.0f} 토큰)" if outs else ")"))
        if summary:
            print("   " + " | ".join(summary))
        dist = judgment_distribution(rows)
        if dist:
            print("   물건별 판단(위험/필요 거리): " + " | ".join(
                f"{name} {fmt_counter(c)}" for name, c in sorted(dist.items())))
        factors, edges = factor_distribution(rows)
        if factors:
            print("   물건별 위험 종류/작업 공간: " + " | ".join(f"{name} {fmt_counter(c)}" for name, c in sorted(factors.items()))
                  + (f" || 컵 가장자리 민감도 {fmt_counter(edges)}" if edges else ""))
        relations, rel_unanimous, rel_voted = relation_distribution(rows)
        if relations:
            near_hits = sum(1 for r in rows if r.get("near"))
            print("   물건별 함께 쓰는 관계: " + " | ".join(f"{name} {fmt_counter(c)}" for name, c in sorted(relations.items()))
                  + (f" (관계 만장일치 {rel_unanimous}/{rel_voted})" if rel_voted else "")
                  + f" || 선택 자리가 함께 쓰는 물건에서 멀어 감점된 제출 {near_hits}/{len(rows)}")
        fits, fit_unanimous, fit_voted, (fit_changed, fit_excluded, fit_scored) = context_fit_distribution(rows)
        if fits:
            print("   물건별 맥락 적합도: " + " | ".join(f"{name} {fmt_counter(c)}" for name, c in sorted(fits.items()))
                  + (f" (만장일치 {fit_unanimous}/{fit_voted})" if fit_voted else ""))
            print(f"   맥락 점수로 선택 자리가 바뀐 제출 {fit_changed}/{fit_scored} (같은 판단, 기존 점수 구조 대비) | "
                  f"하드 제약으로 제외된 후보가 있던 제출 {fit_excluded}/{fit_scored}")
        votes, unanimous, voted = vote_distribution(rows)
        if voted:
            print(f"   다수결 전 개별 호출 판단: " + " | ".join(f"{name} {fmt_counter(c)}" for name, c in sorted(votes.items()))
                  + f" (만장일치 {unanimous}/{voted})")
        stages = sorted({r.get("stageId") for r in rows if r.get("objectJudgments")}, key=str)
        if len(stages) > 1:                                    # 같은 물건의 판단이 스테이지(함께 있는 물건)마다 다른지
            for stage in stages:
                stage_rows = [r for r in rows if r.get("stageId") == stage]
                stage_dist = judgment_distribution(stage_rows)
                stage_votes, stage_unanimous, stage_voted = vote_distribution(stage_rows)
                vote_text = (" || 개별 호출: " + " | ".join(f"{name} {fmt_counter(c)}" for name, c in sorted(stage_votes.items()))
                             + f" (만장일치 {stage_unanimous}/{stage_voted})") if stage_voted else ""
                print(f"     Stage {stage}: " + " | ".join(
                    f"{name} {fmt_counter(c)}" for name, c in sorted(stage_dist.items())) + vote_text)
        contexts = sorted({context_label(r) for r in rows if r.get("objectJudgments")})
        if len(contexts) > 1:                                  # 같은 물건의 판단이 맥락(SpatialContext)마다 다른지
            for ctx in contexts:
                ctx_rows = [r for r in rows if context_label(r) == ctx]
                print(f"     맥락 {ctx} (n={len(ctx_rows)}): " + " | ".join(
                    f"{name} {fmt_counter(c)}" for name, c in sorted(judgment_distribution(ctx_rows).items())))
                ctx_factors, _ = factor_distribution(ctx_rows)
                if ctx_factors:
                    print(f"       위험 종류/작업 공간: " + " | ".join(f"{name} {fmt_counter(c)}" for name, c in sorted(ctx_factors.items())))
                ctx_fits, _, _, _ = context_fit_distribution(ctx_rows)
                if ctx_fits:
                    print(f"       맥락 적합도: " + " | ".join(f"{name} {fmt_counter(c)}" for name, c in sorted(ctx_fits.items())))
                ctx_relations, _, _ = relation_distribution(ctx_rows)
                if ctx_relations:
                    print(f"       함께 쓰는 관계: " + " | ".join(f"{name} {fmt_counter(c)}" for name, c in sorted(ctx_relations.items())))
        if any(r.get("zoneBest") for r in rows):
            print("   (거리·안전·판단 열은 목표 구역 자리 기준: 구역 안 대표점에서 가장 가까운 물건)")
        print(f"{'거리(m)':>8} {'실제 범위(m)':>13} {'n':>3} {'안전 평균':>8} {'최소':>5} {'최대':>5}  {'별':<14} {'거리 판단':<28} {'위험도':<9} 안전 점수(실행 순)")
        for key in sorted(buckets, key=lambda k: (k is None, k)):
            rows = buckets[key]
            # 물건별 판단 방식은 목표 구역 자리의 안전 점수 (컵이 구역 밖으로 간 경우에도 구역 안이 얼마였는지)
            safety = [r["zoneBest"]["safety"] if r.get("zoneBest") else r["obstacleSafetyScore"] for r in rows]
            levels = Counter(a["level"] for r in rows for a in (r.get("distanceAssessment") or [])
                             if r.get("nearest") and a["name"] == r["nearest"][0]["name"])
            if not levels:   # 물건별 판단 방식: 가장 가까운 물건의 필요 거리 판단
                levels = Counter(j["requiredClearance"] for r in rows for j in (r.get("objectJudgments") or [])
                                 if r.get("zoneBest") and r["zoneBest"].get("objects")
                                 and j["name"] == min(r["zoneBest"]["objects"], key=lambda o: o["distance"])["name"])
            risks = Counter(a["risk"] for r in rows for a in (r.get("riskAssessment") or [])
                            if r.get("nearest") and a["name"] == r["nearest"][0]["name"])
            if any(r.get("zoneBest") for r in rows):
                risks = Counter(j["risk"] for r in rows for j in (r.get("objectJudgments") or [])
                                if r.get("zoneBest") and r["zoneBest"].get("objects")
                                and j["name"] == min(r["zoneBest"]["objects"], key=lambda o: o["distance"])["name"])
            label = "없음" if key is None else f"{key:.2f}"
            actual = [reference_distance(r) for r in rows if reference_distance(r) is not None]
            span = "-" if not actual else (f"{min(actual):.2f}" if min(actual) == max(actual) else f"{min(actual):.2f}~{max(actual):.2f}")
            print(f"{label:>8} {span:>13} {len(rows):>3} {sum(safety) / len(safety):>8.1f} {min(safety):>5.0f} {max(safety):>5.0f}  "
                  f"{fmt_counter(Counter(r['stars'] for r in rows)):<14} {fmt_counter(levels):<28} {fmt_counter(risks):<9} "
                  f"{' '.join(f'{v:g}' for v in safety)}")


if __name__ == "__main__":
    main()
