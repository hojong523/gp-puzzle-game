"""
tools/make_models.py
- 장애물·테이블·컵의 로우폴리 3D 모델(OBJ + MTL, 테이블 나무 텍스처 PNG)을 코드로 생성한다.
- 단위 m, Y 위, 원점 = 바닥 가운데. 카메라는 -Z 쪽에서 +Z를 바라본다 (노트북 화면은 -Z, 머그 손잡이는 +X).
- Unity에서는 Tools > Graduate Game > Apply Built-in Models 로 프리팹·씬에 적용한다 (충돌 상자 크기는 그대로).

사용: python tools/make_models.py            (Assets/_Project/05_Art/Models/<이름>/ 에 생성)
     python tools/make_models.py --no-flip  (Unity에서 모델이 좌우 반전되거나 안팎이 뒤집혀 보이면)
"""
import math
import os
import sys

import numpy as np

OUT_ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Assets", "_Project", "05_Art", "Models")


class Mesh:
    """머티리얼별 삼각형 묶음. 정점마다 위치·법선·UV를 가진다 (OBJ에 그대로 쓴다)."""

    def __init__(self):
        self.groups = {}      # material -> list of (positions[3], normals[3], uvs[3])

    def tri(self, mat, p, n, uv=None):
        uv = list(uv) if uv is not None else [(0.0, 0.0)] * 3
        p, n = [np.asarray(v, dtype=float) for v in p], [np.asarray(v, dtype=float) for v in n]
        # 감는 순서를 법선에 맞춘다 (오른손 기준 반시계 = 바깥). 도형 함수마다 순서를 신경 쓰지 않아도 된다.
        if np.dot(np.cross(p[1] - p[0], p[2] - p[0]), n[0] + n[1] + n[2]) < 0:
            p[1], p[2], n[1], n[2], uv[1], uv[2] = p[2], p[1], n[2], n[1], uv[2], uv[1]
        self.groups.setdefault(mat, []).append((p, n, uv))

    def quad(self, mat, p, n, uv=None):
        uv = uv if uv is not None else [(0, 0), (1, 0), (1, 1), (0, 1)]
        self.tri(mat, [p[0], p[1], p[2]], [n[0], n[1], n[2]], [uv[0], uv[1], uv[2]])
        self.tri(mat, [p[0], p[2], p[3]], [n[0], n[2], n[3]], [uv[0], uv[2], uv[3]])

    def merge(self, other, transform=None):
        for mat, tris in other.groups.items():
            for p, n, uv in tris:
                if transform is not None:
                    m, t = transform
                    p = [m @ v + t for v in p]
                    n = [normalize(m @ v) for v in n]
                self.tri(mat, p, n, uv)

    def bounds(self):
        pts = np.array([v for tris in self.groups.values() for p, _, _ in tris for v in p])
        return pts.min(axis=0), pts.max(axis=0)


def normalize(v):
    v = np.asarray(v, dtype=float)
    length = np.linalg.norm(v)
    return v / length if length > 1e-12 else v


def rot_x(deg):
    a = math.radians(deg)
    return np.array([[1, 0, 0], [0, math.cos(a), -math.sin(a)], [0, math.sin(a), math.cos(a)]])


def rot_y(deg):
    a = math.radians(deg)
    return np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]])


def rot_z(deg):
    a = math.radians(deg)
    return np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]])


# ---------------- 기본 도형 ----------------
def rounded_rect(w, d, r, seg=6):
    """XZ 평면의 둥근 사각형 (반시계, 위에서 볼 때)."""
    r = min(r, w / 2 - 1e-4, d / 2 - 1e-4)
    pts = []
    for cx, cz, start in ((w / 2 - r, d / 2 - r, 0), (-w / 2 + r, d / 2 - r, 90), (-w / 2 + r, -d / 2 + r, 180), (w / 2 - r, -d / 2 + r, 270)):
        for i in range(seg + 1):
            a = math.radians(start + 90 * i / seg)
            pts.append((cx + r * math.cos(a), cz + r * math.sin(a)))
    return pts


def circle(r, seg=32):
    return [(r * math.cos(2 * math.pi * i / seg), r * math.sin(2 * math.pi * i / seg)) for i in range(seg)]


