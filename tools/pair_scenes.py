"""
쌍 스테이지 실험용 장면 생성: 같은 물건·같은 배치에 맥락(상황 문장)만 다른 장면 두 개를 만든다.

- Unity 없이 서버 평가(재평가 도구)를 돌리기 위한 **시뮬레이션 장면**이다. 실제 게임 장면이 아니다.
  * 물건 속성(ObjectSemantic)과 크기: 실제 플레이 기록(experiment_logs/run_scene.jsonl)에 나온 값을 그대로 쓴다.
  * Region 대표점: Unity의 0.4 m 격자 분할을 근사한다. 격자 칸마다 2 cm 간격 점 중 컵을 놓을 수 있는 점
    (테이블 가장자리 6 cm 안쪽, 물건 바닥면에서 6 cm 밖)을 모으고, 칸의 30% 이상이 유효하면 Region으로 둔다.
    대표점은 유효한 점의 평균에 가장 가까운 유효한 점이다 (Unity RegionSubdivider와 같은 규칙).
  * 거리: 대표점에서 물건 중심까지 (Unity distancesToObjects와 같은 정의).
- 출력: 재평가 도구가 읽는 형식의 JSONL (줄마다 {"stageId", "pair", "layout", "contextName", "scene"}).

사용: python tools/pair_scenes.py [--out experiment_logs/pair_scenes.jsonl] [--source experiment_logs/run_scene.jsonl]
      python tools/replay_experiments.py experiment_logs/pair_scenes.jsonl --conditions multi,context-score --out ...
"""
import argparse
import json
import math
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TABLE_X, TABLE_Z = 1.0, 0.6
EDGE_MARGIN = 0.06          # 컵 반지름 + 여유
OBJECT_MARGIN = 0.06
CELL = 0.4
GRID_X = [0.74 - 0.4 * k for k in range(5)]          # check_stages.py와 같은 격자 중심 (이전 로그 기준)
GRID_Z = [0.01 + 0.4 * k for k in (-1, 0, 1)]
STEP = 0.02
MIN_VALID = 0.3

PREFAB_NAME = {"Plate": "PlateTray"}      # objectType과 프리팹 이름이 다른 물건 (게임의 물건 이름과 같게)

