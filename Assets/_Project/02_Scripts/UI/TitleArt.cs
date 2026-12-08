using System.Collections.Generic;
using UnityEngine;

// Procedural textures for the title screen (no image files needed): night-sky background, glass / glowing buttons,
// orbit ring, line icons. All shapes are drawn with signed distances so edges are anti-aliased.
public static class TitleArt
{
    private static Texture2D NewTexture(int w, int h)
    {
        var tex = new Texture2D(w, h, TextureFormat.RGBA32, false);
        tex.wrapMode = TextureWrapMode.Clamp;
        tex.filterMode = FilterMode.Bilinear;
        return tex;
    }

    private static Texture2D Finish(Texture2D tex, Color[] pixels, List<Object> owned)
    {
        tex.SetPixels(pixels);
        tex.Apply(false, true);
        owned?.Add(tex);
        return tex;
    }

    public static Sprite ToSprite(Texture2D tex, List<Object> owned)
    {
        Sprite sprite = Sprite.Create(tex, new Rect(0, 0, tex.width, tex.height), new Vector2(0.5f, 0.5f), 100f);
        owned?.Add(sprite);
        return sprite;
    }

    // Signed distance to a rounded box spanning (0,0)-(w,h). Negative inside.
    private static float RoundedBox(float px, float py, float w, float h, float r)
    {
        float qx = Mathf.Abs(px - w * 0.5f) - (w * 0.5f - r);
        float qy = Mathf.Abs(py - h * 0.5f) - (h * 0.5f - r);
        float ox = Mathf.Max(qx, 0f), oy = Mathf.Max(qy, 0f);
        return Mathf.Sqrt(ox * ox + oy * oy) + Mathf.Min(Mathf.Max(qx, qy), 0f) - r;
    }

    private static float Segment(Vector2 p, Vector2 a, Vector2 b)
    {
        Vector2 ab = b - a;
        float t = Mathf.Clamp01(Vector2.Dot(p - a, ab) / ab.sqrMagnitude);
        return Vector2.Distance(p, a + ab * t);
    }