def prism(mesh, outline, y0, y1, mat, top_mat=None, bottom=True, top=True, scale_top=1.0, smooth=True, uv_scale=None):
    """XZ 외곽선을 y0 ~ y1 로 세운 기둥. scale_top 으로 위쪽 외곽선을 키우거나 줄인다 (화분처럼)."""
    top_mat = top_mat or mat
    lo = [np.array([x, y0, z]) for x, z in outline]
    hi = [np.array([x * scale_top, y1, z * scale_top]) for x, z in outline]
    n = len(outline)
    # 옆면: 외곽선 방향의 바깥 법선 (smooth면 정점 평균)
    face_normals = []
    for i in range(n):
        a, b = lo[i], lo[(i + 1) % n]
        edge = b - a
        out = normalize(np.array([edge[2], 0.0, -edge[0]]))
        slope = (scale_top - 1.0) * math.hypot(*outline[i]) / max(1e-6, (y1 - y0))
        face_normals.append(normalize(out + np.array([0, -slope * 0.5, 0])))
    for i in range(n):
        j = (i + 1) % n
        if smooth:
            ni = normalize(face_normals[i - 1] + face_normals[i])
            nj = normalize(face_normals[i] + face_normals[j])
        else:
            ni = nj = face_normals[i]
        mesh.quad(mat, [lo[i], lo[j], hi[j], hi[i]], [ni, nj, nj, ni])
    center_lo, center_hi = np.array([0, y0, 0.0]), np.array([0, y1, 0.0])

    def uv_of(p):
        if uv_scale is None:
            return (0.0, 0.0)
        return (p[0] / uv_scale[0] + 0.5, p[2] / uv_scale[1] + 0.5)

    for i in range(n):
        j = (i + 1) % n
        if top:
            mesh.tri(top_mat, [center_hi, hi[j], hi[i]], [np.array([0, 1.0, 0])] * 3, [uv_of(center_hi), uv_of(hi[j]), uv_of(hi[i])])
        if bottom:
            mesh.tri(mat, [center_lo, lo[i], lo[j]], [np.array([0, -1.0, 0])] * 3)


def box(mesh, mn, mx, mat, faces="xXyYzZ"):
    x0, y0, z0 = mn
    x1, y1, z1 = mx
    P = lambda x, y, z: np.array([x, y, z], dtype=float)
    defs = {
        "x": ([P(x0, y0, z1), P(x0, y0, z0), P(x0, y1, z0), P(x0, y1, z1)], (-1, 0, 0)),
        "X": ([P(x1, y0, z0), P(x1, y0, z1), P(x1, y1, z1), P(x1, y1, z0)], (1, 0, 0)),
        "y": ([P(x0, y0, z1), P(x1, y0, z1), P(x1, y0, z0), P(x0, y0, z0)], (0, -1, 0)),
        "Y": ([P(x0, y1, z0), P(x1, y1, z0), P(x1, y1, z1), P(x0, y1, z1)], (0, 1, 0)),
        "z": ([P(x0, y0, z0), P(x1, y0, z0), P(x1, y1, z0), P(x0, y1, z0)], (0, 0, -1)),
        "Z": ([P(x1, y0, z1), P(x0, y0, z1), P(x0, y1, z1), P(x1, y1, z1)], (0, 0, 1)),
    }
    for f in faces:
        pts, nrm = defs[f]
        mesh.quad(mat, pts, [np.array(nrm, dtype=float)] * 4)


def ellipsoid(mesh, center, radii, mat, rot=None, seg=12, rings=8):
    rot = np.eye(3) if rot is None else rot
    center = np.asarray(center, dtype=float)
    radii = np.asarray(radii, dtype=float)

    def point(i, k):
        th = math.pi * k / rings
        ph = 2 * math.pi * i / seg
        unit = np.array([math.sin(th) * math.cos(ph), math.cos(th), math.sin(th) * math.sin(ph)])
        p = rot @ (unit * radii) + center
        nrm = normalize(rot @ (unit / np.where(radii > 1e-9, radii, 1)))
        return p, nrm

    for k in range(rings):
        for i in range(seg):
            a, na = point(i, k)
            b, nb = point(i + 1, k)
            c, nc = point(i + 1, k + 1)
            d, nd = point(i, k + 1)
            mesh.quad(mat, [a, d, c, b], [na, nd, nc, nb])


