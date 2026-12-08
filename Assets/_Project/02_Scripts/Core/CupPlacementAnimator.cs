using System;
using System.Collections;
using UnityEngine;

public class CupPlacementAnimator : MonoBehaviour
{
    [Header("Target Cup Reference")]
    [SerializeField] private GameObject cupObject;

    [Header("Descent Animation Settings")]
    [Tooltip("배치 시작 공중 높이 (단위: m)")]
    [SerializeField] private float hoverHeight = 0.25f;
    [Tooltip("하강 애니메이션 소요 시간 (초)")]
    [SerializeField] private float descendDuration = 0.7f;
    [Tooltip("마지막 물리 낙하 구간 높이 (단위: m)")]
    [SerializeField] private float dropOffset = 0.02f;

    [Header("Stability Verification")]
    [Tooltip("착지 후 물리 안정화 대기 시간")]
    [SerializeField] private float settleWaitTime = 1.0f;
    [Tooltip("컵이 쓰러졌다고 판정할 최대 기울기 각도")]
    [SerializeField] private float maxAllowableTiltAngle = 15.0f;

    [Header("Cup Collider")]
    [Tooltip("Replace a CapsuleCollider on the cup with a convex cylinder of the same size. A capsule has a rounded bottom and " +
             "falls over on any slope, so the tilt check would only ever pass on a perfectly flat surface (found by test R7).")]
    [SerializeField] private bool useFlatBottomCollider = true;

    private Rigidbody _cupRb;
    private Coroutine _placementRoutine;
    private float _bottomOffset;    // cup pivot height above its collider bottom (upright), so targets are surface points

    private void Awake()
    {
        if (cupObject != null)
        {
            if (useFlatBottomCollider)
                EnsureFlatBottomCollider();
            _bottomOffset = ComputeBottomOffset();

            _cupRb = cupObject.GetComponent<Rigidbody>();
            if (_cupRb == null)
                _cupRb = cupObject.AddComponent<Rigidbody>();

            // 1. 게임 시작 시 물리 연산 잠금 및 중력 차단
            _cupRb.isKinematic = true;
            _cupRb.useGravity = false;
            _cupRb.linearVelocity = Vector3.zero;
            _cupRb.angularVelocity = Vector3.zero;

            // 2. 배치 트리거 전까지 오브젝트 자체를 숨김 처리
            cupObject.SetActive(false);
        }
    }

    public void AnimatePlacement(Vector3 targetSurfacePos, Action<bool> onComplete = null)
    {
        if (cupObject == null)
        {
            Debug.LogError("[CupPlacement] Cup Object가 할당되지 않았습니다.");
            return;
        }

        if (_placementRoutine != null)
            StopCoroutine(_placementRoutine);

        _placementRoutine = StartCoroutine(PlacementRoutine(targetSurfacePos, onComplete));
    }

    // Capsule (rounded bottom) -> convex cylinder with the same size: Unity's capsule and cylinder primitives are both
    // 1 x 2 x 1 units, so the cup keeps its bounds (cup radius for Region extraction, placement height).
    private void EnsureFlatBottomCollider()
    {
        CapsuleCollider capsule = cupObject.GetComponent<CapsuleCollider>();
        if (capsule == null)
            return;

        GameObject temp = GameObject.CreatePrimitive(PrimitiveType.Cylinder);
        Mesh cylinder = temp.GetComponent<MeshFilter>().sharedMesh;     // built-in mesh asset, outlives the object
        DestroyImmediate(temp);         // gone before Start, so Region extraction never sees it

        MeshCollider mesh = cupObject.AddComponent<MeshCollider>();
        mesh.sharedMesh = cylinder;
        mesh.convex = true;
        mesh.sharedMaterial = capsule.sharedMaterial;

        DestroyImmediate(capsule);      // removed now, so components that read the cup collider in Start see the cylinder
        Debug.Log("[CupPlacement] Cup collider: capsule -> flat-bottom cylinder (convex mesh).");
    }

    // Distance from the cup's pivot down to the bottom of its collider when upright. The target position is a point on the
    // support surface (a Region's Representative Point), so the cup is lowered until its bottom (not its center) is just
    // above it. Without this the lower half of the cup started inside the surface and was pushed out by the physics engine.
    private float ComputeBottomOffset()
    {
        Collider col = cupObject.GetComponent<Collider>();
        if (col is MeshCollider meshCol && meshCol.sharedMesh != null)
            return Mathf.Max(0f, -meshCol.sharedMesh.bounds.min.y * cupObject.transform.lossyScale.y);
        if (col != null && col.enabled && cupObject.activeInHierarchy)
        {
            Physics.SyncTransforms();
            return Mathf.Max(0f, cupObject.transform.position.y - col.bounds.min.y);
        }
        return 0f;
    }

