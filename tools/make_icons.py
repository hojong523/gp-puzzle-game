"""
tools/make_icons.py
- tools/make_models.py 의 모델을 비스듬히 내려다본 모습으로 그려 인벤토리 아이콘(투명 배경 PNG, 256 px)을 만든다.
- 소프트웨어 렌더러(정점 법선 보간, 4배 슈퍼샘플링, 반사광 + 가장자리 빛). 외부 렌더러·이미지 라이브러리 불필요 (numpy만 사용).
- 결과: Assets/_Project/05_Art/Icons/<이름>.png (+ Sprite 설정 .meta), StageData의 Item Icon에 연결해 쓴다.

사용: python tools/make_icons.py
"""
import os
import struct
import sys
import zlib

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import make_models as mm  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "Assets", "_Project", "05_Art", "Icons")

# 아이콘별 보는 각도 (yaw, pitch): 물건의 특징이 잘 보이게
VIEWS = {"Laptop": (-28, -24), "Phone": (-25, -55), "Book": (-30, -42), "Plant": (-25, -18),
         "Tablet": (-25, -50), "PowerStrip": (-25, -40), "OpenNotebook": (-20, -50), "PencilCase": (-25, -35),
         "Tumbler": (-20, -20), "PlateTray": (-20, -45)}
# 고정 guid (StageData가 이 아이콘을 가리킨다)
GUIDS = {"Laptop": "b1c0a7e4d2f34c51a8e9f0a1b2c3d401", "Phone": "b1c0a7e4d2f34c51a8e9f0a1b2c3d402",
         "Book": "b1c0a7e4d2f34c51a8e9f0a1b2c3d403", "Plant": "b1c0a7e4d2f34c51a8e9f0a1b2c3d404",
         "Tablet": "b1c0a7e4d2f34c51a8e9f0a1b2c3d405", "PowerStrip": "b1c0a7e4d2f34c51a8e9f0a1b2c3d406",
         "OpenNotebook": "b1c0a7e4d2f34c51a8e9f0a1b2c3d407", "PencilCase": "b1c0a7e4d2f34c51a8e9f0a1b2c3d408",
         "Tumbler": "b1c0a7e4d2f34c51a8e9f0a1b2c3d409", "PlateTray": "b1c0a7e4d2f34c51a8e9f0a1b2c3d40a"}


def render(mesh, size=256, yaw=-30, pitch=-30, ss=4, margin=0.1):
    W = H = size * ss
    R = mm.rot_x(pitch) @ mm.rot_y(yaw)
    mn, mx = mesh.bounds()
    c = (mn + mx) / 2

    # 화면에 꽉 차도록 투영 크기를 맞춘다 (직교 투영)
    pts = np.array([R @ (v - c) for tris in mesh.groups.values() for p, _, _ in tris for v in p])
    span = max(pts[:, 0].max() - pts[:, 0].min(), pts[:, 1].max() - pts[:, 1].min())
    f = W * (1 - 2 * margin) / span
    cx = (pts[:, 0].max() + pts[:, 0].min()) / 2
    cy = (pts[:, 1].max() + pts[:, 1].min()) / 2

    color = np.zeros((H, W, 3))
    alpha = np.zeros((H, W))
    zbuf = np.full((H, W), 1e9)
    light = mm.normalize(R @ np.array([0.45, 0.85, -0.35]))
    to_camera = np.array([0, 0, -1.0])      # 카메라는 +Z를 바라본다

    for mat, tris in mesh.groups.items():
        kd = np.array(mm.MATERIALS.get(mat, (0.8, 0.8, 0.8)))
        if mat == "wood_top":
            kd = np.array([0.56, 0.42, 0.31])
        for p, n, _ in tris:
            P = np.array([R @ (v - c) for v in p])
            N = np.array([R @ v for v in n])
            if mm.normalize(N.sum(axis=0))[2] > 0.2:          # 뒷면 (카메라는 +Z를 본다)
                continue
            xs = W / 2 + (P[:, 0] - cx) * f
            ys = H / 2 - (P[:, 1] - cy) * f
            zs = P[:, 2]
            x0, x1 = int(max(0, xs.min())), int(min(W - 1, xs.max() + 1))
            y0, y1 = int(max(0, ys.min())), int(min(H - 1, ys.max() + 1))
            if x1 < x0 or y1 < y0:
                continue
            det = (xs[1] - xs[0]) * (ys[2] - ys[0]) - (xs[2] - xs[0]) * (ys[1] - ys[0])
            if abs(det) < 1e-9:
                continue
            yy, xx = np.mgrid[y0:y1 + 1, x0:x1 + 1] + 0.5
            w1 = ((xx - xs[0]) * (ys[2] - ys[0]) - (xs[2] - xs[0]) * (yy - ys[0])) / det
            w2 = ((xs[1] - xs[0]) * (yy - ys[0]) - (xx - xs[0]) * (ys[1] - ys[0])) / det
            w0 = 1 - w1 - w2
            inside = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6)
            z = w0 * zs[0] + w1 * zs[1] + w2 * zs[2]
            zsub = zbuf[y0:y1 + 1, x0:x1 + 1]
            upd = inside & (z < zsub)
            if not upd.any():
                continue
            nrm = w0[..., None] * N[0] + w1[..., None] * N[1] + w2[..., None] * N[2]
            nrm /= np.linalg.norm(nrm, axis=-1, keepdims=True) + 1e-9
            diffuse = np.clip(nrm @ light, 0, 1)
            half = mm.normalize(light + to_camera)
            spec = np.clip(nrm @ half, 0, 1) ** 24 * 0.25
            rim = (1 - np.clip(nrm @ to_camera, 0, 1)) ** 3 * 0.15
            shade = 0.38 + 0.62 * diffuse
            col = kd[None, None, :] * shade[..., None] + (spec + rim)[..., None]
            zsub[upd] = z[upd]
            color[y0:y1 + 1, x0:x1 + 1][upd] = col[upd]
            alpha[y0:y1 + 1, x0:x1 + 1][upd] = 1.0

    # 슈퍼샘플링 평균 (알파 가중)
    color = (color * alpha[..., None]).reshape(size, ss, size, ss, 3).mean(axis=(1, 3))
    alpha = alpha.reshape(size, ss, size, ss).mean(axis=(1, 3))
    color = color / np.maximum(alpha[..., None], 1e-6)

    # 아래쪽 부드러운 그림자 (알파를 흐리게 해서 아래로 조금 내린다)
    shadow = np.roll(alpha, int(size * 0.03), axis=0)
    for _ in range(6):
        shadow = (shadow + np.roll(shadow, 1, 0) + np.roll(shadow, -1, 0) + np.roll(shadow, 1, 1) + np.roll(shadow, -1, 1)) / 5
    shadow *= 0.35
    out_a = alpha + shadow * (1 - alpha)
    out_rgb = color * alpha[..., None] / np.maximum(out_a[..., None], 1e-6)
    rgba = np.dstack([np.clip(out_rgb, 0, 1) * 255, out_a * 255]).astype(np.uint8)
    return rgba