def torus_arc(mesh, center, R, r, start_deg, end_deg, mat, seg=16, tube=10):
    """XY 평면의 원호 튜브 (머그 손잡이)."""
    center = np.asarray(center, dtype=float)

    def point(i, k):
        u = math.radians(start_deg + (end_deg - start_deg) * i / seg)
        v = 2 * math.pi * k / tube
        ring = np.array([math.cos(u), math.sin(u), 0.0])
        nrm = normalize(ring * math.cos(v) + np.array([0, 0, 1.0]) * math.sin(v))
        return center + ring * R + nrm * r, nrm

    for i in range(seg):
        for k in range(tube):
            a, na = point(i, k)
            b, nb = point(i + 1, k)
            c, nc = point(i + 1, k + 1)
            d, nd = point(i, k + 1)
            mesh.quad(mat, [a, b, c, d], [na, nb, nc, nd])


# ---------------- 모델 ----------------
def laptop():
    m = Mesh()
    w, d, h = 0.34, 0.235, 0.016
    prism(m, rounded_rect(w, d, 0.012), 0.0, h, "laptop_body", top_mat="laptop_deck")
    box(m, (-0.145, h, -0.005), (0.145, h + 0.0015, 0.095), "laptop_keys", faces="YxXzZ")
    box(m, (-0.045, h, -0.095), (0.045, h + 0.0008, -0.035), "laptop_pad", faces="Y")
    # 화면 덮개: 세워서 만든 뒤 뒤쪽 경첩을 기준으로 15도 뒤로 기울인다
    lid = Mesh()
    prism(lid, rounded_rect(w, 0.012, 0.004), 0.0, 0.215, "laptop_body")          # 두께 방향 = Z
    box(lid, (-0.155, 0.012, -0.0062), (0.155, 0.2, -0.0058), "laptop_screen", faces="z")
    box(lid, (-0.163, 0.006, -0.0061), (0.163, 0.207, -0.0059), "laptop_bezel", faces="z")
    m.merge(lid, (rot_x(15), np.array([0, h, d / 2 - 0.008])))
    return m


def phone():
    m = Mesh()
    w, d, h = 0.075, 0.155, 0.008
    prism(m, rounded_rect(w, d, 0.011), 0.0, h, "phone_body", top_mat="phone_glass")
    prism(m, rounded_rect(w - 0.006, d - 0.012, 0.008), h, h + 0.0004, "phone_screen")
    ellipsoid(m, (-0.022, h * 0.5, 0.06), (0.006, 0.0045, 0.006), "phone_camera")
    return m


def book():
    m = Mesh()
    w, d, h = 0.17, 0.24, 0.035
    cover = 0.003
    box(m, (-w / 2, 0, -d / 2), (w / 2, cover, d / 2), "book_cover")                          # 아래 표지
    box(m, (-w / 2, h - cover, -d / 2), (w / 2, h, d / 2), "book_cover")                      # 위 표지
    box(m, (-w / 2, cover, -d / 2), (-w / 2 + 0.006, h - cover, d / 2), "book_cover")         # 책등 (왼쪽)
    box(m, (-w / 2 + 0.006, cover, -d / 2 + 0.004), (w / 2 - 0.004, h - cover, d / 2 - 0.004), "book_pages")
    box(m, (-w / 2 + 0.02, h, -0.05), (w / 2 - 0.02, h + 0.0006, 0.07), "book_label", faces="Y")
    return m


