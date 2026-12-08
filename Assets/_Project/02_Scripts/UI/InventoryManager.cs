using System.Collections.Generic;
using UnityEngine;

public class InventoryManager : MonoBehaviour
{
    [Header("References")]
    [SerializeField] private ObstaclePlacementController placementController;
    [SerializeField] private Transform slotContainer; // Horizontal Layout Group이 붙은 부모 UI
    [SerializeField] private GameObject slotPrefab;   // InventorySlotUI 컴포넌트가 붙은 프리팹

    [Header("Current Stage Test")]
    [SerializeField] private StageData currentStageData;

    private readonly List<GameObject> _spawnedSlots = new List<GameObject>();

    [Header("Stage Flow")]
    [SerializeField] private List<StageData> stageList = new List<StageData>();
    private int _currentStageIndex = 0;

    public bool HasNextStage => (_currentStageIndex + 1) < stageList.Count;

    // Stage whose inventory is currently loaded (used for the required-placement rule).
    private StageData _loadedStageData;

    [Tooltip("Target Zone moved per stage (StageData.overrideTargetZone). If empty, the TargetZone in the scene is used.")]
    [SerializeField] private TargetZone targetZone;
    private Vector3 _defaultZonePosition;
    private bool _defaultZoneCaptured;

    // Objects already on the table in the loaded stage (StageData.fixedObjects). Kept on Reset, replaced on a stage change.
    private readonly List<GameObject> _fixedObjects = new List<GameObject>();
    private StageData _fixedObjectsStage;

    // Obstacles that must be placed before Submit (0 = no requirement, e.g. no stage loaded).
    public int RequiredObstacleCount => _loadedStageData != null ? _loadedStageData.GetRequiredObstacleCount() : 0;

    // Obstacles currently placed on the table from the inventory.
    public int PlacedObstacleCount => placementController != null ? placementController.CurrentObstacleCount : 0;

    public bool IsPlacementRequirementMet => PlacedObstacleCount >= RequiredObstacleCount;

    // 1-based number of the stage currently loaded from stageList (0 = none, e.g. all stages cleared).
    // Sent to the server as ScenePayload.stageId so logs and hints can tell stages apart.
    public int CurrentStageNumber => (stageList != null && _currentStageIndex < stageList.Count) ? _currentStageIndex + 1 : 0;

    // Number of stages in stageList (for the "STAGE n / N" label).
    public int StageCount => stageList != null ? stageList.Count : 0;

    // Stage currently loaded (for saving the best stars).
    public StageData CurrentStageData => _loadedStageData;

    private void Start()
    {
        // The shared stage list (Resources/StageCatalog) replaces the scene list when it has stages.
        StageCatalog catalog = StageCatalog.Load();
        if (catalog != null && catalog.stages != null && catalog.stages.Exists(s => s != null))
            stageList = catalog.stages.FindAll(s => s != null);

        if (stageList != null && stageList.Count > 0)
        {
            // Stage chosen on the stage select screen (TitleScene), else the first stage.
            int requested = StageSelection.RequestedStage != null ? stageList.IndexOf(StageSelection.RequestedStage) : -1;
            StageSelection.RequestedStage = null;

            _currentStageIndex = requested >= 0 ? requested : 0;
            LoadStageInventory(stageList[_currentStageIndex]);
        }
    }

    public void LoadNextStage()
    {
        // 1. 장애물 컨트롤러를 통해 이전 스테이지의 장애물 파괴 및 데이터 초기화
        if (placementController != null)
        {
            placementController.ClearAllObstacles();
        }
        else
        {
            ClearPlacedObstacles();
        }

        // 2. 인덱스 증가 및 다음 스테이지 로드
        _currentStageIndex++;

        if (_currentStageIndex < stageList.Count)
        {
            LoadStageInventory(stageList[_currentStageIndex]);
        }
        else
        {
            Debug.Log("모든 스테이지를 클리어했습니다.");
        }
    }

    public void LoadStageInventory(StageData stageData)
    {
        _loadedStageData = stageData;
        ApplyTargetZone(stageData);
        SpawnFixedObjects(stageData);
        ClearSlots();

        if (stageData == null || slotPrefab == null || slotContainer == null)
            return;

        // 스테이지별 최대 배치 한도 주입
        if (placementController != null)
        {
            placementController.SetMaxObstacleCount(stageData.maxObstacleCount);
        }

        foreach (var itemData in stageData.items)
        {
            if (itemData.count <= 0 || itemData.obstaclePrefab == null)
                continue;

            GameObject slotObj = Instantiate(slotPrefab, slotContainer);
            InventorySlotUI slotUI = slotObj.GetComponent<InventorySlotUI>();

            if (slotUI != null)
            {
                slotUI.Initialize(itemData, placementController);
                _spawnedSlots.Add(slotObj);
            }
        }
        FitSlotContainer();
    }

    [Tooltip("Inventory panel width is fitted to the stage's slots, between these limits (wider stages shrink the slots).")]
    [SerializeField] private float minPanelWidth = 220f;
    [SerializeField] private float maxPanelWidth = 560f;
    [SerializeField] private float panelSideMargin = 16f;

