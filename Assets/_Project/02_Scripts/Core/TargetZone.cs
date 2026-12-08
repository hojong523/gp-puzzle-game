using UnityEngine;

[ExecuteAlways]
public class TargetZone : MonoBehaviour
{
    [Header("Target Zone Bounds (XZ Plane)")]
    public Vector3 zoneSize = new Vector3(0.4f, 0.05f, 0.4f);

    [Header("In-Game Visual Style")]
    public Color fillColor = new Color(0.2f, 0.9f, 0.3f, 0.25f);
    public float surfaceYOffset = 0.002f; // 테이블 상판 겹침(Z-fighting) 방지

    private GameObject _visualQuad;
    private MeshRenderer _visualRenderer;
    private Material _visualMaterial;

    public Bounds WorldBounds => new Bounds(transform.position, zoneSize);

    public bool ContainsPoint(Vector3 worldPoint)
    {
        Bounds b = WorldBounds;
        return (worldPoint.x >= b.min.x && worldPoint.x <= b.max.x) &&
               (worldPoint.z >= b.min.z && worldPoint.z <= b.max.z);
    }

    public float GetDistanceFromCenter(Vector3 worldPoint)
    {
        Vector2 center2D = new Vector2(transform.position.x, transform.position.z);
        Vector2 point2D = new Vector2(worldPoint.x, worldPoint.z);
        return Vector2.Distance(center2D, point2D);
    }

    private void Update()
    {
        EnsureInGameVisual();
        UpdateVisualTransform();
    }

    private void EnsureInGameVisual()
    {
        if (_visualQuad == null)
        {
            Transform existing = transform.Find("TargetZone_InGameVisual");
            if (existing != null)
            {
                _visualQuad = existing.gameObject;
            }
            else
            {
                _visualQuad = GameObject.CreatePrimitive(PrimitiveType.Quad);
                _visualQuad.name = "TargetZone_InGameVisual";
                _visualQuad.transform.SetParent(transform, false);

                // 물리/레이캐스트 충돌 방지
                Collider col = _visualQuad.GetComponent<Collider>();
                if (col != null) DestroyImmediate(col);
            }
        }

        if (_visualRenderer == null && _visualQuad != null)
        {
            _visualRenderer = _visualQuad.GetComponent<MeshRenderer>();
            _visualRenderer.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
            _visualRenderer.receiveShadows = false;

            // 투명 셰이더 머티리얼 동적 생성
            Shader transparentShader = Shader.Find("Universal Render Pipeline/Lit");
            if (transparentShader == null) transparentShader = Shader.Find("Standard");

            _visualMaterial = new Material(transparentShader);
            _visualMaterial.SetFloat("_Surface", 1); // Transparent
            _visualMaterial.SetInt("_SrcBlend", (int)UnityEngine.Rendering.BlendMode.SrcAlpha);
            _visualMaterial.SetInt("_DstBlend", (int)UnityEngine.Rendering.BlendMode.OneMinusSrcAlpha);
            _visualMaterial.SetInt("_ZWrite", 0);
            _visualMaterial.renderQueue = (int)UnityEngine.Rendering.RenderQueue.Transparent;
            _visualMaterial.color = fillColor;

            _visualRenderer.material = _visualMaterial;
        }
    }

    private void UpdateVisualTransform()
    {
        if (_visualQuad == null) return;

        // 테이블 표면과 수평이 되도록 X축 90도 회전
        _visualQuad.transform.localRotation = Quaternion.Euler(90f, 0f, 0f);
        _visualQuad.transform.localPosition = new Vector3(0f, surfaceYOffset, 0f);
        _visualQuad.transform.localScale = new Vector3(zoneSize.x, zoneSize.z, 1f);

        if (_visualMaterial != null && _visualMaterial.color != fillColor)
        {
            _visualMaterial.color = fillColor;
        }
    }

    private void OnDrawGizmos()
    {
        // Scene 뷰 작업 시 외곽선 확인용 보조 기즈모
        Gizmos.color = Color.green;
        Gizmos.DrawWireCube(transform.position, zoneSize);
    }
}