def plant():
    m = Mesh()
    prism(m, circle(0.048, 28), 0.0, 0.085, "pot", scale_top=1.3)
    prism(m, circle(0.066, 28), 0.075, 0.092, "pot_rim")
    prism(m, circle(0.058, 28), 0.08, 0.088, "soil", bottom=False)
    prism(m, circle(0.005, 8), 0.085, 0.13, "stem")
    leaves = [(0, 55, 0.075), (52, 48, 0.07), (104, 58, 0.068), (156, 45, 0.072), (208, 55, 0.07), (260, 50, 0.074), (312, 46, 0.069),
              (26, 20, 0.06), (130, 25, 0.058), (235, 22, 0.06)]
    for yaw, tilt, length in leaves:
        r = rot_y(yaw) @ rot_z(-(90 - tilt))
        center = np.array([0, 0.13, 0]) + r @ np.array([0, length * 0.55, 0])
        ellipsoid(m, center, (0.022, length * 0.6, 0.006), "leaf", rot=r)
    return m


def mug():
    m = Mesh()
    r_out, r_in, h = 0.04, 0.035, 0.095
    prism(m, circle(r_out, 36), 0.0, h, "mug", top=False)
    # 안쪽 벽 (법선 안쪽) + 테두리 + 커피
    inner = Mesh()
    prism(inner, circle(r_in, 36)[::-1], 0.008, h, "mug", top=False, bottom=False)
    m.merge(inner)
    for i in range(36):
        a0, a1 = 2 * math.pi * i / 36, 2 * math.pi * (i + 1) / 36
        p = [np.array([r_in * math.cos(a0), h, r_in * math.sin(a0)]), np.array([r_out * math.cos(a0), h, r_out * math.sin(a0)]),
             np.array([r_out * math.cos(a1), h, r_out * math.sin(a1)]), np.array([r_in * math.cos(a1), h, r_in * math.sin(a1)])]
        m.quad("mug", p[::-1], [np.array([0, 1.0, 0])] * 4)
    prism(m, circle(r_in, 36), 0.07, 0.08, "coffee", bottom=False)
    torus_arc(m, (r_out + 0.004, 0.05, 0), 0.024, 0.0065, -80, 80, "mug")
    return m


def table():
    m = Mesh()
    w, d, top = 2.0, 1.2, 0.06
    prism(m, rounded_rect(w, d, 0.03), -top, 0.0, "wood_edge", top_mat="wood_top", uv_scale=(w, d))
    leg = Mesh()
    prism(leg, rounded_rect(0.06, 0.06, 0.01), -0.75, -top, "wood_leg", top=False)
    for sx in (-1, 1):
        for sz in (-1, 1):
            m.merge(leg, (np.eye(3), np.array([sx * (w / 2 - 0.09), 0, sz * (d / 2 - 0.09)])))
    return m


# ---------------- 스테이지 6 이후 물건 ----------------
def tablet():
    m = Mesh()
    w, d, h = 0.245, 0.172, 0.007
    prism(m, rounded_rect(w, d, 0.012), 0.0, h, "tablet_body", top_mat="tablet_bezel")
    prism(m, rounded_rect(w - 0.018, d - 0.018, 0.006), h, h + 0.0004, "tablet_screen")
    ellipsoid(m, (0.0, h + 0.0004, d / 2 - 0.0045), (0.0018, 0.0006, 0.0018), "phone_camera")
    return m


def power_strip():
    m = Mesh()
    w, d, h = 0.30, 0.055, 0.035
    prism(m, rounded_rect(w, d, 0.01), 0.0, h, "strip_body")
    for i in range(4):
        x = -0.095 + i * 0.058
        prism(m, rounded_rect(0.036, 0.036, 0.008), h, h + 0.0015, "strip_socket", bottom=False)
        socket = m.groups["strip_socket"]
        n = len(rounded_rect(0.036, 0.036, 0.008)) * 3
        socket[-n:] = [([v + np.array([x, 0, 0]) for v in p], nn, uv) for p, nn, uv in socket[-n:]]
        for hx in (-0.007, 0.007):
            box(m, (x + hx - 0.0018, h + 0.0015, -0.0035), (x + hx + 0.0018, h + 0.0018, 0.0035), "strip_hole", faces="Y")
    box(m, (w / 2 - 0.03, h, -0.012), (w / 2 - 0.012, h + 0.006, 0.012), "strip_switch")
    # 전원선: 끝에서 조금 나와 테이블 위에 놓인 짧은 선
    cable = Mesh()
    prism(cable, circle(0.004, 10), 0.0, 0.06, "strip_cable")
    m.merge(cable, (rot_z(90), np.array([-w / 2, 0.004, 0.0])))
    return m


