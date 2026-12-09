"""
tools/check_stages.py
- 스테이지 설계 검증: StageCatalog 순서대로 각 스테이지에서 '가장 엄격한 판단'을 가정해도 3★가 가능한지 계산한다.
  * 물건 크기: 프리팹 BoxCollider(정육면체 Scale) 크기. 목표 구역: StageData의 targetZoneCenterXZ (0.4 x 0.4 m).
  * 컵 자리(대표점): 구역 안의 격자점(X = 0.74 - 0.4k, Z = 0.01 + 0.4k, 이전 로그 기준 추정).
  * 판단 가정 (worst): 전자기기·액체 용기 = 위험 높음/1.0 m, 그 외 = 위험 중간/0.6 m.  --strict: 모든 물건 위험 높음/1.0 m.
  * 물건끼리 겹치지 않고 테이블 안, 목표 구역 밖에 놓이는 배치를 무작위로 찾아 최고 안전 점수를 구한다 (서버 규칙과 같은 식).
  * 고정 물건(StageData.fixedObjects): 자리를 차지하고 감점에도 들어간다 (플레이어가 옮길 수 없음).
  * 다요인 판단(기본) 가정: 작업 공간 = 노트북·태블릿·펼친 노트·식기 트레이 넓게, 책·필통 조금 (--strict: 모든 물건 넓게),
    컵의 가장자리 민감도 높음. 플레이어 물건은 0/90/180/270도 중 무작위로 돌린다 (작업 공간 방향).
    --distance-only: 이전 판단(거리만)으로 계산.
  * --affordance: 함께 쓰는 관계(PLACEMENT_PROMPT_VARIANT=affordance)도 가정한다. 맥락별로 컵과 함께 쓰는 물건
    (식사: 식기 트레이 / 업무: 노트북·태블릿 / 공부: 펼친 노트·책)이 필요 거리 + 물건 절반 + 0.35 m보다 멀면 최대 20점 감점.
    함께 쓰는 물건이 여럿이면 가장 가까운 것(감점이 가장 작은 것) 하나만 반영한다.
  * --context-score [--weights 0.3,0.5,0.2]: 맥락 적합도 방식(PLACEMENT_PROMPT_VARIANT=context-score)을 가정한다.
    맥락별 판단 가정: 식사(트레이 바로 옆 끌림, 노트북·태블릿 피함) / 업무(노트북·태블릿 손 닿는 곳 끌림) /
    공부(노트·책 손 닿는 곳 끌림). 총점 = 근접도·안전·맥락 적합도 가중합. 위험 높음 물건이 필요 거리 절반 안이면 그 배치는 실패.
  * --safety-first [--safety-distance 0.8]: 안전 우선 방식(이 브랜치 기본)을 가정한다. 정책 관계의 물건(ontology.py, 전기 물건)이 컵 자리에서
    정책 거리 D보다 가까운 배치는 허용되지 않는다(배치 불가). 허용 배치 안에서 총점 = 근접도·안전(전자기기 제외)·맥락 적합도 가중합.
    전자기기의 끌림 범위는 D 바깥에서 시작한다. 맥락 판단 가정은 --context-score와 같다.
  * 작업 공간은 물건을 돌려도 플레이어 쪽(-Z)에 둔다. 안전 우선 방식에서는 플레이어 물건의 가장자리 감점(최대 15점)도 뺀다.
    --edge-inset 0.1: 플레이어 물건을 가장자리에서 0.1 m 안쪽에만 놓는다 (감점이 전혀 없는 배치만).
- 결과: 스테이지마다 맥락, 최고 총점과 3★(85점) 가능 여부. 구역 안 대표점이 없으면 경고.
  고정 물건의 감점이 구역 대표점에서 5점을 넘으면 경고한다 (실패 힌트가 옮길 수 없는 물건을 가리킬 수 있음).

사용: python tools/check_stages.py [--strict] [--trials 40000]
"""
import argparse
import math
import os
import random
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TABLE_X, TABLE_Z = 1.0, 0.6                    # 테이블 반폭 (2.0 x 1.2 m)
OBJECT_EDGE_SAFE, OBJECT_EDGE_POINTS = 0.1, 15.0   # evaluator.OBJECT_EDGE_SAFE_M, OBJECT_EDGE_POINTS
ZONE = 0.4
GRID_X = [0.74 - 0.4 * k for k in range(5)]
GRID_Z = [0.01 + 0.4 * k for k in (-1, 0, 1)]
ELECTRONIC = {"Laptop", "Phone", "OfficePhone", "Headphones", "Mouse", "Tablet", "PowerStrip"}
OBJECT_TYPES = ["Table", "Laptop", "CoffeeCup", "Book", "Mouse", "Plant", "Folder", "Headphones", "Phone", "OfficePhone",
                "Plate", "Cushion", "Unknown", "Tablet", "PowerStrip", "OpenNotebook", "PencilCase", "Tumbler"]
