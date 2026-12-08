using TMPro;
using UnityEngine;

// While an object is dragged, a flat blue arrow on the table shows which way its front faces (the object's own -Z).
// The server measures the work area in front of an object in that direction (AI 판단 보기: blue rectangle), so turning
// the object with Q/E or the wheel changes where that space falls. Display only; nothing here changes the game.
public class DragFrontArrow : MonoBehaviour
{
    private static readonly Color ArrowColor = new Color(0.35f, 0.62f, 1f, 0.9f);    // same blue as the work-area overlay
    private const float Lift = 0.004f, Gap = 0.025f;

    private ObstaclePlacementController _controller;
    private GameObject _arrow;
    private Transform _label;

    public static void Attach(ObstaclePlacementController controller)
    {
        if (controller == null || controller.GetComponent<DragFrontArrow>() != null)
            return;
        controller.gameObject.AddComponent<DragFrontArrow>()._controller = controller;
    }

    private void LateUpdate()
    {
        GameObject dragged = _controller != null ? _controller.DraggedObject : null;
        if (dragged == null)
        {
            if (_arrow != null && _arrow.activeSelf)
                _arrow.SetActive(false);
            return;
        }
        if (_arrow == null && !Build())
            return;

        Transform t = dragged.transform;
        Vector3 fwd = -t.forward;
        fwd.y = 0f;
        if (fwd.sqrMagnitude < 1e-6f)
            return;
        fwd.Normalize();

        // Front face: half the object's depth from its center (BoxCollider like the server rule, else renderer bounds).
        Vector3 center = t.position;
        float halfDepth = 0.05f, bottom = t.position.y;
        BoxCollider box = dragged.GetComponent<BoxCollider>();
        if (box != null)
        {
            center = t.TransformPoint(box.center);
            halfDepth = box.size.z * Mathf.Abs(t.lossyScale.z) * 0.5f;
            bottom = center.y - box.size.y * Mathf.Abs(t.lossyScale.y) * 0.5f;
        }
        else
        {
            Renderer[] renderers = dragged.GetComponentsInChildren<Renderer>();
            if (renderers.Length > 0)
            {
                Bounds b = renderers[0].bounds;
                foreach (Renderer r in renderers) b.Encapsulate(r.bounds);
                center = b.center;
                halfDepth = Mathf.Abs(Vector3.Dot(b.extents, new Vector3(Mathf.Abs(fwd.x), 0f, Mathf.Abs(fwd.z))));
                bottom = b.min.y;
            }
        }
        Vector3 start = center + fwd * (halfDepth + Gap);
        start.y = bottom + Lift;
        _arrow.transform.SetPositionAndRotation(start, Quaternion.LookRotation(fwd, Vector3.up));
        Camera cam = Camera.main;
        if (cam != null && _label != null)
            _label.rotation = Quaternion.LookRotation(cam.transform.forward, cam.transform.up);   // always readable
        if (!_arrow.activeSelf)
            _arrow.SetActive(true);
    }

    private bool Build()
    {
        Shader shader = Shader.Find("GraduateGame/OverlayUnlit");
        if (shader == null)
            return false;
        _arrow = new GameObject("DragFrontArrow");
        var mesh = new Mesh { name = "FrontArrow" };
        // Flat on the table, pointing along +Z: stem 0..0.07, head 0.07..0.13.
        mesh.vertices = new[]
        {
            new Vector3(-0.012f, 0f, 0f), new Vector3(0.012f, 0f, 0f), new Vector3(0.012f, 0f, 0.07f), new Vector3(-0.012f, 0f, 0.07f),
            new Vector3(-0.038f, 0f, 0.07f), new Vector3(0.038f, 0f, 0.07f), new Vector3(0f, 0f, 0.13f),
        };
        mesh.triangles = new[] { 0, 2, 1, 0, 3, 2, 4, 6, 5 };
        mesh.colors = new[] { Color.white, Color.white, Color.white, Color.white, Color.white, Color.white, Color.white };
        mesh.RecalculateBounds();
        _arrow.AddComponent<MeshFilter>().sharedMesh = mesh;
        MeshRenderer mr = _arrow.AddComponent<MeshRenderer>();
        var material = new Material(shader) { name = "DragFrontArrow (runtime)" };
        material.SetColor("_Color", ArrowColor);
        mr.sharedMaterial = material;
        mr.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
        mr.receiveShadows = false;

        // '앞' label just past the arrow head, lying on the table and reading from the camera side.
        var label = new GameObject("Label");
        label.transform.SetParent(_arrow.transform, false);
        label.transform.localPosition = new Vector3(0f, 0.002f, 0.17f);
        _label = label.transform;
        TextMeshPro text = label.AddComponent<TextMeshPro>();
        // The default TMP font has no Hangul: borrow the font of the scene's UI text (MALGUN SDF).
        TextMeshProUGUI uiText = FindFirstObjectByType<TextMeshProUGUI>();
        if (uiText != null && uiText.font != null)
            text.font = uiText.font;
        text.text = "앞";
        text.fontSize = 0.4f;
        text.fontStyle = FontStyles.Bold;
        text.alignment = TextAlignmentOptions.Center;
        text.color = Color.white;
        text.outlineWidth = 0.25f;
        text.outlineColor = new Color32(20, 30, 60, 255);
        text.rectTransform.sizeDelta = new Vector2(0.12f, 0.08f);
        _arrow.SetActive(false);
        return true;
    }

    private void OnDestroy()
    {
        if (_arrow != null)
            Destroy(_arrow);
    }
}