    // ---------------- Background: dusk sky, sunset glow, city bokeh, desk edge, vignette ----------------
    // Only every fourth bokeh light is drawn and the sun glow is toned down, so the menu stays calm.
    // calm: quieter still for screens with content over it (stage select): every fifth bokeh light, a fainter city
    // silhouette and fewer lit windows. The random sequence is the same, so the layout matches the main menu.
    public static Texture2D Background(int w, int h, List<Object> owned, bool calm = false)
    {
        var px = new Color[w * h];
        Color top = new Color(0.05f, 0.08f, 0.20f), mid = new Color(0.20f, 0.22f, 0.45f), low = new Color(0.30f, 0.24f, 0.40f);
        Color sun = new Color(1.0f, 0.62f, 0.35f);
        Vector2 sunPos = new Vector2(0.82f, 0.40f);

        for (int y = 0; y < h; y++)
        {
            float v = (y + 0.5f) / h;
            Color sky = v > 0.55f ? Color.Lerp(mid, top, (v - 0.55f) / 0.45f) : Color.Lerp(low, mid, v / 0.55f);
            for (int x = 0; x < w; x++)
            {
                float u = (x + 0.5f) / w;
                Vector2 d = new Vector2((u - sunPos.x) * 1.6f, v - sunPos.y);
                Color c = sky + sun * (0.40f * Mathf.Exp(-d.sqrMagnitude / 0.02f) + 0.19f * Mathf.Exp(-d.sqrMagnitude / 0.12f));
                px[y * w + x] = c;
            }
        }

        // City silhouette with lit windows
        var rng = new System.Random(7);
        Color building = new Color(0.10f, 0.11f, 0.22f);
        for (int b = 0; b < 46; b++)
        {
            int bw = rng.Next(w / 60, w / 22);
            int bx = rng.Next(-bw / 2, w);
            int bh = (int)(h * (0.10f + 0.28f * (float)rng.NextDouble()));
            int baseY = (int)(h * 0.22f);
            float depth = 0.55f + 0.45f * (float)rng.NextDouble();
            for (int y = baseY; y < Mathf.Min(h, baseY + bh); y++)
                for (int x = Mathf.Max(0, bx); x < Mathf.Min(w, bx + bw); x++)
                {
                    int i = y * w + x;
                    px[i] = Color.Lerp(px[i], building, (calm ? 0.3f : 0.55f) * depth);
                    if ((x - bx) % 6 < 2 && (y - baseY) % 8 < 3 && rng.NextDouble() < 0.18)
                        px[i] += new Color(1f, 0.8f, 0.5f) * (calm ? 0.08f : 0.35f);
                }
        }

        // Bokeh lights
        for (int k = 0; k < 70; k++)
        {
            float cx = (float)rng.NextDouble() * w;
            float cy = h * (0.20f + 0.30f * (float)rng.NextDouble());
            float r = h * (0.006f + 0.016f * (float)rng.NextDouble());
            Color col = rng.NextDouble() < 0.6 ? new Color(1f, 0.75f, 0.45f) : new Color(0.55f, 0.7f, 1f);
            float strength = 0.15f + 0.3f * (float)rng.NextDouble();
            if (k % (calm ? 5 : 4) != 0)
                continue;
            if (calm)
                strength *= 0.6f;
            for (int y = Mathf.Max(0, (int)(cy - r - 2)); y < Mathf.Min(h, (int)(cy + r + 2)); y++)
                for (int x = Mathf.Max(0, (int)(cx - r - 2)); x < Mathf.Min(w, (int)(cx + r + 2)); x++)
                {
                    float dist = Vector2.Distance(new Vector2(x + 0.5f, y + 0.5f), new Vector2(cx, cy));
                    float a = Mathf.Clamp01(r - dist + 0.5f) * strength;
                    px[y * w + x] += col * a;
                }
        }

        // Desk: dark surface at the bottom with a soft edge highlight
        Color desk = new Color(0.10f, 0.09f, 0.12f), deskFar = new Color(0.22f, 0.19f, 0.24f);
        float deskTop = 0.22f;
        for (int y = 0; y < (int)(h * deskTop) + 2; y++)
        {
            float v = (y + 0.5f) / h;
            float edge = Mathf.Clamp01((h * deskTop - y) / 2f);
            Color c = Color.Lerp(desk, deskFar, v / deskTop) + new Color(0.9f, 0.7f, 0.6f) * 0.25f * Mathf.Exp(-Mathf.Pow((deskTop - v) * 60f, 2f));
            for (int x = 0; x < w; x++)
            {
                int i = y * w + x;
                px[i] = Color.Lerp(px[i], c + sun * 0.08f * Mathf.Clamp01(1f - Mathf.Abs((x + 0.5f) / w - sunPos.x) * 2f), edge);
            }
        }

        // Vignette
        for (int y = 0; y < h; y++)
            for (int x = 0; x < w; x++)
            {
                float u = (x + 0.5f) / w - 0.5f, v = (y + 0.5f) / h - 0.5f;
                float vig = 1f - 0.75f * (u * u + v * v * 1.4f);
                Color c = px[y * w + x] * vig;
                c.a = 1f;
                px[y * w + x] = c;
            }

        return Finish(NewTexture(w, h), px, owned);
    }

    // ---------------- Rounded rectangle (button / panel) ----------------
    // Horizontal gradient fill, optional border and top highlight (glass look).
    public static Texture2D RoundedRect(int w, int h, float radius, Color left, Color right, Color border, float borderWidth,
        float highlight, List<Object> owned)
    {
        var px = new Color[w * h];
        for (int y = 0; y < h; y++)
            for (int x = 0; x < w; x++)
            {
                float d = RoundedBox(x + 0.5f, y + 0.5f, w, h, radius);
                float coverage = Mathf.Clamp01(0.5f - d);
                if (coverage <= 0f) { px[y * w + x] = Color.clear; continue; }

                Color c = Color.Lerp(left, right, (x + 0.5f) / w);
                float top = Mathf.Clamp01(((y + 0.5f) / h - 0.5f) * 2f);
                c = new Color(Mathf.Lerp(c.r, 1f, highlight * top * 0.35f), Mathf.Lerp(c.g, 1f, highlight * top * 0.35f),
                              Mathf.Lerp(c.b, 1f, highlight * top * 0.35f), c.a);
                if (borderWidth > 0f)
                    c = Color.Lerp(c, border, Mathf.Clamp01(d + borderWidth + 0.5f));
                c.a *= coverage;
                px[y * w + x] = c;
            }
        return Finish(NewTexture(w, h), px, owned);
    }