CLEARANCE = {"none": 0.0, "small": 0.3, "medium": 0.6, "large": 1.0}
WORK_DEPTH = {"none": 0.0, "small": 0.2, "large": 0.35}             # evaluator.WORK_AREA_* 와 같은 값
WORK_PENALTY = {"none": 0.0, "small": 30.0, "large": 50.0}
WORK_SIDE, WORK_SOFT = 0.05, 0.1
EDGE_MARGIN, EDGE_PENALTY = 0.25, 25.0                              # 가장자리 민감도 높음
WORK_LARGE = {"Laptop", "Tablet", "OpenNotebook", "Plate"}
WORK_SMALL = {"Book", "PencilCase"}
MAX_PENALTY = {"low": 20, "medium": 50, "high": 90}
NEARBY_ASSUME = {"Dining": {"Plate"}, "Office": {"Laptop", "Tablet"}, "Study": {"OpenNotebook", "Book"}}
NEARBY_RANGE, NEARBY_SOFT, NEARBY_PENALTY = 0.35, 0.3, 20.0       # evaluator.NEARBY_* 와 같은 값
# 맥락 판단 가정: 12/09 플레이에서 본 실제 판단 (식사: 전자기기 피함 / 업무: 노트북 바로 옆, 책·멀티탭 피함 / 공부: 노트북 피함)
CONTEXT_ASSUME = {"Dining": {"Plate": "attract_close", "Laptop": "avoid", "Tablet": "avoid", "Phone": "avoid"},
                  "Office": {"Laptop": "attract_close", "Tablet": "attract_reach", "Book": "avoid", "PowerStrip": "avoid"},
                  "Study": {"OpenNotebook": "attract_reach", "Book": "attract_reach", "Laptop": "avoid"}}
FIT_RANGE = {"attract_close": (0.0, 0.2), "attract_reach": (0.1, 0.45)}   # evaluator.CONTEXT_FIT_* 와 같은 값
FIT_SOFT, AVOID_GAP, HARD_RATIO = 0.25, 0.5, 0.5
sys.path.insert(0, ROOT)
import ontology  # noqa: E402
POLICY_TYPES = ontology.policy_types()         # 서버 지식의 정책 관계(액체가 든 컵 -> 전기 물건) 대상 종류


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def guid_index():
    """guid -> asset path (Assets 아래 .meta 파일)."""
    index = {}
    for folder, _, files in os.walk(os.path.join(ROOT, "Assets")):
        for name in files:
            if name.endswith(".meta"):
                m = re.search(r"guid: ([0-9a-f]{32})", read(os.path.join(folder, name)))
                if m:
                    index[m.group(1)] = os.path.join(folder, name[:-5])
    return index


def prefab_info(path):
    """루트 오브젝트(부모 없는 Transform)의 이름·Scale과 ObjectSemantic. 모델(Visual) 자식은 무시한다."""
    text = read(path)
    blocks = re.split(r"\n--- !u!(\d+) &(-?\d+)", text)
    objects, root_go, scale = {}, None, None
    for i in range(1, len(blocks), 3):
        cls, fid, body = blocks[i], blocks[i + 1], blocks[i + 2]
        if cls == "1":
            objects[fid] = re.search(r"m_Name: (\S+)", body).group(1)
        elif cls == "4" and "m_Father: {fileID: 0}" in body:
            root_go = re.search(r"m_GameObject: \{fileID: (-?\d+)\}", body).group(1)
            m = re.search(r"m_LocalScale: \{x: ([-\d.e]+), y: ([-\d.e]+), z: ([-\d.e]+)\}", body)
            scale = (float(m.group(1)), float(m.group(3)))
    t = re.search(r"objectType: (\d+)", text)
    liquid = re.search(r"containsLiquid: (\d)", text)
    return {"name": objects.get(root_go, os.path.basename(path)), "size": scale,
            "type": OBJECT_TYPES[int(t.group(1))] if t else "Unknown", "liquid": bool(liquid and liquid.group(1) == "1")}


