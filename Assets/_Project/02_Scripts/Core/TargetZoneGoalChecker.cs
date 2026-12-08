using UnityEngine;

public class TargetZoneGoalChecker : MonoBehaviour
{
    [SerializeField] private Collider zoneCollider;
    [SerializeField] private GameObject cupObject;

    private void Awake()
    {
        if (zoneCollider == null)
            zoneCollider = GetComponent<Collider>();
    }

    public bool CheckCupInside()
    {
        if (zoneCollider == null || cupObject == null)
        {
            Debug.LogWarning("[TargetZoneGoalChecker] zoneCollider 또는 cupObject가 할당되지 않았습니다.");
            return false;
        }

        Vector3 cupPos = cupObject.transform.position;
        Vector3 closest = zoneCollider.ClosestPoint(cupPos);

        // Y축 높이 차이를 무시하고, XZ 수평 평면상에서 구역 내부에 위치하는지 검사
        Vector2 horizontalDiff = new Vector2(closest.x - cupPos.x, closest.z - cupPos.z);
        bool isInside = horizontalDiff.sqrMagnitude < 0.001f;

        Debug.Log($"[TargetZoneGoalChecker] 수평 오차 거리: {horizontalDiff.sqrMagnitude:F5} | 내부 진입: {isInside}");

        return isInside;
    }
}