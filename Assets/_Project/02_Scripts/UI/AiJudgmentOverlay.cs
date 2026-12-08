using System.Collections.Generic;
using TMPro;
using UnityEngine;

// Draws the server's rules on the table while 'AI 판단 보기' is on (StageUIManager.ToggleAiJudgments):
//   - red circle (filled lightly): policy objects (liquid exposure) and the policy distance D; no cup inside it
//   - orange ring: other objects with a required distance
//   - blue rectangle: work area in front of an object (object's own -Z, depth from the AI judgment, width + sides)
//   - dots: candidate Regions at their Representative Points. Green to yellow = total score of allowed candidates
//     (number = score), gray = excluded by the policy filter, white ring = the selected spot.
// Everything comes from the server response (PlacementWebSocketClient.LastOverlay); nothing here changes the game.
// Hidden again when the result popup closes or the toggle is turned off.
public class AiJudgmentOverlay : MonoBehaviour
{
    private static AiJudgmentOverlay _instance;

    private const float Lift = 0.004f;          // above the table top
    private const float LineWidth = 0.012f;
    private static readonly Color PolicyColor = new Color(0.92f, 0.22f, 0.2f, 1f);
    private static readonly Color ClearanceColor = new Color(1f, 0.6f, 0.15f, 1f);
    private static readonly Color WorkColor = new Color(0.25f, 0.55f, 1f, 1f);
    private static readonly Color ExcludedColor = new Color(0.45f, 0.45f, 0.48f, 0.9f);
    private static readonly Color LowColor = new Color(1f, 0.85f, 0.2f, 1f);
    private static readonly Color HighColor = new Color(0.25f, 0.85f, 0.35f, 1f);

    private GameObject _popupRoot;
    private Material _material;
    private readonly Dictionary<Color, Material> _fills = new Dictionary<Color, Material>();
    private Mesh _disc;

    public static void SetVisible(bool visible, PlacementWebSocketClient.Overlay data, GameObject popupRoot)
    {
        if (!visible || data == null)
        {
            Hide();
            return;
        }
        if (_instance == null)
            _instance = new GameObject("AiJudgmentOverlay").AddComponent<AiJudgmentOverlay>();
        _instance._popupRoot = popupRoot;
        _instance.Draw(data);
    }

    public static void Hide()
    {
        if (_instance != null)
            _instance.Clear();
    }

    private void Update()
    {
        if (_popupRoot != null && !_popupRoot.activeInHierarchy && transform.childCount > 0)
            Clear();
    }

    private void OnDestroy()
    {
        if (_instance == this)
            _instance = null;
    }

    private void Clear()
    {
        for (int i = transform.childCount - 1; i >= 0; i--)
            Destroy(transform.GetChild(i).gameObject);
    }

    private void Draw(PlacementWebSocketClient.Overlay data)
    {
        Clear();
        if (!EnsureMaterial())
            return;

        float y = TableTopY(data);
        if (data.objects != null)
        {
            foreach (PlacementWebSocketClient.OverlayObject o in data.objects)
            {
                GameObject go = GameObject.Find(o.objectName);
                if (go == null)
                    continue;
                Collider col = go.GetComponent<Collider>();
                Vector3 c = col != null ? col.bounds.center : go.transform.position;
                c.y = y;
                if (o.policy && data.policyDistance > 0f)
                {
                    Disc(c, data.policyDistance, WithAlpha(PolicyColor, 0.13f));
                    Circle(c, data.policyDistance, PolicyColor);
                }
                else if (o.clearance > 0f)
                {
                    Circle(c, o.clearance, ClearanceColor);
                }
                if (o.workDepth > 0f)
                    WorkArea(go, col, y, o.workDepth, o.workSide);
            }
        }

        if (data.candidates != null)
        {
            foreach (PlacementWebSocketClient.OverlayCandidate k in data.candidates)
            {
                Vector3 p = new Vector3(k.x, y, k.z);
                bool excluded = k.tier == "RISKY" || k.tier == "FORBIDDEN";
                Color color = excluded ? ExcludedColor : Color.Lerp(LowColor, HighColor, Mathf.InverseLerp(50f, 100f, k.total));
                Disc(p, excluded ? 0.018f : 0.026f, color);
                if (k.selected)
                    Circle(p, 0.045f, Color.white);
                if (!excluded)
                    Label(p + new Vector3(0f, 0f, 0.045f), k.total.ToString("0"));
            }
        }
    }

    private static float TableTopY(PlacementWebSocketClient.Overlay data)
    {
        if (data.candidates != null && data.candidates.Length > 0)
            return data.candidates[0].y + Lift;
        return Lift;
    }

    private void WorkArea(GameObject go, Collider col, float y, float depth, float side)
    {
        // Same rectangle as the server rule: in front of the object (its own -Z), object width + side on each side.
        Transform t = go.transform;
        Vector3 size = Vector3.one * 0.1f;
        Vector3 center = t.position;
        if (col is BoxCollider box)
        {
            size = Vector3.Scale(box.size, t.lossyScale);
            center = t.TransformPoint(box.center);
        }
        Vector3 fwd = -t.forward;
        fwd.y = 0f;
        fwd.Normalize();
        Vector3 right = Vector3.Cross(Vector3.up, fwd).normalized;
        Vector3 front = center + fwd * (size.z * 0.5f);
        float half = size.x * 0.5f + side;
        Vector3[] corners =
        {
            front - right * half, front + right * half,
            front + right * half + fwd * depth, front - right * half + fwd * depth,
        };
        for (int i = 0; i < 4; i++)
            corners[i].y = y;
        Polyline(corners, true, WorkColor);
        Quad(corners, WithAlpha(WorkColor, 0.15f));
    }