def stage_info(path, guids):
    text = read(path)
    items = []
    for m in re.finditer(r"obstaclePrefab: \{fileID: -?\d+, guid: ([0-9a-f]{32}), type: 3\}\n.*\n    count: (\d+)", text):
        info = prefab_info(guids[m.group(1)])
        items += [info] * int(m.group(2))
    fixed = []
    for m in re.finditer(r"- prefab: \{fileID: -?\d+, guid: ([0-9a-f]{32}), type: 3\}\n    positionXZ: \{x: ([-\d.e]+), y: ([-\d.e]+)\}\n"
                         r"    rotationY: ([-\d.e]+)", text):
        info = dict(prefab_info(guids[m.group(1)]))
        w, d = info["size"]
        yaw = float(m.group(4))
        if round(yaw) % 180 == 90:
            w, d = d, w
        fixed.append((info, float(m.group(2)), float(m.group(3)), w, d, yaw))
    context = re.search(r"spatialContext: (.*)", text)
    zone = re.search(r"targetZoneCenterXZ: \{x: ([-\d.e]+), y: ([-\d.e]+)\}", text)
    title = re.search(r'displayTitle: "?([^"\n]*)', text)
    title = title.group(1).encode("ascii", "backslashreplace").decode("unicode_escape") if title else ""
    return {"asset": os.path.basename(path), "items": items, "zone": (float(zone.group(1)), float(zone.group(2))), "title": title,
            "fixed": fixed, "context": context.group(1).strip() if context else ""}


def judgment(item, strict):
    if strict or item["type"] in ELECTRONIC or item["liquid"]:
        return MAX_PENALTY["high"], CLEARANCE["large"]
    return MAX_PENALTY["medium"], CLEARANCE["medium"]


def work_level(item, strict):
    if strict:
        return "large"
    return "large" if item["type"] in WORK_LARGE else ("small" if item["type"] in WORK_SMALL else "none")


def work_penalty(item, x, z, yaw, rp, strict):
    """evaluator.work_area_penalty 와 같은 식. 작업 공간은 회전과 무관하게 플레이어 쪽(-Z), 폭은 돌린 뒤의 바닥 크기."""
    level = work_level(item, strict)
    depth = WORK_DEPTH[level]
    if depth <= 0:
        return 0.0
    w, d = item["size"] if round(yaw) % 180 == 0 else item["size"][::-1]
    lx, lz = rp[0] - x, rp[1] - z
    front = -d / 2
    out_x = max(0.0, abs(lx) - (w / 2 + WORK_SIDE))
    out_z = max(0.0, (front - depth) - lz, lz - front)
    return WORK_PENALTY[level] * max(0.0, 1 - math.hypot(out_x, out_z) / WORK_SOFT)


def object_edge_deduction(layout):
    """evaluator.object_edge_deduction 와 같은 식 (플레이어 물건만). 높이를 모르므로 텀블러만 좁고 높은 물건(1배), 나머지 0.6배."""
    worst = 0.0
    for item, x, z, yaw in layout:
        w, d = item["size"] if round(yaw) % 180 == 0 else item["size"][::-1]
        mx, mz = TABLE_X - (abs(x) + w / 2), TABLE_Z - (abs(z) + d / 2)
        margin, half = (mx, w / 2) if mx <= mz else (mz, d / 2)
        if margin >= OBJECT_EDGE_SAFE:
            continue
        frac = 0.3 * (1 - margin / OBJECT_EDGE_SAFE) if margin >= 0 else 0.3 + 0.7 * min(1.0, -margin / half)
        worst = max(worst, frac * (1.0 if item["type"] == "Tumbler" else 0.6))
    return OBJECT_EDGE_POINTS * worst


def edge_penalty(rp):
    edge = min(TABLE_X - abs(rp[0]), TABLE_Z - abs(rp[1]))
    return EDGE_PENALTY * max(0.0, 1 - edge / EDGE_MARGIN)


def penalty(item, x, z, rp, strict):
    pen, clr = judgment(item, strict)
    return pen * max(0.0, 1 - math.hypot(x - rp[0], z - rp[1]) / clr)