    // Soft glow around a rounded rectangle of size (w, h); the texture is larger by margin on each side.
    public static Texture2D Glow(int w, int h, float radius, int margin, Color color, List<Object> owned)
    {
        int tw = w + margin * 2, th = h + margin * 2;
        var px = new Color[tw * th];
        float sigma = margin * 0.38f;
        for (int y = 0; y < th; y++)
            for (int x = 0; x < tw; x++)
            {
                float d = RoundedBox(x + 0.5f - margin, y + 0.5f - margin, w, h, radius);
                float a = d <= 0f ? 1f : Mathf.Exp(-(d * d) / (2f * sigma * sigma));
                px[y * tw + x] = new Color(color.r, color.g, color.b, color.a * a);
            }
        return Finish(NewTexture(tw, th), px, owned);
    }

    // ---------------- Orbit ring with glowing dots ----------------
    public static Texture2D OrbitRing(int w, int h, Color color, List<Object> owned)
    {
        var px = new Color[w * h];
        float a = w * 0.47f, b = h * 0.40f;
        float[] dotAngles = { 0.35f, 1.9f, 3.5f, 5.4f };
        var dots = new Vector2[dotAngles.Length];
        for (int i = 0; i < dots.Length; i++)
            dots[i] = new Vector2(a * Mathf.Cos(dotAngles[i]), b * Mathf.Sin(dotAngles[i]));

        for (int y = 0; y < h; y++)
            for (int x = 0; x < w; x++)
            {
                float X = x + 0.5f - w * 0.5f, Y = y + 0.5f - h * 0.5f;
                float f = X * X / (a * a) + Y * Y / (b * b) - 1f;
                float grad = 2f * Mathf.Sqrt(X * X / (a * a * a * a) + Y * Y / (b * b * b * b));
                float d = Mathf.Abs(f / Mathf.Max(grad, 1e-5f));
                float angle = Mathf.Atan2(Y / b, X / a);
                float fade = 0.25f + 0.75f * Mathf.Pow((Mathf.Sin(angle + 0.9f) + 1f) * 0.5f, 1.5f);
                float alpha = (Mathf.Clamp01(1.0f - d) + 0.15f * Mathf.Exp(-d * d / 50f)) * fade;     // thin line, faint halo

                Vector2 p = new Vector2(X, Y);
                foreach (Vector2 dot in dots)
                {
                    float dd = Vector2.Distance(p, dot);
                    alpha += Mathf.Clamp01(3.2f - dd) + 0.3f * Mathf.Exp(-dd * dd / 60f);
                }
                px[y * w + x] = new Color(color.r, color.g, color.b, Mathf.Clamp01(alpha) * color.a);
            }
        return Finish(NewTexture(w, h), px, owned);
    }

    // ---------------- Line icons (normalized polylines, y up) ----------------
    public static Texture2D LineIcon(int size, Vector2[][] polylines, float thickness, Color color, List<Object> owned)
    {
        var px = new Color[size * size];
        for (int y = 0; y < size; y++)
            for (int x = 0; x < size; x++)
            {
                Vector2 p = new Vector2((x + 0.5f) / size, (y + 0.5f) / size) * size;
                float d = float.MaxValue;
                foreach (Vector2[] line in polylines)
                    for (int i = 0; i + 1 < line.Length; i++)
                        d = Mathf.Min(d, Segment(p, line[i] * size, line[i + 1] * size));
                float alpha = Mathf.Clamp01(thickness * 0.5f - d + 0.5f) + 0.25f * Mathf.Exp(-d * d / (thickness * thickness * 4f));
                px[y * size + x] = new Color(color.r, color.g, color.b, Mathf.Clamp01(alpha) * color.a);
            }
        return Finish(NewTexture(size, size), px, owned);
    }

