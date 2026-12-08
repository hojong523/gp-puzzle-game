"""
tools/replay_experiments.py
- 같은 장면(배치)을 여러 조건으로 다시 평가해 조건끼리 공정하게 비교한다.
  사람이 조건마다 다시 플레이하면 배치가 달라지므로, 한 번 플레이한 장면을 그대로 재사용한다.
- 입력: PLACEMENT_LOG_SCENE=1 로 기록한 실험 기록(JSONL). 장면 데이터("scene")가 있는 줄만 쓴다.
- 조건마다 서버의 평가 흐름(evaluate_puzzle_stage_with_llm)을 그대로 실행한다. LLM을 실제로 호출한다 (API 비용).
  판단 캐시와 다수결은 게임과 같다: 조건 안에서 같은 물건 구성은 첫 판단을 재사용하고, 조건이 바뀌면 캐시를 비운다.
- 출력: 재평가 기록(JSONL, 기본 <입력>_replay.jsonl)과 장면별·조건별 비교표.
  출력 기록은 tools/summarize_experiments.py로도 요약할 수 있다 (조건별로 따로 묶인다).

조건 이름:
  multi        다요인 판단 + 총점 0.3/0.7 (hojong 기본, PLACEMENT_PROMPT_VARIANT=multi-factor)
  distance     이전 판단 (PLACEMENT_PROMPT_VARIANT=distance-only)
  no-context   다요인 판단 + 공간 맥락 제거 (PLACEMENT_ABLATION=context)
  no-semantic  다요인 판단 + 물건 속성 제거 (PLACEMENT_ABLATION=semantic)
  affordance   다요인 판단 + 함께 쓰는 관계 (PLACEMENT_PROMPT_VARIANT=affordance)
  affordance-no-context  함께 쓰는 관계 + 공간 맥락 제거 (맥락이 관계 판단을 바꾸는지 비교)
  context-score  맥락 적합도 + 하드 제약 + 가중합 0.3/0.5/0.2 (PLACEMENT_PROMPT_VARIANT=context-score)
  context-score-no-context  맥락 적합도 방식 + 공간 맥락 제거
  safety-first  안전 우선: 정책 거리 밖 후보만 선택 (이 브랜치 기본, PLACEMENT_PROMPT_VARIANT=safety-first, D는 PLACEMENT_SAFETY_DISTANCE)
  safety-first-no-context  안전 우선 + 공간 맥락 제거
  default      이 브랜치의 기본 (안전 우선 + 점수 쌓기)
  ontology     기본 + 온톨로지 사실(물건 분류·관계)을 LLM 입력에 붙임 (PLACEMENT_PROMPT_VARIANT=ontology-facts)
  usage-separate  기본 + "쓰임과 위험 정도는 별개" 문장 (PLACEMENT_PROMPT_VARIANT=usage-separate)
  risk-no-context  기본 + 위험 판단 호출에서 활동 문장을 빼고 작업 공간은 맥락 판단 호출에서 (PLACEMENT_PROMPT_VARIANT=risk-no-context)
  직접 지정    "variant=distance-only;ablation=context" 형식 (값 여러 개는 +로: ablation=context+semantic)

--stage-context: 기록된 장면의 공간 맥락(spatialContext, activityContext)을 지금 StageData의 값으로 바꿔 평가한다.
  (StageCatalog 순서 = stageId. 맥락 문장을 바꾼 뒤 다시 플레이하지 않고 같은 장면으로 비교할 때 쓴다)

사용: python tools/replay_experiments.py experiment_logs/run_scene.jsonl [--conditions multi,distance,no-context] [--stage 7] [--limit 10]
"""
import argparse
import asyncio
import json
import os
import sys
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