def near_penalty(item, x, z, rp, strict, context):
    """evaluator.nearby_penalty 와 같은 식. 맥락에서 컵과 함께 쓴다고 가정한 물건이 멀면 감점."""
    if item["type"] not in NEARBY_ASSUME.get(context, set()):
        return 0.0
    limit = judgment(item, strict)[1] + max(item["size"]) / 2 + NEARBY_RANGE
    over = max(0.0, math.hypot(x - rp[0], z - rp[1]) - limit)
    return NEARBY_PENALTY * min(1.0, over / NEARBY_SOFT)


def context_score(placed, rp, context, strict=False, policy_d=None):
    """evaluator.region_context 와 같은 식. placed: [(item, x, z)]. 끌림은 가장 잘 맞는 값, 피함은 가장 나쁜 값.
    policy_d: 안전 우선 방식에서 전자기기의 끌림 범위를 밀어낼 정책 거리."""
    attract, avoid = [], []
    for item, x, z in placed:
        level = CONTEXT_ASSUME.get(context, {}).get(item["type"])
        if level is None:
            continue
        gap = max(0.0, math.hypot(x - rp[0], z - rp[1]) - max(item["size"]) / 2)
        policy_item = policy_d is not None and item["type"] in POLICY_TYPES
        if level == "avoid":
            if policy_item:                           # 정책 물건의 피함: D 바깥에서부터 0.3 m (evaluator.CONTEXT_AVOID_POLICY_M)
                g = max(0.0, gap - max(0.0, policy_d - max(item["size"]) / 2))
                avoid.append(min(1.0, g / 0.3))
            else:
                avoid.append(min(1.0, gap / AVOID_GAP))
        else:
            lo, hi = FIT_RANGE["attract_reach" if policy_item else level]
            clearance = policy_d if policy_d is not None and item["type"] in POLICY_TYPES else judgment(item, strict)[1]
            clearance_gap = max(0.0, clearance - max(item["size"]) / 2)
            if clearance_gap > lo:                    # 위험 거리 바깥에서 시작 (evaluator.context_fit)
                lo, hi = clearance_gap, clearance_gap + (hi - lo)
            attract.append(max(0.0, 1 - max(0.0, lo - gap, gap - hi) / FIT_SOFT))
    return 100.0 * (max(attract) if attract else 1.0) * (min(avoid) if avoid else 1.0)


def violates_hard(placed, rp, strict):
    """위험 높음으로 가정한 물건이 필요 거리의 절반보다 가까우면 True (evaluator.hard_violations)."""
    for item, x, z in placed:
        pen, clr = judgment(item, strict)
        if pen == MAX_PENALTY["high"] and math.hypot(x - rp[0], z - rp[1]) < clr * HARD_RATIO:
            return True
    return False


def violates_policy(placed, rp, distance):
    """안전 우선: 정책 표의 물건이 정책 거리 D보다 가까우면 True (evaluator.region_tier가 ALLOWED가 아님)."""
    return any(item["type"] in POLICY_TYPES and math.hypot(x - rp[0], z - rp[1]) < distance for item, x, z in placed)


def overlap(a, b):
    return abs(a[0] - b[0]) * 2 < a[2] + b[2] and abs(a[1] - b[1]) * 2 < a[3] + b[3]