    // ---------------- primitives ----------------
    private bool EnsureMaterial()
    {
        if (_material != null)
            return true;
        Shader shader = Shader.Find("GraduateGame/OverlayUnlit");
        if (shader == null)
        {
            Debug.LogWarning("[AiJudgmentOverlay] Shader 'GraduateGame/OverlayUnlit' not found; nothing drawn.");
            return false;
        }
        _material = new Material(shader) { name = "AiOverlay (runtime)" };
        return true;
    }

    private Material Fill(Color c)
    {
        if (!_fills.TryGetValue(c, out Material m))
        {
            m = new Material(_material) { name = "AiOverlayFill (runtime)" };
            m.SetColor("_Color", c);
            _fills[c] = m;
        }
        return m;
    }

    private void Circle(Vector3 center, float radius, Color color)
    {
        const int n = 72;
        var pts = new Vector3[n];
        for (int i = 0; i < n; i++)
        {
            float a = 2f * Mathf.PI * i / n;
            pts[i] = center + new Vector3(Mathf.Cos(a) * radius, 0f, Mathf.Sin(a) * radius);
        }
        Polyline(pts, true, color);
    }

    private void Polyline(Vector3[] pts, bool loop, Color color)
    {
        var go = new GameObject("Line");
        go.transform.SetParent(transform, false);
        LineRenderer lr = go.AddComponent<LineRenderer>();
        lr.sharedMaterial = _material;
        lr.useWorldSpace = true;
        lr.loop = loop;
        lr.positionCount = pts.Length;
        lr.SetPositions(pts);
        lr.widthMultiplier = LineWidth;
        lr.startColor = lr.endColor = color;
        lr.alignment = LineAlignment.TransformZ;
        go.transform.rotation = Quaternion.Euler(90f, 0f, 0f);   // lie flat on the table
        lr.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
        lr.receiveShadows = false;
    }

    private void Disc(Vector3 center, float radius, Color color)
    {
        if (_disc == null)
            _disc = BuildDisc(40);
        var go = new GameObject("Disc");
        go.transform.SetParent(transform, false);
        go.transform.position = center;
        go.transform.localScale = new Vector3(radius, 1f, radius);
        go.AddComponent<MeshFilter>().sharedMesh = _disc;
        MeshRenderer mr = go.AddComponent<MeshRenderer>();
        mr.sharedMaterial = Fill(color);
        mr.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
        mr.receiveShadows = false;
    }

    private void Quad(Vector3[] corners, Color color)
    {
        var mesh = new Mesh { name = "AiOverlayQuad" };
        mesh.vertices = corners;
        mesh.triangles = new[] { 0, 2, 1, 0, 3, 2 };
        mesh.colors = new[] { Color.white, Color.white, Color.white, Color.white };
        mesh.RecalculateBounds();
        var go = new GameObject("Area");
        go.transform.SetParent(transform, false);
        go.AddComponent<MeshFilter>().sharedMesh = mesh;
        MeshRenderer mr = go.AddComponent<MeshRenderer>();
        mr.sharedMaterial = Fill(color);
        mr.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
    }

    private static Mesh BuildDisc(int segments)
    {
        var v = new Vector3[segments + 1];
        var c = new Color[segments + 1];
        var tri = new int[segments * 3];
        v[0] = Vector3.zero;
        c[0] = Color.white;
        for (int i = 0; i < segments; i++)
        {
            float a = 2f * Mathf.PI * i / segments;
            v[i + 1] = new Vector3(Mathf.Cos(a), 0f, Mathf.Sin(a));
            c[i + 1] = Color.white;
            tri[i * 3] = 0;
            tri[i * 3 + 1] = 1 + (i + 1) % segments;
            tri[i * 3 + 2] = 1 + i;
        }
        var mesh = new Mesh { name = "AiOverlayDisc", vertices = v, colors = c, triangles = tri };
        mesh.RecalculateBounds();
        return mesh;
    }

    private void Label(Vector3 position, string text)
    {
        var go = new GameObject("Score");
        go.transform.SetParent(transform, false);
        go.transform.position = position + Vector3.up * 0.002f;
        Camera cam = Camera.main;
        go.transform.rotation = cam != null ? Quaternion.LookRotation(cam.transform.forward, cam.transform.up) : Quaternion.Euler(90f, 0f, 0f);
        TextMeshPro tmp = go.AddComponent<TextMeshPro>();
        tmp.text = text;
        tmp.fontSize = 0.45f;
        tmp.fontStyle = FontStyles.Bold;
        tmp.alignment = TextAlignmentOptions.Center;
        tmp.color = Color.white;
        tmp.outlineWidth = 0.25f;
        tmp.outlineColor = new Color32(20, 20, 20, 255);
        tmp.rectTransform.sizeDelta = new Vector2(0.2f, 0.08f);
    }

    private static Color WithAlpha(Color c, float a)
    {
        c.a = a;
        return c;
    }
}