def open_notebook():
    m = Mesh()
    w, d = 0.42, 0.30
    box(m, (-w / 2, 0.0, -d / 2), (w / 2, 0.003, d / 2), "note_cover")
    for side in (-1, 1):
        page = Mesh()
        box(page, (0.0, 0.0, -d / 2 + 0.008), (w / 2 - 0.008, 0.008, d / 2 - 0.008), "note_paper")
        for k in range(11):
            z = -d / 2 + 0.035 + k * 0.023
            box(page, (0.02, 0.0081, z - 0.0007), (w / 2 - 0.03, 0.0083, z + 0.0007), "note_line", faces="Y")
        rot = rot_z(-2.5) if side > 0 else rot_y(180) @ rot_z(-2.5)
        m.merge(page, (rot, np.array([0.003 * side, 0.003, 0.0])))
    for k in range(9):                                   # 스프링
        z = -d / 2 + 0.03 + k * 0.03
        torus_arc(m, (0.0, 0.009, z), 0.0065, 0.0012, 0, 180, "note_ring", seg=8, tube=6)
    return m


def pencil_case():
    m = Mesh()
    # 천 필통 (둥근 상자 + 위가 볼록한 덮개), 앞쪽(-Z)으로 조금 치우쳐 있다
    case = Mesh()
    prism(case, rounded_rect(0.18, 0.046, 0.021), 0.0, 0.034, "case_fabric")
    ellipsoid(case, (0.0, 0.034, 0.0), (0.088, 0.011, 0.022), "case_fabric", seg=20, rings=8)
    box(case, (-0.08, 0.0448, -0.0015), (0.08, 0.0462, 0.0015), "case_zip", faces="Y")
    ellipsoid(case, (0.084, 0.03, 0.0), (0.007, 0.011, 0.0035), "case_zip")
    m.merge(case, (np.eye(3), np.array([0.0, 0.0, -0.012])))
    # 펜 두 자루: 하나는 필통 위에 비스듬히 걸쳐 있고, 하나는 옆 테이블에 놓여 있다 (불규칙한 윤곽)
    for color, pos, yaw, tilt in (("pen_blue", (-0.07, 0.05, -0.006), 12, 5), ("pen_red", (-0.065, 0.0045, 0.026), -6, 0)):
        pen = Mesh()
        prism(pen, circle(0.0045, 10), 0.0, 0.125, color)
        prism(pen, circle(0.0045, 10), 0.125, 0.14, "pen_tip", scale_top=0.15)
        box(pen, (-0.0012, 0.02, 0.0035), (0.0012, 0.045, 0.0055), "pen_tip")       # 클립
        m.merge(pen, (rot_y(yaw) @ rot_z(-90 + tilt), np.array(pos)))
    return m


def tumbler():
    m = Mesh()
    prism(m, circle(0.036, 32), 0.0, 0.165, "tumbler_body")
    prism(m, circle(0.0365, 32), 0.07, 0.1, "tumbler_band", bottom=False, top=False)
    prism(m, circle(0.038, 32), 0.165, 0.195, "tumbler_lid")
    prism(m, circle(0.012, 16), 0.195, 0.205, "tumbler_lid")
    return m


def plate_tray():
    m = Mesh()
    w, d = 0.36, 0.26
    prism(m, rounded_rect(w, d, 0.03), 0.0, 0.016, "tray", top_mat="tray_top")
    prism(m, circle(0.095, 36), 0.016, 0.026, "plate", scale_top=1.0)
    prism(m, circle(0.06, 36), 0.026, 0.0262, "plate_center", bottom=False)
    # 접시를 왼쪽으로 옮긴다
    for key in ("plate", "plate_center"):
        m.groups[key] = [([v + np.array([-0.045, 0, 0]) for v in p], nn, uv) for p, nn, uv in m.groups[key]]
    # 수저: 숟가락(손잡이 + 머리), 포크(손잡이 + 머리)
    box(m, (0.105, 0.016, -0.09), (0.113, 0.019, 0.07), "cutlery", faces="xXYzZ")
    ellipsoid(m, (0.109, 0.019, 0.088), (0.014, 0.004, 0.022), "cutlery")
    box(m, (0.135, 0.016, -0.09), (0.143, 0.019, 0.06), "cutlery", faces="xXYzZ")
    for k in range(4):
        x = 0.131 + k * 0.0055
        box(m, (x, 0.016, 0.06), (x + 0.0022, 0.019, 0.098), "cutlery", faces="xXYzZ")
    return m