def check(stage, strict, trials, rng, multi=True, affordance=False, weights=None, safety_d=None, inset=0.0):
    zx, zz = stage["zone"]
    points = [(x, z) for x in GRID_X for z in GRID_Z if abs(x - zx) <= ZONE / 2 and abs(z - zz) <= ZONE / 2]
    if not points:
        return None, "구역 안 대표점 없음 (격자점 근처로 옮길 것)"
    rp = min(points, key=lambda p: math.hypot(p[0] - zx, p[1] - zz))
    proximity = 100 - 10 * math.hypot(rp[0] - zx, rp[1] - zz) / math.hypot(ZONE / 2, ZONE / 2)
    zone_rect = (zx, zz, ZONE, ZONE)
    fixed_rects = [(x, z, w, d) for _, x, z, w, d, _ in stage["fixed"]]
    if any(overlap(zone_rect, r) for r in fixed_rects):
        return None, "고정 물건이 목표 구역과 겹침"
    if safety_d is not None and violates_policy([(i, x, z) for i, x, z, _, _, _ in stage["fixed"]], rp, safety_d):
        return None, f"고정 전자기기가 구역 대표점에서 {safety_d:g} m 안 (안전한 자리 없음)"
    fixed_safety = 100.0
    for item, x, z, _, _, yaw in stage["fixed"]:
        if safety_d is None or item["type"] not in POLICY_TYPES:
            fixed_safety *= 1 - penalty(item, x, z, rp, strict) / 100
        if multi:
            fixed_safety *= 1 - work_penalty(item, x, z, yaw, rp, strict) / 100
    if multi:
        fixed_safety *= 1 - edge_penalty(rp) / 100
    best, best_layout = 0.0, None
    for _ in range(trials):
        rects, layout = [zone_rect] + fixed_rects, []
        for item in stage["items"]:
            yaw = rng.choice((0, 90, 180, 270)) if multi else 0
            w, d = item["size"] if yaw in (0, 180) else item["size"][::-1]
            for _ in range(40):
                x = rng.uniform(-TABLE_X + w / 2 + inset, TABLE_X - w / 2 - inset)
                z = rng.uniform(-TABLE_Z + d / 2 + inset, TABLE_Z - d / 2 - inset)
                r = (x, z, w, d)
                if not any(overlap(r, o) for o in rects):
                    break
            else:
                break
            rects.append(r)
            layout.append((item, x, z, yaw))
        else:
            safety = fixed_safety
            placed = [(i, x, z) for i, x, z, _ in layout] + [(i, x, z) for i, x, z, _, _, _ in stage["fixed"]]
            if safety_d is not None and violates_policy(placed, rp, safety_d):
                continue                              # 안전 우선: 허용되지 않는 배치
            for item, x, z, yaw in layout:
                if safety_d is None or item["type"] not in POLICY_TYPES:   # 안전 우선: 정책 물건은 등급으로만 본다
                    safety *= 1 - penalty(item, x, z, rp, strict) / 100
                if multi:
                    safety *= 1 - work_penalty(item, x, z, yaw, rp, strict) / 100
            if affordance:
                near = [near_penalty(item, x, z, rp, strict, stage["context"])
                        for item, x, z, _ in layout + [(i, x, z, yaw) for i, x, z, _, _, yaw in stage["fixed"]]
                        if item["type"] in NEARBY_ASSUME.get(stage["context"], set())]
                if near:
                    safety *= 1 - min(near) / 100
            if weights is not None:                   # 맥락 적합도 방식: 총점으로 비교, 하드 제약 위반 배치는 버린다
                if safety_d is None and violates_hard(placed, rp, strict):
                    continue
                safety = (weights[0] * proximity + weights[1] * safety
                          + weights[2] * context_score(placed, rp, stage["context"], strict, safety_d)
                          - object_edge_deduction(layout))      # 플레이어 물건의 가장자리 감점
            if safety > best:
                best, best_layout = safety, layout
    if best_layout is None:
        if safety_d is not None:
            return None, f"전자기기를 {safety_d:g} m 밖에 두면서 물건을 모두 놓는 배치를 찾지 못함 (안전한 자리 없음)"
        return None, "물건을 모두 놓을 수 있는 배치를 찾지 못함 (물건이 너무 크거나 많음)"
    total = best if weights is not None else 0.3 * proximity + 0.7 * best
    return total, best_layout