    public static Texture2D PlayIcon(int size, Color color, List<Object> owned)
    {
        var px = new Color[size * size];
        Vector2 a = new Vector2(0.30f, 0.20f) * size, b = new Vector2(0.30f, 0.80f) * size, c = new Vector2(0.82f, 0.50f) * size;
        for (int y = 0; y < size; y++)
            for (int x = 0; x < size; x++)
            {
                Vector2 p = new Vector2(x + 0.5f, y + 0.5f);
                float edge = Mathf.Min(Segment(p, a, b), Mathf.Min(Segment(p, b, c), Segment(p, c, a)));
                bool inside = Cross(b - a, p - a) <= 0f && Cross(c - b, p - b) <= 0f && Cross(a - c, p - c) <= 0f;
                float alpha = inside ? Mathf.Clamp01(0.5f + edge) : Mathf.Clamp01(0.5f - edge);
                px[y * size + x] = new Color(color.r, color.g, color.b, alpha * color.a);
            }
        return Finish(NewTexture(size, size), px, owned);
    }

    // Filled polygon (normalized vertices, y up), anti-aliased edges. Even-odd rule, so star shapes work.
    public static Texture2D FilledPolygon(int size, Vector2[] vertices, Color color, List<Object> owned)
    {
        var px = new Color[size * size];
        var pts = new Vector2[vertices.Length];
        for (int i = 0; i < pts.Length; i++)
            pts[i] = vertices[i] * size;

        for (int y = 0; y < size; y++)
            for (int x = 0; x < size; x++)
            {
                Vector2 p = new Vector2(x + 0.5f, y + 0.5f);
                bool inside = false;
                float edge = float.MaxValue;
                for (int i = 0, j = pts.Length - 1; i < pts.Length; j = i++)
                {
                    if ((pts[i].y > p.y) != (pts[j].y > p.y) &&
                        p.x < (pts[j].x - pts[i].x) * (p.y - pts[i].y) / (pts[j].y - pts[i].y) + pts[i].x)
                        inside = !inside;
                    edge = Mathf.Min(edge, Segment(p, pts[j], pts[i]));
                }
                float alpha = inside ? Mathf.Clamp01(0.5f + edge) : Mathf.Clamp01(0.5f - edge);
                px[y * size + x] = new Color(color.r, color.g, color.b, alpha * color.a);
            }
        return Finish(NewTexture(size, size), px, owned);
    }

    public static Vector2[] StarShape()
    {
        var pts = new Vector2[10];
        for (int i = 0; i < 10; i++)
        {
            float r = i % 2 == 0 ? 0.46f : 0.19f;
            float t = Mathf.PI / 2f + i * Mathf.PI / 5f;
            pts[i] = new Vector2(0.5f + r * Mathf.Cos(t), 0.47f + r * Mathf.Sin(t));
        }
        return pts;
    }

    public static readonly Vector2[][] ArrowLeftIcon =
    {
        new[] { new Vector2(0.78f, 0.5f), new Vector2(0.24f, 0.5f) },
        new[] { new Vector2(0.46f, 0.28f), new Vector2(0.24f, 0.5f), new Vector2(0.46f, 0.72f) },
    };

    public static readonly Vector2[][] ChevronRightIcon =
    {
        new[] { new Vector2(0.38f, 0.22f), new Vector2(0.64f, 0.5f), new Vector2(0.38f, 0.78f) },
    };

    public static readonly Vector2[][] ChevronLeftIcon =
    {
        new[] { new Vector2(0.62f, 0.22f), new Vector2(0.36f, 0.5f), new Vector2(0.62f, 0.78f) },
    };