    // Panel as wide as the slots it holds (plus a margin), so two or three items do not sit in a wide empty bar.
    private void FitSlotContainer()
    {
        RectTransform panel = slotContainer as RectTransform;
        if (panel == null)
            return;
        float slotWidth = 0f, spacing = 0f, padding = 0f;
        var layout = slotContainer.GetComponent<UnityEngine.UI.HorizontalLayoutGroup>();
        if (layout != null)
        {
            spacing = layout.spacing;
            padding = layout.padding.left + layout.padding.right;
        }
        int count = 0;
        foreach (GameObject slot in _spawnedSlots)
        {
            if (slot == null)
                continue;
            count++;
            var element = slot.GetComponent<UnityEngine.UI.LayoutElement>();
            float w = element != null && element.preferredWidth > 0f ? element.preferredWidth : ((RectTransform)slot.transform).rect.width;
            slotWidth = Mathf.Max(slotWidth, w);
        }
        float width = count > 0 ? count * slotWidth + (count - 1) * spacing + padding + panelSideMargin * 2f : minPanelWidth;
        panel.sizeDelta = new Vector2(Mathf.Clamp(width, minPanelWidth, maxPanelWidth), panel.sizeDelta.y);
    }

    // 배치 초기화
    public void ResetCurrentStagePlacements()
    {
        if (placementController != null)
        {
            placementController.ClearAllObstacles();
        }

        if (stageList != null && _currentStageIndex < stageList.Count)
        {
            LoadStageInventory(stageList[_currentStageIndex]);
        }
    }

    // Moves the Target Zone to the stage's position (or back to its scene position when the stage does not override it).
    // The zone's trigger collider and in-game visual are on the same object, so moving the transform moves all of them;
    // the zone sent to the server is read from this transform at Submit.
    private void ApplyTargetZone(StageData stageData)
    {
        if (targetZone == null)
            targetZone = FindFirstObjectByType<TargetZone>();
        if (targetZone == null)
            return;

        if (!_defaultZoneCaptured)
        {
            _defaultZonePosition = targetZone.transform.position;
            _defaultZoneCaptured = true;
        }

        Vector3 position = _defaultZonePosition;
        if (stageData != null && stageData.overrideTargetZone)
            position = new Vector3(stageData.targetZoneCenterXZ.x, _defaultZonePosition.y, stageData.targetZoneCenterXZ.y);

        targetZone.transform.position = position;
        Physics.SyncTransforms();
    }

    // Places the stage's fixed objects on the table top (the same stage keeps the ones already placed).
    // They are named "<Type>_02", "<Type>_03", ... so they never share a name with an inventory item ("<Type>_01(Clone)"),
    // because the server matches objects and distances by name.
    private void SpawnFixedObjects(StageData stageData)
    {
        if (stageData == _fixedObjectsStage && !_fixedObjects.Exists(o => o == null))
            return;

        ClearFixedObjects();
        _fixedObjectsStage = stageData;
        if (stageData == null || stageData.fixedObjects == null || stageData.fixedObjects.Count == 0)
        {
            RefreshRegions();
            return;
        }

        StablePlacementFinder finder = FindFirstObjectByType<StablePlacementFinder>();
        int supportMask = LayerMask.GetMask(finder != null ? finder.supportLayerName : "SupportSurface");

        for (int i = 0; i < stageData.fixedObjects.Count; i++)
        {
            StageFixedObjectData data = stageData.fixedObjects[i];
            if (data.prefab == null)
                continue;

            Vector3 position = new Vector3(data.positionXZ.x, 0f, data.positionXZ.y);
            GameObject go = Instantiate(data.prefab, position, Quaternion.Euler(0f, data.rotationY, 0f));
            go.name = FixedObjectName(data.prefab.name, i);
            go.AddComponent<FixedStageObject>();

            // Rest the object on the support surface below its XZ position.
            Physics.SyncTransforms();
            Collider col = go.GetComponent<Collider>();
            float halfHeight = col != null ? col.bounds.extents.y : 0.05f;
            if (supportMask != 0 && Physics.Raycast(position + Vector3.up * 5f, Vector3.down, out RaycastHit hit, 10f, supportMask, QueryTriggerInteraction.Ignore))
                go.transform.position = hit.point + Vector3.up * halfHeight;
            else
                Debug.LogWarning($"[InventoryManager] No support surface under fixed object {go.name} at ({position.x:F2}, {position.z:F2}).");

            _fixedObjects.Add(go);
        }

        RefreshRegions();
    }

    private static string FixedObjectName(string prefabName, int index)
    {
        string baseName = prefabName.EndsWith("_01") ? prefabName.Substring(0, prefabName.Length - 3) : prefabName;
        return $"{baseName}_{index + 2:00}";
    }

    private void ClearFixedObjects()
    {
        foreach (GameObject go in _fixedObjects)
        {
            if (go == null)
                continue;
            go.SetActive(false);     // Destroy happens at the end of the frame; inactive objects are already ignored by regions
            Destroy(go);
        }
        _fixedObjects.Clear();
        _fixedObjectsStage = null;
    }

    // Recomputes the candidate regions and distances after the fixed objects changed.
    private void RefreshRegions()
    {
        Physics.SyncTransforms();
        StablePlacementFinder finder = FindFirstObjectByType<StablePlacementFinder>();
        if (finder != null)
            finder.RunStep2();
    }

    private void ClearSlots()
    {
        foreach (var slot in _spawnedSlots)
        {
            if (slot != null)
                Destroy(slot);
        }
        _spawnedSlots.Clear();
    }

    private void ClearPlacedObstacles()
    {
        GameObject[] placedObjects = GameObject.FindGameObjectsWithTag("Obstacle");
        foreach (var obj in placedObjects)
        {
            Destroy(obj);
        }
    }

    public void RestartFromBeginning()
    {
        if (placementController != null)
        {
            placementController.ClearAllObstacles();
        }
        else
        {
            ClearPlacedObstacles();
        }

        _currentStageIndex = 0;

        if (stageList != null && stageList.Count > 0)
        {
            LoadStageInventory(stageList[0]);
        }

        Debug.Log("[InventoryManager] 1스테이지로 초기화되었습니다.");
    }
}