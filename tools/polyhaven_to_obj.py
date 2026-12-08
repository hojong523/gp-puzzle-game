"""
tools/polyhaven_to_obj.py
- Poly Haven(CC0)에서 받은 glTF 모델(1k)을 이 프로젝트의 모델 형식(OBJ + MTL + 텍스처)으로 바꾼다.
- 결과는 Assets/_Project/05_Art/Models/PolyHaven/<이름>/<이름>.obj 에 쓴다.
  Unity의 Tools > Graduate Game > Apply Built-in Models 는 이 폴더에 모델이 있으면 코드 생성 모델 대신 이것을 쓴다.
- 좌표: glTF는 Y 위, 앞이 +Z. 게임 카메라는 -Z 쪽에서 보므로 Y축으로 180° 돌려 앞이 -Z(카메라 쪽)가 되게 한다.
  OBJ는 glTF와 같은 오른손 좌표이므로 그대로 쓴다 (Unity가 가져올 때 X를 뒤집어 왼손 좌표로 바꾼다).
- 크기는 바꾸지 않는다. 프리팹에 붙일 때 충돌 상자 크기에 맞춘다 (VisualModelSwapper).

사용:
  python tools/polyhaven_to_obj.py <glTF 폴더> <출력 이름> [--nodes 이름,이름] [--info]
  예) python tools/polyhaven_to_obj.py dl/binder_notebook/gltf OpenNotebook --nodes binder_notebook
      --info: 노드별 크기만 출력한다.
"""
import argparse
import json
import os
import shutil
import struct

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_ROOT = os.path.join(ROOT, "Assets", "_Project", "05_Art", "Models", "PolyHaven")
COMP = {5120: "b", 5121: "B", 5122: "h", 5123: "H", 5125: "I", 5126: "f"}
NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def load(folder):
    gltf_path = next(os.path.join(folder, f) for f in os.listdir(folder) if f.endswith(".gltf"))
    g = json.load(open(gltf_path, encoding="utf-8"))
    buffers = [open(os.path.join(folder, b["uri"]), "rb").read() for b in g["buffers"]]

    def accessor(i):
        a = g["accessors"][i]
        v = g["bufferViews"][a["bufferView"]]
        n = NCOMP[a["type"]]
        fmt = COMP[a["componentType"]]
        size = struct.calcsize(fmt)
        stride = v.get("byteStride", size * n)
        start = v.get("byteOffset", 0) + a.get("byteOffset", 0)
        buf = buffers[v["buffer"]]
        if stride == size * n:
            arr = np.frombuffer(buf, dtype=np.dtype(fmt), count=a["count"] * n, offset=start).reshape(a["count"], n)
        else:
            arr = np.array([struct.unpack_from("<" + fmt * n, buf, start + k * stride) for k in range(a["count"])])
        return arr.astype(np.float64) if fmt == "f" else arr.astype(np.int64)

    return g, accessor, os.path.dirname(gltf_path)