    public static readonly Vector2[][] LockIcon =
    {
        new[] { new Vector2(0.22f, 0.12f), new Vector2(0.78f, 0.12f), new Vector2(0.78f, 0.52f), new Vector2(0.22f, 0.52f), new Vector2(0.22f, 0.12f) },
        new[] { new Vector2(0.34f, 0.52f), new Vector2(0.34f, 0.68f), new Vector2(0.40f, 0.80f), new Vector2(0.50f, 0.84f),
                new Vector2(0.60f, 0.80f), new Vector2(0.66f, 0.68f), new Vector2(0.66f, 0.52f) },
        new[] { new Vector2(0.50f, 0.36f), new Vector2(0.50f, 0.26f) },
    };

    public static readonly Vector2[][] CheckIcon =
    {
        new[] { new Vector2(0.24f, 0.50f), new Vector2(0.43f, 0.31f), new Vector2(0.78f, 0.70f) },
    };

    public static readonly Vector2[][] BulbIcon =
    {
        new[] { new Vector2(0.40f, 0.30f), new Vector2(0.36f, 0.42f), new Vector2(0.28f, 0.52f), new Vector2(0.27f, 0.64f),
                new Vector2(0.33f, 0.76f), new Vector2(0.44f, 0.83f), new Vector2(0.56f, 0.83f), new Vector2(0.67f, 0.76f),
                new Vector2(0.73f, 0.64f), new Vector2(0.72f, 0.52f), new Vector2(0.64f, 0.42f), new Vector2(0.60f, 0.30f), new Vector2(0.40f, 0.30f) },
        new[] { new Vector2(0.41f, 0.22f), new Vector2(0.59f, 0.22f) },
        new[] { new Vector2(0.44f, 0.14f), new Vector2(0.56f, 0.14f) },
    };

    // Top-down stage preview: table, this stage's Target Zone (world X -1..1 -> left..right, Z -0.6..0.6 -> bottom..top).
    // fixedObjects: footprints (world X, Z in meters) of objects already on the table, drawn as grey boxes;
    // fixedElectronics: the same for electronic ones, drawn in orange. backdrop: colour around the table (default dark blue).
    public static Texture2D StageMap(int w, int h, Vector2 zoneCenterXZ, Vector2 zoneSize, List<Object> owned, List<Rect> fixedObjects = null,
        List<Rect> fixedElectronics = null, Color? backdrop = null)
    {
        Color outside = backdrop ?? new Color(0.08f, 0.10f, 0.18f, 0.55f);
        var px = new Color[w * h];
        const float tableW = 2f, tableD = 1.2f;
        float margin = 10f;
        float scale = Mathf.Min((w - margin * 2f) / tableW, (h - margin * 2f) / tableD);
        float tw = tableW * scale, th = tableD * scale;
        float ox = (w - tw) * 0.5f, oy = (h - th) * 0.5f;
        float zx = ox + (zoneCenterXZ.x + tableW * 0.5f) * scale, zy = oy + (zoneCenterXZ.y + tableD * 0.5f) * scale;
        float zhw = zoneSize.x * 0.5f * scale, zhh = zoneSize.y * 0.5f * scale;

        Color woodA = new Color(0.36f, 0.27f, 0.22f), woodB = new Color(0.46f, 0.35f, 0.28f);
        Color zone = new Color(0.30f, 0.95f, 0.45f);
        for (int y = 0; y < h; y++)
            for (int x = 0; x < w; x++)
            {
                float d = RoundedBox(x + 0.5f - ox, y + 0.5f - oy, tw, th, 8f);
                Color c = outside;
                if (d < 0.5f)
                {
                    float grain = 0.5f + 0.5f * Mathf.Sin((y + 0.5f) * 0.55f + Mathf.Sin(x * 0.05f) * 2f);
                    Color wood = Color.Lerp(woodA, woodB, grain * 0.6f + (y + 0.5f) / h * 0.4f);
                    wood.a = 1f;
                    c = Color.Lerp(c, wood, Mathf.Clamp01(0.5f - d));
                }

                if (fixedObjects != null || fixedElectronics != null)
                {
                    var world = new Vector2((x + 0.5f - ox) / scale - tableW * 0.5f, (y + 0.5f - oy) / scale - tableD * 0.5f);
                    if (fixedObjects != null && fixedObjects.Exists(r => r.Contains(world)))
                        c = new Color(0.66f, 0.70f, 0.78f, 1f);
                    if (fixedElectronics != null && fixedElectronics.Exists(r => r.Contains(world)))
                        c = new Color(1.0f, 0.62f, 0.30f, 1f);
                }

                float dz = Mathf.Max(Mathf.Abs(x + 0.5f - zx) - zhw, Mathf.Abs(y + 0.5f - zy) - zhh);
                if (dz < 0.5f)
                    c = Color.Lerp(c, new Color(zone.r, zone.g, zone.b, 1f), 0.45f * Mathf.Clamp01(0.5f - dz));
                if (Mathf.Abs(dz) < 1.2f)
                    c = Color.Lerp(c, new Color(0.7f, 1f, 0.75f, 1f), Mathf.Clamp01(1.2f - Mathf.Abs(dz)));
                px[y * w + x] = c;
            }
        return Finish(NewTexture(w, h), px, owned);
    }