def write_png(path, rgba):
    h, w, _ = rgba.shape
    raw = b"".join(b"\x00" + rgba[r].tobytes() for r in range(h))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)


SPRITE_META = """fileFormatVersion: 2
guid: {guid}
TextureImporter:
  internalIDToNameTable: []
  externalObjects: {{}}
  serializedVersion: 13
  mipmaps:
    mipMapMode: 0
    enableMipMap: 0
    sRGBTexture: 1
    linearTexture: 0
    fadeOut: 0
    borderMipMap: 0
    mipMapsPreserveCoverage: 0
    alphaTestReferenceValue: 0.5
    mipMapFadeDistanceStart: 1
    mipMapFadeDistanceEnd: 3
  bumpmap:
    convertToNormalMap: 0
    externalNormalMap: 0
    heightScale: 0.25
    normalMapFilter: 0
    flipGreenChannel: 0
  isReadable: 0
  streamingMipmaps: 0
  streamingMipmapsPriority: 0
  vTOnly: 0
  ignoreMipmapLimit: 0
  grayScaleToAlpha: 0
  generateCubemap: 6
  cubemapConvolution: 0
  seamlessCubemap: 0
  textureFormat: 1
  maxTextureSize: 2048
  textureSettings:
    serializedVersion: 2
    filterMode: 1
    aniso: 1
    mipBias: 0
    wrapU: 1
    wrapV: 1
    wrapW: 0
  nPOTScale: 0
  lightmap: 0
  compressionQuality: 50
  spriteMode: 1
  spriteExtrude: 1
  spriteMeshType: 1
  alignment: 0
  spritePivot: {{x: 0.5, y: 0.5}}
  spritePixelsToUnits: 100
  spriteBorder: {{x: 0, y: 0, z: 0, w: 0}}
  spriteGenerateFallbackPhysicsShape: 1
  alphaUsage: 1
  alphaIsTransparency: 1
  spriteTessellationDetail: -1
  textureType: 8
  textureShape: 1
  singleChannelComponent: 0
  flipbookRows: 1
  flipbookColumns: 1
  maxTextureSizeSet: 0
  compressionQualitySet: 0
  textureFormatSet: 0
  ignorePngGamma: 0
  applyGammaDecoding: 0
  swizzle: 50462976
  cookieLightType: 0
  platformSettings:
  - serializedVersion: 4
    buildTarget: DefaultTexturePlatform
    maxTextureSize: 2048
    resizeAlgorithm: 0
    textureFormat: -1
    textureCompression: 1
    compressionQuality: 50
    crunchedCompression: 0
    allowsAlphaSplitting: 0
    overridden: 0
    ignorePlatformSupport: 0
    androidETC2FallbackOverride: 0
    forceMaximumCompressionQuality_BC6H_BC7: 0
  spriteSheet:
    serializedVersion: 2
    sprites: []
    outline: []
    customData:
    physicsShape: []
    bones: []
    spriteID: 5e97eb03825dee720800000000000000
    internalID: 0
    vertices: []
    indices:
    edges: []
    weights: []
    secondaryTextures: []
    spriteCustomMetadata:
      entries: []
    nameFileIdTable: {{}}
  mipmapLimitGroupName:
  pSDRemoveMatte: 0
  userData:
  assetBundleName:
  assetBundleVariant:
"""


def main():
    os.makedirs(OUT, exist_ok=True)
    for name, (yaw, pitch) in VIEWS.items():
        rgba = render(mm.MODELS[name](), yaw=yaw, pitch=pitch)
        path = os.path.join(OUT, name + ".png")
        write_png(path, rgba)
        meta = path + ".meta"
        if not os.path.exists(meta):                     # Unity가 만든 설정이 있으면 그대로 둔다
            with open(meta, "w", encoding="utf-8") as f:
                f.write(SPRITE_META.format(guid=GUIDS[name]))
        print("icon", path)


if __name__ == "__main__":
    sys.exit(main())