    // Normal of the support surface under a target point (Vector3.up when nothing suitable is found). Called while the cup
    // is inactive, so the ray cannot hit the cup itself.
    private static Vector3 SurfaceNormalAt(Vector3 point)
    {
        if (Physics.Raycast(point + Vector3.up * 0.3f, Vector3.down, out RaycastHit hit, 0.6f, Physics.DefaultRaycastLayers, QueryTriggerInteraction.Ignore)
            && Vector3.Angle(hit.normal, Vector3.up) < 60f)
            return hit.normal.normalized;
        return Vector3.up;
    }

    public void ResetCup()
    {
        if (_placementRoutine != null)
        {
            StopCoroutine(_placementRoutine);
            _placementRoutine = null;
        }

        if (_cupRb != null)
        {
            _cupRb.isKinematic = true;
            _cupRb.useGravity = false;
            _cupRb.linearVelocity = Vector3.zero;
            _cupRb.angularVelocity = Vector3.zero;
        }

        if (cupObject != null)
        {
            cupObject.SetActive(false);
        }
    }

    private IEnumerator PlacementRoutine(Vector3 targetPos, Action<bool> onComplete)
    {
        // 1. 물리 시뮬레이션 일시 정지 (키네마틱 모드 전환)
        _cupRb.isKinematic = true;
        _cupRb.useGravity = false;
        _cupRb.linearVelocity = Vector3.zero;
        _cupRb.angularVelocity = Vector3.zero;

        // 2. 시작 위치(상공) 및 목표 지점(표면 살짝 위) 설정
        // The cup is set down the way a person would: its base parallel to the surface under the target point (upright on a
        // flat table), lowered until it touches, then released at rest. Dropping an upright cup onto a slope lets the uphill
        // rim hit first and the impact tips it over far below its static tipping angle (test R7).
        Vector3 surfaceUp = SurfaceNormalAt(targetPos);
        Quaternion landRotation = Quaternion.FromToRotation(Vector3.up, surfaceUp);
        Vector3 preLandPos = targetPos + surfaceUp * (_bottomOffset + dropOffset);
        Vector3 startPos = preLandPos + Vector3.up * hoverHeight;

        cupObject.transform.position = startPos;
        cupObject.transform.rotation = landRotation; // 컵을 똑바로 세움
        cupObject.SetActive(true);

        // 3. 부드러운 감속 하강 (Ease-Out Interpolation)
        float elapsed = 0f;
        while (elapsed < descendDuration)
        {
            elapsed += Time.deltaTime;
            float t = Mathf.Clamp01(elapsed / descendDuration);
            // 서서히 멈추는 부드러운 커브 (SmoothStep)
            float smoothT = Mathf.SmoothStep(0f, 1f, t);

            cupObject.transform.position = Vector3.Lerp(startPos, preLandPos, smoothT);
            yield return null;
        }

        // Close the remaining gap (dropOffset) without a fall: sweep the cup down to the first contact.
        Physics.SyncTransforms();
        if (_cupRb.SweepTest(-surfaceUp, out RaycastHit contact, dropOffset + 0.05f, QueryTriggerInteraction.Ignore))
        {
            cupObject.transform.position += -surfaceUp * Mathf.Max(0f, contact.distance - 0.001f);
            Physics.SyncTransforms();
        }
        _cupRb.linearVelocity = Vector3.zero;
        _cupRb.angularVelocity = Vector3.zero;

        // 4. 표면 직전에서 물리 중력 활성화 (자연스러운 안착)
        _cupRb.isKinematic = false;
        _cupRb.useGravity = true;

        // 5. 컵이 표면에 완전히 닿고 안정화될 때까지 대기
        yield return new WaitForSeconds(settleWaitTime);

        // 6. 전도 여부 판정 (Y축 대비 기울어진 각도 검사)
        float tiltAngle = Vector3.Angle(cupObject.transform.up, Vector3.up);
        bool isStable = tiltAngle <= maxAllowableTiltAngle;

        Debug.Log($"[CupPlacement] 안착 완료 - 기울기: {tiltAngle:F1}° | 안정 판정: {isStable}");
        onComplete?.Invoke(isStable);

        _placementRoutine = null;
    }
}