    private static float Cross(Vector2 u, Vector2 v)
    {
        return u.x * v.y - u.y * v.x;
    }

    public static readonly Vector2[][] ExitIcon =
    {
        new[] { new Vector2(0.55f, 0.22f), new Vector2(0.22f, 0.22f), new Vector2(0.22f, 0.78f), new Vector2(0.55f, 0.78f) },
        new[] { new Vector2(0.42f, 0.50f), new Vector2(0.84f, 0.50f) },
        new[] { new Vector2(0.70f, 0.36f), new Vector2(0.84f, 0.50f), new Vector2(0.70f, 0.64f) },
    };

    // Three slider tracks with knobs at different positions (settings)
    public static readonly Vector2[][] SlidersIcon =
    {
        new[] { new Vector2(0.16f, 0.72f), new Vector2(0.27f, 0.72f) }, Circle(new Vector2(0.35f, 0.72f), 0.08f, 16), new[] { new Vector2(0.43f, 0.72f), new Vector2(0.84f, 0.72f) },
        new[] { new Vector2(0.16f, 0.50f), new Vector2(0.57f, 0.50f) }, Circle(new Vector2(0.65f, 0.50f), 0.08f, 16), new[] { new Vector2(0.73f, 0.50f), new Vector2(0.84f, 0.50f) },
        new[] { new Vector2(0.16f, 0.28f), new Vector2(0.37f, 0.28f) }, Circle(new Vector2(0.45f, 0.28f), 0.08f, 16), new[] { new Vector2(0.53f, 0.28f), new Vector2(0.84f, 0.28f) },
    };

    public static readonly Vector2[][] HelpIcon =
    {
        // circle approximated by a polygon + question mark
        Circle(new Vector2(0.5f, 0.5f), 0.36f, 28),
        new[] { new Vector2(0.38f, 0.60f), new Vector2(0.42f, 0.68f), new Vector2(0.50f, 0.71f), new Vector2(0.58f, 0.68f),
                new Vector2(0.62f, 0.60f), new Vector2(0.58f, 0.53f), new Vector2(0.50f, 0.48f), new Vector2(0.50f, 0.40f) },
        new[] { new Vector2(0.50f, 0.31f), new Vector2(0.50f, 0.30f) },
    };

    public static readonly Vector2[][] CubeIcon =
    {
        new[] { new Vector2(0.50f, 0.92f), new Vector2(0.86f, 0.71f), new Vector2(0.86f, 0.29f), new Vector2(0.50f, 0.08f),
                new Vector2(0.14f, 0.29f), new Vector2(0.14f, 0.71f), new Vector2(0.50f, 0.92f) },
        new[] { new Vector2(0.14f, 0.71f), new Vector2(0.50f, 0.50f), new Vector2(0.86f, 0.71f) },
        new[] { new Vector2(0.50f, 0.50f), new Vector2(0.50f, 0.08f) },
    };

    private static Vector2[] Circle(Vector2 center, float radius, int segments)
    {
        var pts = new Vector2[segments + 1];
        for (int i = 0; i <= segments; i++)
        {
            float t = i * Mathf.PI * 2f / segments;
            pts[i] = center + new Vector2(Mathf.Cos(t), Mathf.Sin(t)) * radius;
        }
        return pts;
    }
}