MATERIALS = {
    "laptop_body": (0.55, 0.57, 0.62), "laptop_deck": (0.62, 0.64, 0.68), "laptop_keys": (0.12, 0.12, 0.14),
    "laptop_pad": (0.5, 0.52, 0.56), "laptop_screen": (0.18, 0.35, 0.65), "laptop_bezel": (0.06, 0.06, 0.07),
    "phone_body": (0.15, 0.16, 0.2), "phone_glass": (0.08, 0.08, 0.1), "phone_screen": (0.12, 0.22, 0.45), "phone_camera": (0.03, 0.03, 0.03),
    "book_cover": (0.62, 0.16, 0.16), "book_pages": (0.94, 0.91, 0.82), "book_label": (0.9, 0.78, 0.4),
    "pot": (0.74, 0.40, 0.26), "pot_rim": (0.78, 0.44, 0.29), "soil": (0.24, 0.16, 0.1), "stem": (0.25, 0.45, 0.2), "leaf": (0.22, 0.58, 0.26),
    "mug": (0.95, 0.95, 0.93), "coffee": (0.25, 0.14, 0.08),
    "tablet_body": (0.72, 0.73, 0.76), "tablet_bezel": (0.07, 0.07, 0.08), "tablet_screen": (0.14, 0.28, 0.52),
    "strip_body": (0.93, 0.93, 0.91), "strip_socket": (0.82, 0.82, 0.8), "strip_hole": (0.12, 0.12, 0.12), "strip_switch": (0.85, 0.2, 0.18),
    "strip_cable": (0.92, 0.92, 0.9),
    "note_cover": (0.2, 0.3, 0.55), "note_paper": (0.97, 0.96, 0.92), "note_line": (0.62, 0.72, 0.85), "note_ring": (0.55, 0.56, 0.6),
    "case_fabric": (0.2, 0.25, 0.42), "case_zip": (0.75, 0.75, 0.78), "pen_blue": (0.15, 0.35, 0.8), "pen_red": (0.8, 0.2, 0.2), "pen_tip": (0.85, 0.85, 0.85),
    "tumbler_body": (0.2, 0.55, 0.6), "tumbler_band": (0.16, 0.42, 0.47), "tumbler_lid": (0.25, 0.27, 0.3),
    "tray": (0.55, 0.42, 0.3), "tray_top": (0.62, 0.48, 0.35), "plate": (0.96, 0.96, 0.95), "plate_center": (0.9, 0.91, 0.92), "cutlery": (0.78, 0.79, 0.82),
    "wood_top": (1.0, 1.0, 1.0), "wood_edge": (0.42, 0.31, 0.23), "wood_leg": (0.36, 0.27, 0.2),
}
TEXTURES = {"wood_top": "wood.png"}