# 쌍 정의: 물건(종류, 위치 x, z, 회전), 목표 구역 중심, 맥락 두 개, 배치 여러 개
PAIRS = {
    "notes": {
        "id": 101,
        "zone": (0.34, 0.01),
        "contexts": {
            "study": ("Study", "책상에서 시험공부를 하는 중이다. 펼친 노트에 필기하면서 책을 참고하고 있다. 노트북은 덮어 두고 쓰지 않는다."),
            "dining": ("Dining", "식탁에서 식사를 하는 중이다. 노트와 책은 식사가 끝난 뒤에 보려고 한쪽에 둔 것이고, 노트북도 쓰지 않는다."),
        },
        "layouts": {
            # 노트·책이 구역 바로 옆, 노트북은 멀리
            "near": [("OpenNotebook", 0.34, -0.36, 0), ("Book", -0.06, 0.05, 0), ("Laptop", -0.80, 0.30, 0)],
            # 노트·책이 구역에서 멀리, 노트북도 멀리
            "far": [("OpenNotebook", -0.75, -0.30, 0), ("Book", -0.80, 0.35, 0), ("Laptop", -0.30, 0.38, 0)],
            # 끌어당김: 공부 맥락이면 컵이 노트·책 쪽(구역 밖)으로, 식사 맥락이면 구역 안 (판단 가정으로 찾은 배치, 여유 8.6점)
            "pull": [("OpenNotebook", -0.80, -0.31, 0), ("Book", -0.45, -0.02, 0), ("Laptop", 0.83, -0.43, 0)],
            # 구해 냄: 공부 맥락이면 노트 덕분에 구역 안, 식사 맥락이면 구역 밖 (여유 4.0점, 경계에 가까움)
            "rescue": [("OpenNotebook", -0.09, 0.25, 0), ("Book", -0.46, 0.03, 0), ("Laptop", -0.10, -0.22, 0)],
        },
    },
    # 게임 스테이지 11(식사) / 12(공부)와 같은 물건·목표 구역·상황 문장 (StageData_11, StageData_12)
    "stage11-12": {
        "id": 111,
        "zone": (0.74, 0.01),
        "contexts": {
            "dining": ("Dining", "식탁에서 식사를 하는 중이다. 노트와 책은 식사가 끝난 뒤에 보려고 한쪽에 둔 것이고, 노트북도 쓰지 않는다."),
            "study": ("Study", "책상에서 시험공부를 하는 중이다. 펼친 노트에 필기하면서 책을 참고하고 있다. 노트북은 덮어 두고 쓰지 않는다."),
        },
        "layouts": {   # 판단 가정(실험 K)으로 고른 대표 배치
            "near": [("OpenNotebook", 0.80, -0.36, 0), ("Book", 0.65, 0.39, 0), ("Laptop", -0.22, -0.12, 0)],   # 둘 다 3★ 예상
            "far": [("OpenNotebook", -0.74, 0.41, 0), ("Book", -0.06, 0.24, 0), ("Laptop", -0.29, -0.03, 0)],   # 공부만 2★ 예상
            "pull": [("OpenNotebook", -0.27, -0.22, 0), ("Book", -0.63, -0.27, 0), ("Laptop", 0.22, -0.25, 0)],  # 공부면 구역 밖 예상
        },
    },
    # 안전 우선 맥락 쌍: 정책 물건(노트북)에서 0.8 m 밖의 허용 후보가 여럿 남는 배치. 맥락만 바뀐다.
    #  A(drink): 작업하면서 마신다 -> 허용 후보 중 손이 닿기 쉬운 곳 / B(focus): 작업에 집중, 나중에 마신다 -> 작업 자리에서 먼 곳
    #  선택 효과만 보려고 목표 구역을 테이블 전체로 둔다 (근접도 차이 최소화). 노트북 앞쪽(-Z)에 사람이 앉는다고 본다.
    "desk": {
        "id": 103,
        "zone": (0.0, 0.0),
        "zoneSize": (2.0, 1.2),
        "contexts": {
            "drink": ("Office", "노트북으로 보고서를 쓰는 중이다. 작업하면서 틈틈이 커피를 마신다."),
            "focus": ("Office", "노트북으로 보고서 작업에 집중하려고 책상을 정리하는 중이다. 커피는 작업을 마친 뒤에 마실 생각이다."),
        },
        "layouts": {
            "left": [("Laptop", -0.65, -0.20, 0), ("Book", -0.15, 0.40, 0)],
            "right": [("Laptop", 0.70, -0.20, 0), ("Book", 0.10, 0.40, 0)],
            "center": [("Laptop", -0.06, -0.15, 0), ("Book", 0.55, 0.40, 0)],
        },
    },
    "tray": {
        "id": 102,
        "zone": (-0.46, 0.01),
        "contexts": {
            "dining": ("Dining", "식탁에서 식사를 하는 중이다. 식기 트레이에 담긴 음식을 먹으면서 음료를 마신다. 휴대폰은 쓰지 않는다."),
            "office": ("Office", "사무실 책상에서 서류를 정리하는 중이다. 다 먹은 빈 식기 트레이는 한쪽에 치워 두었고 휴대폰은 쓰지 않는다."),
        },
        "layouts": {
            "near": [("Plate", -0.46, -0.38, 0), ("Phone", 0.70, 0.40, 0), ("Plant", 0.80, -0.40, 0)],
            "far": [("Plate", 0.65, -0.35, 0), ("Phone", 0.70, 0.40, 0), ("Plant", -0.85, -0.42, 0)],
            "pull": [("Plate", 0.83, 0.42, 0), ("Phone", -0.14, -0.39, 0), ("Plant", -0.81, 0.37, 0)],        # 여유 9.3점
            "rescue": [("Plate", 0.50, -0.02, 0), ("Phone", -0.09, -0.41, 0), ("Plant", -0.57, -0.27, 0)],    # 여유 2.3점
        },
    },
}


