using System.Collections.Generic;
using UnityEngine;

// White outline around the obstacle the player is holding (dragging), so it is clear which object moves.
// For each mesh of the obstacle, a hidden child draws a slightly larger copy of the mesh with front faces culled
// (inverted hull). The copy is pushed outward along normals averaged over vertices at the same position, so the
// outline does not split at the hard edges of the low-poly models. Built once per obstacle, then shown or hidden.
// The meshes must be readable (model import setting Read/Write) for builds; otherwise the outline is skipped.
public class HeldOutline : MonoBehaviour
{
    public const float DefaultWidth = 0.006f;           // outline thickness in meters (world)
    private const string OutlineName = "__HeldOutline";

    private static Material _material;
    private static readonly Dictionary<(Mesh, Vector3), Mesh> MeshCache = new Dictionary<(Mesh, Vector3), Mesh>();

    private readonly List<GameObject> _outlines = new List<GameObject>();
    private bool _built;

    // Shows or hides the outline on an obstacle (adds the component on first use).
    public static void Set(GameObject obstacle, bool visible, Color color, float width = DefaultWidth)
    {
        if (obstacle == null)
            return;
        HeldOutline outline = obstacle.GetComponent<HeldOutline>();
        if (outline == null)
        {
            if (!visible)
                return;
            outline = obstacle.AddComponent<HeldOutline>();
        }
        outline.Show(visible, color, width);
    }

    // Renderers that belong to an outline (excluded from footprint and height measurements).
    public static bool IsOutlineRenderer(Renderer r)
    {
        return r != null && r.gameObject.name == OutlineName;
    }

    private void Show(bool visible, Color color, float width)
    {
        if (visible && !_built)
            Build(width);
        if (_material != null)
            _material.SetColor("_OutlineColor", color);
        foreach (GameObject go in _outlines)
            if (go != null)
                go.SetActive(visible);
    }

    private void Build(float width)
    {
        _built = true;
        if (_material == null)
        {
            Shader shader = Shader.Find("GraduateGame/HeldOutline");
            if (shader == null)
            {
                Debug.LogWarning("[HeldOutline] Shader 'GraduateGame/HeldOutline' not found; no outline.");
                return;
            }
            _material = new Material(shader) { name = "HeldOutline (runtime)" };
        }

        foreach (MeshFilter filter in GetComponentsInChildren<MeshFilter>(true))
        {
            if (filter.sharedMesh == null || filter.gameObject.name == OutlineName)
                continue;
            if (!filter.sharedMesh.isReadable)
            {
                Debug.LogWarning($"[HeldOutline] Mesh '{filter.sharedMesh.name}' is not readable (turn on Read/Write in its import settings); no outline for it.");
                continue;
            }
            Vector3 scale = filter.transform.lossyScale;
            Mesh hull = OutlineMesh(filter.sharedMesh, scale, width);

            var go = new GameObject(OutlineName);
            go.layer = filter.gameObject.layer;
            go.transform.SetParent(filter.transform, false);
            go.AddComponent<MeshFilter>().sharedMesh = hull;
            var outlineRenderer = go.AddComponent<MeshRenderer>();
            outlineRenderer.sharedMaterial = _material;
            outlineRenderer.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
            outlineRenderer.receiveShadows = false;
            go.SetActive(false);
            _outlines.Add(go);
        }
    }

    // Copy of the mesh pushed outward by `width` meters (in world units, so the local offset is divided by the scale).
    private static Mesh OutlineMesh(Mesh source, Vector3 lossyScale, float width)
    {
        Vector3 scale = new Vector3(Mathf.Abs(lossyScale.x), Mathf.Abs(lossyScale.y), Mathf.Abs(lossyScale.z));
        var key = (source, scale);
        if (MeshCache.TryGetValue(key, out Mesh cached) && cached != null)
            return cached;

        Vector3[] vertices = source.vertices;
        Vector3[] normals = source.normals;
        if (normals == null || normals.Length != vertices.Length)
        {
            source = Object.Instantiate(source);
            source.RecalculateNormals();
            normals = source.normals;
        }

        // Average normals of vertices at the same position (hard edges have one vertex per face).
        var smooth = new Dictionary<Vector3Int, Vector3>();
        Vector3Int Key(Vector3 v) => new Vector3Int(Mathf.RoundToInt(v.x * 10000f), Mathf.RoundToInt(v.y * 10000f), Mathf.RoundToInt(v.z * 10000f));
        for (int i = 0; i < vertices.Length; i++)
        {
            Vector3Int k = Key(vertices[i]);
            smooth[k] = (smooth.TryGetValue(k, out Vector3 n) ? n : Vector3.zero) + normals[i];
        }

        var pushed = new Vector3[vertices.Length];
        for (int i = 0; i < vertices.Length; i++)
        {
            Vector3 n = smooth[Key(vertices[i])];
            n = n.sqrMagnitude > 1e-8f ? n.normalized : normals[i];
            Vector3 offset = n * width;
            pushed[i] = vertices[i] + new Vector3(
                scale.x > 1e-6f ? offset.x / scale.x : 0f,
                scale.y > 1e-6f ? offset.y / scale.y : 0f,
                scale.z > 1e-6f ? offset.z / scale.z : 0f);
        }

        var triangles = new List<int>();
        for (int s = 0; s < source.subMeshCount; s++)
            triangles.AddRange(source.GetTriangles(s));

        var hull = new Mesh { name = source.name + " (outline)" };
        if (vertices.Length > 65535)
            hull.indexFormat = UnityEngine.Rendering.IndexFormat.UInt32;
        hull.vertices = pushed;
        hull.SetTriangles(triangles, 0);
        hull.RecalculateBounds();
        MeshCache[key] = hull;
        return hull;
    }
}
