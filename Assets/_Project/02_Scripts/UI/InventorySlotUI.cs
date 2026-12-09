using UnityEngine;
using UnityEngine.EventSystems;
using TMPro;

public class InventorySlotUI : MonoBehaviour, IBeginDragHandler, IDragHandler, IEndDragHandler
{
    [Header("Item Data")]
    public GameObject obstaclePrefab;
    public int currentCount = 3;

    [Header("UI Reference")]
    public TMP_Text countText;
    public UnityEngine.UI.Image iconImage;

    [Header("Controller Reference")]
    public ObstaclePlacementController placementController;

    private GameObject _spawnedObstacle;

    private void Start()
    {
        UpdateUI();
        if (placementController == null)
            placementController = FindObjectOfType<ObstaclePlacementController>();
    }

    public void UpdateUI()
    {
        if (countText != null)
            countText.text = $"x{currentCount}";

        // Used up: dim the slot so the items still to place stand out (it lights up again when one is returned).
        CanvasGroup group = GetComponent<CanvasGroup>();
        if (group == null)
            group = gameObject.AddComponent<CanvasGroup>();
        group.alpha = currentCount > 0 ? 1f : 0.35f;
    }

    public void OnBeginDrag(PointerEventData eventData)
    {
        Debug.Log($"[Drag Check] Count: {currentCount}, Prefab: {obstaclePrefab}, Controller: {placementController}");
        if (currentCount <= 0 || obstaclePrefab == null || placementController == null)
            return;

        // 3D 프리팹 생성 후 컨트롤러에 드래그 위임
        _spawnedObstacle = Instantiate(obstaclePrefab);
        // Two copies of the same item (e.g. two phones) must not share a name: the server and the AI judgment view
        // look objects up by name. The first copy keeps Unity's "(Clone)" name; later copies get "_2", "_3", ...
        _spawnedObstacle.name = UniqueObstacleName(obstaclePrefab.name);
        _spawnedObstacle.AddComponent<PlayerPlacedObject>();
        currentCount--;
        UpdateUI();

        placementController.StartDraggingSpawnedObstacle(_spawnedObstacle, this);
    }

    private static string UniqueObstacleName(string prefabName)
    {
        string name = prefabName + "(Clone)";
        for (int k = 2; GameObject.Find(name) != null; k++)
            name = $"{prefabName}_{k}(Clone)";
        return name;
    }

    public void OnDrag(PointerEventData eventData)
    {
        // 3D 드래그는 ObstaclePlacementController의 Update에서 실시간 마우스 좌표로 처리됨
    }

    public void OnEndDrag(PointerEventData eventData)
    {
        if (_spawnedObstacle != null && placementController != null)
        {
            placementController.FinishPlacementFromUI();
            _spawnedObstacle = null;
        }
    }

    public void ReturnItem()
    {
        currentCount++;
        UpdateUI();
    }

    public void Initialize(StageItemData data, ObstaclePlacementController controller)
    {
        obstaclePrefab = data.obstaclePrefab;
        currentCount = data.count;
        placementController = controller;

        if (iconImage != null && data.itemIcon != null)
        {
            iconImage.sprite = data.itemIcon;
            iconImage.gameObject.SetActive(true);
        }

        UpdateUI();
    }
}