def object_library(path):
    """실제 기록에서 물건 종류별 (속성, 크기)와 컵·지지면 정보를 가져온다."""
    lib, target, supports = {}, None, None
    with open(path, encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            scene = row.get("scene")
            if not scene:
                continue
            target = target or scene.get("targetObject")
            supports = supports or scene.get("supports")
            for o in scene.get("objects", []):
                t = o["semantic"]["objectType"]
                if t != "Table" and t not in lib and o.get("sizeMeters"):
                    lib[t] = (o["semantic"], o["sizeMeters"])
    return lib, target, supports


def footprint(size, x, z, yaw):
    w, d = size["x"], size["z"]
    if round(yaw) % 180 == 90:
        w, d = d, w
    return x - w / 2, x + w / 2, z - d / 2, z + d / 2


def valid(px, pz, rects):
    if abs(px) > TABLE_X - EDGE_MARGIN or abs(pz) > TABLE_Z - EDGE_MARGIN:
        return False
    for x0, x1, z0, z1 in rects:
        if x0 - OBJECT_MARGIN <= px <= x1 + OBJECT_MARGIN and z0 - OBJECT_MARGIN <= pz <= z1 + OBJECT_MARGIN:
            return False
    return True


def regions(objects):
    rects = [footprint(o["sizeMeters"], o["position"]["x"], o["position"]["z"], o["yawDegrees"]) for o in objects]
    out = []
    n = int(round(CELL / STEP))
    for cx in GRID_X:
        for cz in GRID_Z:
            pts = [(cx - CELL / 2 + STEP * (i + 0.5), cz - CELL / 2 + STEP * (j + 0.5)) for i in range(n) for j in range(n)]
            ok = [p for p in pts if valid(p[0], p[1], rects)]
            if len(ok) < MIN_VALID * len(pts):
                continue
            mx, mz = sum(p[0] for p in ok) / len(ok), sum(p[1] for p in ok) / len(ok)
            rx, rz = min(ok, key=lambda p: (p[0] - mx) ** 2 + (p[1] - mz) ** 2)
            dists = sorted(({"objectName": o["objectName"],
                             "distance": round(math.hypot(o["position"]["x"] - rx, o["position"]["z"] - rz), 3)}
                            for o in objects), key=lambda d: d["distance"])
            out.append({"regionId": f"Table_01.R{len(out)}", "supportType": "Table",
                        "centroid": {"x": round(rx, 4), "y": 0.05, "z": round(rz, 4)},
                        "physicalProperties": {"isFlat": True, "isDeformable": False},
                        "distancesToObjects": dists})
    return out


def build(pair_name, pair, layout_name, layout, context_name, lib, target, supports):
    objects = []
    for k, (otype, x, z, yaw) in enumerate(layout):
        semantic, size = lib[otype]
        name = PREFAB_NAME.get(otype, otype)
        objects.append({"objectName": f"{name}_{k + 1:02d}", "position": {"x": x, "y": 0.07, "z": z},
                        "semantic": semantic, "sizeMeters": size, "yawDegrees": float(yaw)})
    spatial, activity = pair["contexts"][context_name]
    scene = {
        "stageId": pair["id"],
        "targetZone": {"centerX": pair["zone"][0], "centerZ": pair["zone"][1],
                       "sizeX": pair.get("zoneSize", (0.4, 0.4))[0], "sizeZ": pair.get("zoneSize", (0.4, 0.4))[1]},
        "meta": {"sceneId": f"pair-{pair_name}-{layout_name}", "spatialContext": spatial, "activityContext": activity},
        "targetObject": target,
        "supports": supports,
        "objects": objects + [{"objectName": "Table_01", "position": {"x": 0, "y": 0, "z": 0},
                               "semantic": {"objectType": "Table", "weightKg": 15.0, "material": "Wood", "temperature": "Normal",
                                            "containsLiquid": False, "isFragile": False},
                               "sizeMeters": {"x": 2.0, "y": 0.1, "z": 1.2}, "yawDegrees": 0.0}],
        "regions": regions(objects),
    }
    return {"stageId": pair["id"], "pair": pair_name, "layout": layout_name, "contextName": context_name, "scene": scene}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=os.path.join("experiment_logs", "pair_scenes.jsonl"))
    parser.add_argument("--source", default=os.path.join("experiment_logs", "run_scene.jsonl"))
    parser.add_argument("--pairs", help="쉼표로 구분한 쌍 이름만 (기본: 전부)")
    args = parser.parse_args()
    lib, target, supports = object_library(args.source)
    rows = []
    chosen = set(args.pairs.split(",")) if args.pairs else set(PAIRS)
    for pair_name, pair in PAIRS.items():
        if pair_name not in chosen:
            continue
        for layout_name, layout in pair["layouts"].items():
            for context_name in pair["contexts"]:
                row = build(pair_name, pair, layout_name, layout, context_name, lib, target, supports)
                zone = pair["zone"]
                hx, hz = (v / 2 for v in pair.get("zoneSize", (0.4, 0.4)))
                inside = [r["regionId"] for r in row["scene"]["regions"]
                          if abs(r["centroid"]["x"] - zone[0]) <= hx and abs(r["centroid"]["z"] - zone[1]) <= hz]
                print(f"{pair_name:6} {layout_name:9} {context_name:7} Region {len(row['scene']['regions']):2}개, 구역 안 {inside}")
                rows.append(row)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"{len(rows)}개 장면 -> {args.out}")


if __name__ == "__main__":
    main()