def wood_texture(path, size=1024):
    """잔잔한 직선 나뭇결 (PNG, 의존성 없이 zlib로 저장). 결은 테이블 긴 방향(u)을 따라 흐르고, 대비를 낮게 둔다."""
    import struct
    import zlib
    rng = np.random.default_rng(5)

    def smooth(values, sigma):
        k = np.exp(-0.5 * (np.arange(-3 * sigma, 3 * sigma + 1) / sigma) ** 2)
        k /= k.sum()
        padded = np.concatenate([values[-len(k):], values, values[:len(k)]])      # 이어 붙여도 끊기지 않게
        return np.convolve(padded, k, mode="same")[len(k):-len(k)]

    # 결 방향에 수직(v)으로 바뀌는 줄무늬: 굵은 띠 + 가는 결 + 아주 가는 결
    rows = (0.55 * smooth(rng.random(size), 18) + 0.3 * smooth(rng.random(size), 4) + 0.15 * smooth(rng.random(size), 1.2))
    rows = (rows - rows.min()) / (rows.max() - rows.min())
    v = np.arange(size)
    u = np.arange(size)
    # 결이 아주 약하게 흔들리도록 u를 따라 몇 픽셀만 밀어 준다
    shift = (3.0 * np.sin(u / size * 2 * np.pi * 2) + 1.5 * np.sin(u / size * 2 * np.pi * 5 + 1.3)).astype(int)
    idx = (v[:, None] + shift[None, :]) % size
    grain = rows[idx]
    along = smooth(rng.random(size), 40)                                          # 결 방향의 아주 느린 밝기 변화
    along = (along - along.min()) / (along.max() - along.min())
    tone = 0.82 + 0.18 * grain + 0.05 * (along[None, :] - 0.5)
    light = np.array([0.56, 0.42, 0.31])
    img = np.clip(light[None, None, :] * tone[..., None] * 255, 0, 255).astype(np.uint8)
    raw = b"".join(b"\x00" + img[r].tobytes() for r in range(size))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)


FLIP_X = "--no-flip" not in sys.argv


def write_obj(mesh, name, folder):
    os.makedirs(folder, exist_ok=True)
    mtl_name = name + ".mtl"
    lines = [f"# {name} - generated by tools/make_models.py (units: m, Y up, origin at the bottom center)", f"mtllib {mtl_name}", f"o {name}"]
    v_lines, vn_lines, vt_lines, f_lines = [], [], [], []
    idx = 0
    for mat, tris in mesh.groups.items():
        f_lines.append(f"usemtl {mat}")
        for p, n, uv in tris:
            face = []
            for k in range(3):
                idx += 1
                # Unity는 OBJ를 오른손 좌표로 보고 X를 뒤집으므로 X를 미리 뒤집고 감는 순서를 바꾼다.
                sx = -1 if FLIP_X else 1
                v_lines.append(f"v {sx * p[k][0]:.5f} {p[k][1]:.5f} {p[k][2]:.5f}")
                vn_lines.append(f"vn {sx * n[k][0]:.5f} {n[k][1]:.5f} {n[k][2]:.5f}")
                vt_lines.append(f"vt {uv[k][0]:.5f} {uv[k][1]:.5f}")
                face.append(f"{idx}/{idx}/{idx}")
            f_lines.append("f " + " ".join(face[::-1] if FLIP_X else face))
    with open(os.path.join(folder, name + ".obj"), "w", encoding="ascii") as f:
        f.write("\n".join(lines + v_lines + vt_lines + vn_lines + f_lines) + "\n")

    mtl = []
    for mat in mesh.groups:
        r, g, b = MATERIALS.get(mat, (0.8, 0.8, 0.8))
        mtl += [f"newmtl {mat}", f"Kd {r:.3f} {g:.3f} {b:.3f}", "Ka 0 0 0", "Ks 0.1 0.1 0.1", "Ns 30", "d 1", "illum 2"]
        if mat in TEXTURES:
            mtl.append(f"map_Kd {TEXTURES[mat]}")
            wood_texture(os.path.join(folder, TEXTURES[mat]))
        mtl.append("")
    with open(os.path.join(folder, mtl_name), "w", encoding="ascii") as f:
        f.write("\n".join(mtl))


MODELS = {"Laptop": laptop, "Phone": phone, "Book": book, "Plant": plant, "CoffeeMug": mug, "Table": table,
          "Tablet": tablet, "PowerStrip": power_strip, "OpenNotebook": open_notebook, "PencilCase": pencil_case,
          "Tumbler": tumbler, "PlateTray": plate_tray}


def main():
    for name, build in MODELS.items():
        mesh = build()
        write_obj(mesh, name, os.path.join(OUT_ROOT, name))
        mn, mx = mesh.bounds()
        size = mx - mn
        tris = sum(len(t) for t in mesh.groups.values())
        print(f"{name:10s} size {size[0]:.3f} x {size[1]:.3f} x {size[2]:.3f} m, {tris} triangles")


if __name__ == "__main__":
    sys.exit(main())