PRESETS = {
    "multi": {"variant": "multi-factor", "ablation": ""},
    "distance": {"variant": "distance-only", "ablation": ""},
    "no-context": {"variant": "multi-factor", "ablation": "context"},
    "no-semantic": {"variant": "multi-factor", "ablation": "semantic"},
    "affordance": {"variant": "affordance", "ablation": ""},
    "affordance-no-context": {"variant": "affordance", "ablation": "context"},
    "context-score": {"variant": "context-score", "ablation": ""},
    "context-score-no-context": {"variant": "context-score", "ablation": "context"},
    "safety-first": {"variant": "safety-first", "ablation": ""},
    "safety-first-no-context": {"variant": "safety-first", "ablation": "context"},
    "default": {"variant": "", "ablation": ""},
    "ontology": {"variant": "ontology-facts", "ablation": ""},
    "usage-separate": {"variant": "usage-separate", "ablation": ""},
    "risk-no-context": {"variant": "risk-no-context", "ablation": ""},
}
DEFAULT_CONDITIONS = "multi,distance,no-context,no-semantic"


def parse_condition(text: str) -> tuple:
    """'multi' 또는 'variant=...;ablation=...' -> (이름, {"variant", "ablation"})."""
    text = text.strip()
    if text in PRESETS:
        return text, dict(PRESETS[text])
    spec = {"variant": "", "ablation": ""}
    for part in text.split(";"):
        if "=" not in part:
            raise ValueError(f"알 수 없는 조건: {text} (예: multi, distance, variant=distance-only;ablation=context)")
        key, value = (s.strip() for s in part.split("=", 1))
        if key not in spec:
            raise ValueError(f"조건 키는 variant, ablation만 쓸 수 있습니다: {key}")
        spec[key] = value.replace("+", ",")
    return text, spec


def load_scenes(path: str, stage=None, limit=None) -> list:
    rows = []
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                print(f"[경고] {n}번째 줄을 건너뜁니다 (JSON 오류)", file=sys.stderr)
                continue
            if not row.get("scene") or row.get("replay"):
                continue
            if stage is not None and row.get("stageId") != stage:
                continue
            rows.append(row)
    return rows[:limit] if limit else rows


def stage_contexts() -> dict:
    """{stageId: (spatialContext, activityContext)} — StageCatalog 순서(1부터)대로 StageData 에셋에서 읽는다."""
    import importlib.util
    import re
    spec = importlib.util.spec_from_file_location("check_stages", os.path.join(ROOT, "tools", "check_stages.py"))
    cs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cs)
    guids = cs.guid_index()
    catalog = cs.read(os.path.join(ROOT, "Assets", "_Project", "Resources", "StageCatalog.asset"))
    paths = [guids[g] for g in re.findall(r"- \{fileID: 11400000, guid: ([0-9a-f]{32}), type: 2\}", catalog)]

    def value(text, key):
        m = re.search(rf"^  {key}: (.*)$", text, re.M)
        if not m:
            return ""
        raw = m.group(1).strip()
        if raw.startswith('"') and raw.endswith('"'):
            raw = raw[1:-1].encode("ascii", "backslashreplace").decode("unicode_escape")
        return raw

    out = {}
    for number, path in enumerate(paths, 1):
        text = cs.read(path)
        out[number] = (value(text, "spatialContext"), value(text, "activityContext"))
    return out


def with_stage_context(rows: list, contexts: dict) -> list:
    """장면의 공간 맥락을 StageData 값으로 바꾼 사본. 해당 스테이지 값이 없으면 장면 그대로."""
    out = []
    for row in rows:
        ctx = contexts.get(row.get("stageId"))
        if not ctx or not (ctx[0] or ctx[1]):
            out.append(row)
            continue
        scene = dict(row["scene"])
        meta = dict(scene.get("meta") or {})
        meta["spatialContext"], meta["activityContext"] = ctx
        scene["meta"] = meta
        out.append({**row, "scene": scene, "_stageContext": True})
    return out


def _apply_env(spec: dict) -> dict:
    saved = {k: os.environ.get(k) for k in ("PLACEMENT_PROMPT_VARIANT", "PLACEMENT_ABLATION", "PLACEMENT_LOG_FILE", "PLACEMENT_LOG_SCENE")}
    for key, env in (("variant", "PLACEMENT_PROMPT_VARIANT"), ("ablation", "PLACEMENT_ABLATION")):
        if spec[key]:
            os.environ[env] = spec[key]
        else:
            os.environ.pop(env, None)
    os.environ.pop("PLACEMENT_LOG_SCENE", None)       # 재평가 기록에는 장면을 다시 넣지 않는다
    return saved