def node_matrix(node):
    if "matrix" in node:
        return np.array(node["matrix"], dtype=np.float64).reshape(4, 4).T
    t = np.array(node.get("translation", [0, 0, 0]), dtype=np.float64)
    x, y, z, w = node.get("rotation", [0, 0, 0, 1])
    r = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                  [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                  [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
    s = np.array(node.get("scale", [1, 1, 1]), dtype=np.float64)
    m = np.eye(4)
    m[:3, :3] = r * s
    m[:3, 3] = t
    return m


def collect(g, accessor, wanted=None):
    """장면의 메시 노드를 월드 좌표로 모은다: [(노드 이름, 재질 번호, 위치, 법선, UV, 삼각형)]"""
    parts = []

    def walk(i, parent):
        node = g["nodes"][i]
        m = parent @ node_matrix(node)
        name = node.get("name", f"node{i}")
        if "mesh" in node and (wanted is None or name in wanted):
            for prim in g["meshes"][node["mesh"]]["primitives"]:
                at = prim["attributes"]
                pos = accessor(at["POSITION"])
                nor = accessor(at["NORMAL"]) if "NORMAL" in at else np.zeros_like(pos)
                uv = accessor(at["TEXCOORD_0"]) if "TEXCOORD_0" in at else np.zeros((len(pos), 2))
                idx = accessor(prim["indices"]).reshape(-1, 3) if "indices" in prim else np.arange(len(pos)).reshape(-1, 3)
                p = (np.c_[pos, np.ones(len(pos))] @ m.T)[:, :3]
                nm = np.linalg.inv(m[:3, :3]).T
                n = nor @ nm.T
                n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
                parts.append((name, prim.get("material", 0), p, n, uv, idx))
        for c in node.get("children", []):
            walk(c, m)

    scene = g["scenes"][g.get("scene", 0)]
    for i in scene["nodes"]:
        walk(i, np.eye(4))
    return parts


def texture_file(g, base, mat_index, key):
    mat = g["materials"][mat_index]
    if key == "normal":
        ref = mat.get("normalTexture")
    else:
        ref = mat.get("pbrMetallicRoughness", {}).get("baseColorTexture")
    if not ref:
        return None
    return os.path.join(base, g["images"][g["textures"][ref["index"]]["source"]]["uri"])


def write(name, g, base, parts):
    out = os.path.join(OUT_ROOT, name)
    os.makedirs(out, exist_ok=True)
    rot = np.diag([-1.0, 1.0, -1.0])          # Y축 180°: glTF 앞(+Z)을 게임 카메라 쪽(-Z)으로
    allp = np.vstack([p @ rot.T for _, _, p, _, _, _ in parts])
    lo, hi = allp.min(0), allp.max(0)
    shift = np.array([-(lo[0] + hi[0]) / 2, -lo[1], -(lo[2] + hi[2]) / 2])   # 원점 = 바닥 가운데

    mats = sorted({m for _, m, *_ in parts})
    mat_names = {m: f"{name}_{g['materials'][m].get('name', m)}" for m in mats}
    lines = [f"# {name} - converted from Poly Haven (CC0) by tools/polyhaven_to_obj.py (units: m, Y up)",
             f"mtllib {name}.mtl", f"o {name}"]
    v, vt, vn, f = [], [], [], []
    count = 0
    for m in mats:
        f.append(f"usemtl {mat_names[m]}")
        for _, pm, p, n, uv, tri in parts:
            if pm != m:
                continue
            p = p @ rot.T + shift
            n = n @ rot.T
            for k in range(len(p)):
                v.append(f"v {p[k, 0]:.5f} {p[k, 1]:.5f} {p[k, 2]:.5f}")
                vn.append(f"vn {n[k, 0]:.5f} {n[k, 1]:.5f} {n[k, 2]:.5f}")
                vt.append(f"vt {uv[k, 0]:.5f} {1.0 - uv[k, 1]:.5f}")             # glTF UV는 위가 0
            for a, b, c in tri:
                a, b, c = a + count + 1, b + count + 1, c + count + 1
                f.append(f"f {a}/{a}/{a} {b}/{b}/{b} {c}/{c}/{c}")
            count += len(p)
    with open(os.path.join(out, name + ".obj"), "w", encoding="ascii") as fh:
        fh.write("\n".join(lines + v + vt + vn + f) + "\n")

    mtl = []
    for m in mats:
        mtl += [f"newmtl {mat_names[m]}", "Kd 1 1 1", "Ka 0 0 0", "Ks 0.1 0.1 0.1", "Ns 30", "d 1", "illum 2"]
        if g["materials"][m].get("doubleSided"):
            mtl.append("# unity: double_sided")       # 잎처럼 얇은 면: VisualModelSwapper가 뒷면 제거를 끈다
        for key, tag in (("base", "map_Kd"), ("normal", "map_Bump")):
            src = texture_file(g, base, m, key)
            if src:
                suffix = "" if len(mats) == 1 else "_" + g["materials"][m].get("name", str(m)).replace(" ", "_")
                dst = f"{name}{suffix}_{key}{os.path.splitext(src)[1]}"     # 재질마다 다른 파일 (덮어쓰지 않게)
                shutil.copy(src, os.path.join(out, dst))
                mtl.append(f"{tag} {dst}")
        mtl.append("")
    with open(os.path.join(out, name + ".mtl"), "w", encoding="ascii") as fh:
        fh.write("\n".join(mtl))
    size = hi - lo
    print(f"{name}: {count} vertices, size {size[0]:.3f} x {size[1]:.3f} x {size[2]:.3f} m -> {out}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("name", nargs="?")
    ap.add_argument("--nodes", default=None)
    ap.add_argument("--info", action="store_true")
    a = ap.parse_args()
    g, accessor, base = load(a.folder)
    wanted = set(a.nodes.split(",")) if a.nodes else None
    parts = collect(g, accessor, wanted)
    if a.info or not a.name:
        for name, m, p, *_ in parts:
            lo, hi = p.min(0), p.max(0)
            print(f"{name}: material {m}, min {np.round(lo, 3)}, max {np.round(hi, 3)}")
        return
    write(a.name, g, base, parts)


if __name__ == "__main__":
    main()