def fixed_warnings(stage, strict, multi=True, affordance=False):
    """구역 대표점에서 감점이 5점(서버 힌트 기준)을 넘는 고정 물건."""
    zx, zz = stage["zone"]
    points = [(x, z) for x in GRID_X for z in GRID_Z if abs(x - zx) <= ZONE / 2 and abs(z - zz) <= ZONE / 2]
    if not points:
        return []
    rp = min(points, key=lambda p: math.hypot(p[0] - zx, p[1] - zz))
    out = []
    for item, x, z, w, d, yaw in stage["fixed"]:
        p = penalty(item, x, z, rp, strict)
        if p > 5.0:
            out.append(f"{item['name']}({x:.2f},{z:.2f}) 감점 {p:.1f}")
        wp = work_penalty(item, x, z, yaw, rp, strict) if multi else 0.0
        if wp > 5.0:
            out.append(f"{item['name']}({x:.2f},{z:.2f}) 작업 공간 감점 {wp:.1f} (돌릴 수 없는 물건)")
        if abs(x) + w / 2 > TABLE_X or abs(z) + d / 2 > TABLE_Z:
            out.append(f"{item['name']}({x:.2f},{z:.2f}) 테이블 밖으로 나감")
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--strict", action="store_true", help="모든 물건을 위험 높음/1.0 m로 가정")
    parser.add_argument("--trials", type=int, default=40000)
    parser.add_argument("--distance-only", action="store_true", help="이전 판단(거리만): 작업 공간·가장자리 없이 계산")
    parser.add_argument("--affordance", action="store_true", help="함께 쓰는 관계도 가정 (맥락별 함께 쓰는 물건이 멀면 감점)")
    parser.add_argument("--context-score", action="store_true", help="맥락 적합도 방식 (하드 제약 + 근접도·안전·맥락 가중합)")
    parser.add_argument("--weights", default="0.3,0.5,0.2", help="--context-score·--safety-first의 근접도,안전,맥락 가중치 (기본 0.3,0.5,0.2)")
    parser.add_argument("--safety-first", action="store_true", help="안전 우선 방식 (전자기기 정책 거리 밖만 허용 + 가중합)")
    parser.add_argument("--safety-distance", type=float, default=0.8, help="--safety-first의 정책 거리 D (m, 기본 0.8)")
    parser.add_argument("--edge-inset", type=float, default=0.0,
                        help="플레이어 물건을 테이블 가장자리에서 이만큼(m) 안쪽에만 놓는다 (물건 가장자리 감점이 없는 배치, 서버 기준 0.1)")
    args = parser.parse_args()

    guids = guid_index()
    catalog = read(os.path.join(ROOT, "Assets", "_Project", "Resources", "StageCatalog.asset"))
    stage_paths = [guids[g] for g in re.findall(r"- \{fileID: 11400000, guid: ([0-9a-f]{32}), type: 2\}", catalog)]
    rng = random.Random(1)
    multi = not args.distance_only
    affordance = args.affordance and multi and not (args.context_score or args.safety_first)
    weights = None
    safety_d = args.safety_distance if args.safety_first and multi else None
    if (args.context_score or args.safety_first) and multi:
        weights = tuple(float(v) for v in args.weights.split(","))
        weights = tuple(w / sum(weights) for w in weights)
    mode = "모든 물건 높음/1.0 m" if args.strict else "전자기기·액체 높음/1.0 m, 그 외 중간/0.6 m"
    if multi:
        mode += ", 작업 공간(" + ("모든 물건 넓게" if args.strict else "노트북·태블릿·노트·트레이 넓게, 책·필통 조금") + "), 가장자리 높음"
    if affordance:
        mode += ", 함께 쓰는 물건(식사: 트레이 / 업무: 노트북·태블릿 / 공부: 노트·책)"
    if safety_d is not None:
        mode += (f", 안전 우선(정책 표 물건 {safety_d:g} m 밖만 허용, 금지 {safety_d / 2:g} m), 맥락 적합도(--context-score와 같은 가정), "
                 "가중치 " + "/".join(f"{w:.2f}" for w in weights))
    elif weights is not None:
        mode += (", 맥락 적합도(식사: 트레이 끌림·노트북 피함 / 업무: 노트북·태블릿 끌림 / 공부: 노트·책 끌림), 하드 제약, "
                 "가중치 " + "/".join(f"{w:.2f}" for w in weights))
    print(f"가정: {mode}, 가장자리 안쪽 여유 {args.edge_inset:g} m, 무작위 배치 {args.trials}회")
    for number, path in enumerate(stage_paths, 1):
        stage = stage_info(path, guids)
        total, detail = check(stage, args.strict, args.trials, rng, multi, affordance, weights, safety_d, args.edge_inset)
        names = ", ".join(i["name"].replace("_01", "") for i in stage["items"])
        if stage["fixed"]:
            names += " / 고정: " + ", ".join(f"{i['name'].replace('_01', '')}({x:.2f},{z:.2f})" for i, x, z, _, _, _ in stage["fixed"])
        names = f"<{stage['context'] or '-'}> " + names
        if total is None:
            print(f"Stage {number:2d} {stage['asset']} [{stage['title']}] {names}: 확인 필요 - {detail}")
            continue
        verdict = "3★ 가능" if total >= 85 else ("2★까지" if total >= 60 else "1★까지")
        layout = ", ".join(f"{i['name'].replace('_01', '')}({x:.2f},{z:.2f},{yaw}°)" for i, x, z, yaw in detail)
        print(f"Stage {number:2d} {stage['asset']} [{stage['title']}] {names} 구역 {stage['zone']}: 최고 총점 {total:.1f} -> {verdict}")
        for warning in fixed_warnings(stage, args.strict, multi, affordance):
            print(f"          경고: 고정 물건 {warning}")
        print(f"          예시 배치: {layout}")


if __name__ == "__main__":
    main()