def _restore_env(saved: dict) -> None:
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


def run_replay(rows: list, conditions: list, out_path: str, verbose: bool = False) -> dict:
    """조건마다 모든 장면을 다시 평가한다. 반환: {조건 이름: [결과 dict 또는 None(실패), ...]} (rows 순서).
    LLM 클라이언트가 이벤트 루프 하나에서만 쓰이도록 전체를 한 번의 asyncio.run으로 실행한다."""
    return asyncio.run(_run_all(rows, conditions, out_path, verbose))


async def _run_all(rows: list, conditions: list, out_path: str, verbose: bool) -> dict:
    import evaluator

    diagnostics = evaluator.DIAGNOSTICS_ENABLED
    evaluator.DIAGNOSTICS_ENABLED = verbose
    try:
        return await _run_conditions(evaluator, rows, conditions, out_path)
    finally:
        evaluator.DIAGNOSTICS_ENABLED = diagnostics


async def _run_conditions(evaluator, rows: list, conditions: list, out_path: str) -> dict:
    results = {}
    for name, spec in conditions:
        saved = _apply_env(spec)
        os.environ["PLACEMENT_LOG_FILE"] = out_path
        evaluator.reset_hint_state()                  # 판단 캐시·힌트 상태를 조건마다 비운다
        print(f"[Replay] 조건 {name}: 장면 {len(rows)}개 평가 중 ({evaluator.prompt_fingerprint()})")
        out = []
        try:
            for i, row in enumerate(rows):
                evaluator.REPLAY_TAG.clear()
                if row.get("_stageContext"):
                    evaluator.REPLAY_TAG["sceneContext"] = "stage"       # 맥락을 지금 StageData 값으로 바꿔 평가
                evaluator.REPLAY_TAG.update(condition=name, index=i, source=row.get("timestamp"),
                                            sourcePrompt=(row.get("fingerprint") or "").split(" ")[0])
                try:
                    out.append(await evaluator.evaluate_puzzle_stage_with_llm(dict(row["scene"])))
                except Exception as e:  # noqa: BLE001 - 한 장면의 실패가 전체를 멈추지 않게
                    print(f"[Replay]   장면 {i} 실패: {e}")
                    out.append(None)
        finally:
            evaluator.REPLAY_TAG.clear()
            _restore_env(saved)
        results[name] = out
    return results


def _zone_safety(result) -> str:
    return "-" if result is None else f"{result['metrics']['obstacleSafetyScore']:.0f}"


