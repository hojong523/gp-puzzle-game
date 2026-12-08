using System.Collections.Generic;
using UnityEngine;

[System.Serializable]
public struct StageItemData
{
    [Tooltip("배치할 장애물 3D 프리팹")]
    public GameObject obstaclePrefab;

    [Tooltip("슬롯에 표시할 아이콘 이미지 (선택 사항)")]
    public Sprite itemIcon;

    [Tooltip("지급할 초기 수량")]
    public int count;
}

// Object already on the table when the stage starts (fits the stage's context). Not in the inventory;
// the player cannot move or remove it, but it counts as an obstacle for distances, overlap checks and the AI judgment.
[System.Serializable]
public struct StageFixedObjectData
{
    [Tooltip("Obstacle prefab placed on the table when the stage starts.")]
    public GameObject prefab;

    [Tooltip("Center position (world X, Z in meters). The table spans X -1..1, Z -0.6..0.6.")]
    public Vector2 positionXZ;

    [Tooltip("Rotation around the vertical axis (degrees).")]
    public float rotationY;
}

[CreateAssetMenu(fileName = "StageData_01", menuName = "Puzzle/Stage Data")]
public class StageData : ScriptableObject
{
    public string stageName = "Stage 1";

    [Header("Stage Select (optional)")]
    [Tooltip("Card title on the stage select screen. Empty: stageName.")]
    public string displayTitle = "";
    [TextArea(2, 4)]
    [Tooltip("Short description on the stage select card.")]
    public string description = "";
    [Tooltip("Card picture. Empty: a top-down map of the table and this stage's Target Zone is drawn.")]
    public Sprite previewImage;
    public int maxObstacleCount = 3;

    [Tooltip("Obstacles that must be placed before Submit. 0 or less = every supplied item (capped by maxObstacleCount).")]
    public int requiredObstacleCount = 0;
    public List<StageItemData> items = new List<StageItemData>();

    [Header("Target Zone (optional)")]
    [Tooltip("Move the cup's Target Zone for this stage. Off: the zone stays where it is placed in the scene.")]
    public bool overrideTargetZone = false;
    [Tooltip("Target Zone center (world X, Z in meters). The table spans X -1..1, Z -0.6..0.6; keep the zone (0.4 m) inside it.")]
    public Vector2 targetZoneCenterXZ = new Vector2(0.62f, 0.03f);

    [Header("Context (optional)")]
    [Tooltip("SpatialContext.spatialContext sent to the server for this stage (Dining, Office, Study). Empty: the scene value.")]
    public string spatialContext = "";
    [Tooltip("SpatialContext.activityContext for this stage (Eating Meal, Working, Studying). Empty: the scene value.")]
    public string activityContext = "";

    [Header("Fixed Objects (optional)")]
    [Tooltip("Objects already on the table in this stage. The player cannot move or remove them.")]
    public List<StageFixedObjectData> fixedObjects = new List<StageFixedObjectData>();

    // Number of obstacles the player must place before Submit is allowed.
    // Never more than the supplied items or the placement limit, so a stage can always be submitted.
    public int GetRequiredObstacleCount()
    {
        int supplied = 0;
        foreach (var item in items)
        {
            if (item.count > 0 && item.obstaclePrefab != null)
                supplied += item.count;
        }

        int limit = Mathf.Min(supplied, Mathf.Max(1, maxObstacleCount));
        return requiredObstacleCount <= 0 ? limit : Mathf.Min(requiredObstacleCount, limit);
    }
}