def describe(rows: list, results: dict) -> list:
    """장면별 비교표와 조건별 요약 줄."""
    names = list(results)
    lines = ["", "== 장면별 결과 (별 / 구역 안 여부 / 선택 자리 안전 점수)"]
    header = f"{'#':>3} {'stage':>5} {'원래':>6} " + " ".join(f"{n:>16}" for n in names)
    lines.append(header)
    differ = 0
    for i, row in enumerate(rows):
        cells, outcomes = [], set()
        for n in names:
            r = results[n][i]
            if r is None:
                cells.append(f"{'실패':>16}")
                continue
            inside = "안" if r["isTargetReached"] else "밖"
            cells.append(f"{r['stars']}★ {inside} {_zone_safety(r):>4}".rjust(16))
            outcomes.add((r["stars"], r["isTargetReached"]))
        if len(outcomes) > 1:
            differ += 1
        original = f"{row.get('stars', '-')}★"
        lines.append(f"{i:>3} {row.get('stageId', '-'):>5} {original:>6} " + " ".join(cells))
    lines.append("")
    lines.append("== 조건별 요약")
    for n in names:
        ok = [r for r in results[n] if r is not None]
        inside = sum(r["isTargetReached"] for r in ok)
        stars = Counter(r["stars"] for r in ok)
        mean_total = sum(r["totalScore"] for r in ok) / len(ok) if ok else 0.0
        star_text = " ".join(f"{s}★x{stars[s]}" for s in sorted(stars))
        lines.append(f"   {n:<16} 구역 안 {inside}/{len(ok)} | 별 {star_text or '-'} | 총점 평균 {mean_total:.1f}"
                     + (f" | 실패 {len(results[n]) - len(ok)}" if len(ok) < len(results[n]) else ""))
    lines.append(f"   조건에 따라 결과(별·구역 안 여부)가 달라진 장면: {differ}/{len(rows)}")
    base = names[0]
    for n in names[1:]:                                  # 첫 조건 대비 선택 자리(Region)가 바뀐 장면 수
        pairs = [(a, b) for a, b in zip(results[base], results[n]) if a is not None and b is not None]
        changed = sum(1 for a, b in pairs if a["selectedRegionId"] != b["selectedRegionId"])
        lines.append(f"   {base} 대비 {n}: 선택 자리가 바뀐 장면 {changed}/{len(pairs)}")
    by_stage = defaultdict(lambda: defaultdict(list))
    for n in names:
        for row, r in zip(rows, results[n]):
            if r is not None:
                by_stage[row.get("stageId")][n].append(r["stars"])
    lines.append("")
    lines.append("== 스테이지별 평균 별 (조건 순서: " + ", ".join(names) + ")")
    for stage in sorted(by_stage, key=lambda s: (s is None, s)):
        lines.append(f"   Stage {stage}: " + " | ".join(
            f"{n} {sum(v) / len(v):.2f}" for n in names for v in [by_stage[stage][n]] if v))
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("log", help="PLACEMENT_LOG_SCENE=1로 기록한 실험 기록 (JSONL)")
    parser.add_argument("--conditions", default=DEFAULT_CONDITIONS,
                        help=f"쉼표로 구분한 조건 (기본 {DEFAULT_CONDITIONS})")
    parser.add_argument("--out", help="재평가 기록 파일 (기본 <입력>_replay.jsonl)")
    parser.add_argument("--stage", type=int, help="이 스테이지의 장면만")
    parser.add_argument("--limit", type=int, help="앞에서부터 이 개수의 장면만 (비용 확인용)")
    parser.add_argument("--verbose", action="store_true", help="평가마다 서버 진단 로그([Diag])를 출력")
    parser.add_argument("--stage-context", action="store_true",
                        help="장면의 공간 맥락을 지금 StageData의 spatialContext·activityContext로 바꿔 평가")
    parser.add_argument("--append", action="store_true", help="재평가 기록 파일을 비우지 않고 뒤에 이어 쓴다 (기본: 새로 씀)")
    args = parser.parse_args()

    try:
        import evaluator  # noqa: F401 - 서버 패키지(openai, dotenv 등)가 설치된 환경인지 먼저 확인
    except ModuleNotFoundError as e:
        print(f"서버 패키지를 찾을 수 없습니다 ({e.name}). 서버와 같은 가상환경에서 실행하세요: "
              "venv\\Scripts\\activate (macOS/Linux: source venv/bin/activate)")
        sys.exit(1)

    conditions = [parse_condition(c) for c in args.conditions.split(",") if c.strip()]
    rows = load_scenes(args.log, args.stage, args.limit)
    if not rows:
        print("장면 데이터가 있는 기록이 없습니다. 서버를 PLACEMENT_LOG_SCENE=1로 실행해 플레이한 기록이 필요합니다.")
        return
    if args.stage_context:
        contexts = stage_contexts()
        rows = with_stage_context(rows, contexts)
        print("공간 맥락을 StageData 값으로 바꿔 평가합니다:")
        for number in sorted(contexts):
            print(f"   Stage {number}: {contexts[number][0]} / {contexts[number][1]}")
    out_path = args.out or os.path.splitext(args.log)[0] + "_replay.jsonl"
    print(f"장면 {len(rows)}개 x 조건 {len(conditions)}개 -> {out_path}")
    if not args.append and os.path.exists(out_path):
        os.remove(out_path)        # 이전 재평가(예: --limit 시험 실행)의 기록이 요약에 섞이지 않게 한다
    results = run_replay(rows, conditions, out_path, args.verbose)
    for line in describe(rows, results):
        print(line)
    print(f"\n자세한 판단 분포: python tools\\summarize_experiments.py {out_path}")


if __name__ == "__main__":
    main()
