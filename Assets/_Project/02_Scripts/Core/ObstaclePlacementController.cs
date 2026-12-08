using System.Collections.Generic;
using UnityEngine;
using UnityEngine.EventSystems;

public class ObstaclePlacementController : MonoBehaviour
{
    [Header("References")]
    [SerializeField] private Camera targetCamera;
    [SerializeField] private StablePlacementFinder placementFinder;

    [Header("Layers")]
    [SerializeField] private LayerMask supportLayerMask;
    [SerializeField] private LayerMask obstacleLayerMask;

    [Header("Placement Settings")]
    [SerializeField] private float yOffset = 0.02f;
    [SerializeField] private bool autoUpdateRegionsOnDrop = true;

    [Header("Placement Limit")]
    [Tooltip("테이블에 동시에 배치할 수 있는 최대 장애물 개수")]
    [SerializeField] private int maxObstacleCount = 3;

    [Header("Validation")]
    [Tooltip("장애물 배치가 허용되는 구역의 Trigger Collider")]
    [SerializeField] private Collider targetZoneCollider;

    [Header("Goal Restriction")]
    [Tooltip("컵이 안착해야 하는 목표 구역 콜라이더 (장애물 배치 금지)")]
    [SerializeField] private Collider goalZoneCollider;

    [Header("Overlap Restriction")]
    [Tooltip("Reject a drop that overlaps another obstacle (checked on the XZ footprint).")]
    [SerializeField] private bool preventObstacleOverlap = true;
    [Tooltip("Footprints may touch or overlap by up to this distance (m) without being rejected.")]
    [SerializeField] private float overlapTolerance = 0.01f;

    [Header("Rotation")]
    [Tooltip("Rotation step (degrees) around the vertical axis while dragging: Q / E or the mouse wheel.")]
    [SerializeField] private float rotationStep = 45f;

    [Header("Visual Feedback")]
    [Tooltip("드래그 중 배치 가능/불가 여부를 색상으로 표시")]
    [SerializeField] private bool useVisualFeedback = true;
    [SerializeField] private Color invalidColor = new Color(1f, 0.25f, 0.25f, 0.85f);
    [Tooltip("배치 가능 구역일 때 초록색 틴트 적용 여부 (false 시 원본 텍스처 유지)")]
    [SerializeField] private bool tintValidPlacement = false;
    [SerializeField] private Color validColor = new Color(0.35f, 1f, 0.35f, 0.85f);

    [Header("Held Outline")]
    [Tooltip("Draw an outline around the obstacle while it is held (dragged).")]
    [SerializeField] private bool showHeldOutline = true;
    [SerializeField] private Color heldOutlineColor = Color.white;
    [Tooltip("Outline thickness in meters.")]
    [SerializeField] private float heldOutlineWidth = HeldOutline.DefaultWidth;

    private MaterialPropertyBlock _propBlock;
    private static readonly int ColorProp = Shader.PropertyToID("_Color");
    private static readonly int BaseColorProp = Shader.PropertyToID("_BaseColor");

    private Vector3 _dragStartPosition;

    public int CurrentObstacleCount => _itemOriginMap.Count;
    public int MaxObstacleCount => maxObstacleCount;
    public bool CanPlaceMore => _itemOriginMap.Count < maxObstacleCount;

    private readonly Stack<GameObject> _placementHistory = new Stack<GameObject>();

    private GameObject _selectedObstacle;
    private bool _isDragging = false;
    private InventorySlotUI _currentSourceSlot;
    private readonly Dictionary<GameObject, InventorySlotUI> _itemOriginMap = new Dictionary<GameObject, InventorySlotUI>();

    private void Awake()
    {
        if (targetCamera == null)
            targetCamera = Camera.main;

        if (placementFinder == null)
            placementFinder = GetComponent<StablePlacementFinder>();

        _propBlock = new MaterialPropertyBlock();
    }

    private void Update()
    {
        if (StageUIManager.IsLocked)
            return;

        HandleMouseInput();
    }

    private void HandleMouseInput()
    {
        // Rotation works for every drag, also one started from an inventory slot (before the UI check below).
        if (_isDragging && _selectedObstacle != null)
            HandleRotationInput();

        // UI를 클릭하고 있을 때는 월드 조작 무시
        if (EventSystem.current != null && EventSystem.current.IsPointerOverGameObject())
            return;

        // 1. 좌클릭 다운: 씬에 놓인 장애물 직접 선택
        if (Input.GetMouseButtonDown(0))
        {
            TrySelectObstacle(Input.mousePosition);
        }

        // 2. 드래그 중: 테이블 표면을 따라 이동
        if (_isDragging && _selectedObstacle != null)
        {
            DragObstacleOnSurface(Input.mousePosition);
        }

        // 3. 좌클릭 업: 씬에서 직접 드래그하던 장애물 배치 확정
        if (Input.GetMouseButtonUp(0) && _isDragging)
        {
            FinishPlacement();
        }

        // 4. 우클릭 다운: 장애물 회수 (인벤토리 수량 복구 및 씬 파괴)
        if (Input.GetMouseButtonDown(1))
        {
            TryRemoveObstacle(Input.mousePosition);
        }
    }

    private void TrySelectObstacle(Vector3 mousePos)
    {
        Ray ray = targetCamera.ScreenPointToRay(mousePos);
        if (Physics.Raycast(ray, out RaycastHit hit, 100f, obstacleLayerMask))
        {
            if (IsFixedObject(hit.collider))
                return;

            _selectedObstacle = hit.collider.gameObject;
            _dragStartPosition = _selectedObstacle.transform.position;
            _isDragging = true;
            SetHeldOutline(_selectedObstacle, true);

            Collider col = _selectedObstacle.GetComponent<Collider>();
            if (col != null) col.enabled = false;
        }
    }

    // Q / E or the mouse wheel turn the dragged obstacle by rotationStep around the vertical axis.
    // Distances to the cup are measured from the obstacle's center, so turning changes the space it covers, not its score.
    private void HandleRotationInput()
    {
        int direction = 0;
        if (Input.GetKeyDown(KeyCode.Q)) direction -= 1;
        if (Input.GetKeyDown(KeyCode.E)) direction += 1;
        float wheel = Input.mouseScrollDelta.y;
        if (wheel > 0.01f) direction -= 1;
        else if (wheel < -0.01f) direction += 1;

        if (direction == 0)
            return;

        _selectedObstacle.transform.Rotate(0f, rotationStep * direction, 0f, Space.World);
        UpdateVisualFeedback();
    }

    private void DragObstacleOnSurface(Vector3 mousePos)
    {
        Ray ray = targetCamera.ScreenPointToRay(mousePos);
        if (Physics.Raycast(ray, out RaycastHit hit, 100f, supportLayerMask))
        {
            float bottomOffset = GetBottomOffset(_selectedObstacle);
            _selectedObstacle.transform.position = hit.point + Vector3.up * (bottomOffset + yOffset);
            ShowHiddenRenderers();      // first time on the table: show the object picked from the inventory
        }

        UpdateVisualFeedback();
    }

    private void FinishPlacement()
    {
        if (_selectedObstacle != null)
        {
            ResetVisualFeedback(_selectedObstacle);
            SetHeldOutline(_selectedObstacle, false);

            Collider col = _selectedObstacle.GetComponent<Collider>();
            if (col != null) col.enabled = true;

            bool isOutsideTable = !IsWithinTargetZone(_selectedObstacle);
            bool isOverlappingGoal = IsOverlappingGoalZone(_selectedObstacle, _selectedObstacle.transform.position);
            bool isOverlappingObstacle = IsOverlappingOtherObstacle(_selectedObstacle);

            if (isOutsideTable || isOverlappingGoal || isOverlappingObstacle)
            {
                string reason = isOutsideTable ? "테이블 영역 이탈" : "컵 목표 구역 침범";
                if (!isOutsideTable && !isOverlappingGoal)
                    reason = "overlapping another obstacle";
                Debug.LogWarning($"[Placement] 배치가 무효화됩니다. 사유: {reason}");
                StageUIManager.ShowPlacementRefused(isOutsideTable, isOverlappingGoal);

                if (_currentSourceSlot != null)
                {
                    _currentSourceSlot.ReturnItem();
                    Destroy(_selectedObstacle);
                }
                else
                {
                    _selectedObstacle.transform.position = _dragStartPosition;
                }
            }
            else
            {
                SettleOnSurface(_selectedObstacle);

                if (_currentSourceSlot != null)
                {
                    _itemOriginMap[_selectedObstacle] = _currentSourceSlot;
                    _placementHistory.Push(_selectedObstacle);
                }

                if (autoUpdateRegionsOnDrop && placementFinder != null)
                    placementFinder.RunStep2();
            }

            _isDragging = false;
            _selectedObstacle = null;
            _currentSourceSlot = null;
        }
    }

    private void TryRemoveObstacle(Vector3 mousePos)
    {
        Ray ray = targetCamera.ScreenPointToRay(mousePos);
        if (Physics.Raycast(ray, out RaycastHit hit, 100f, obstacleLayerMask))
        {
            if (IsFixedObject(hit.collider))
                return;

            GameObject target = hit.collider.gameObject;

            // 스폰 출처 UI 슬롯이 존재하면 수량 복구
            if (_itemOriginMap.TryGetValue(target, out var originSlot) && originSlot != null)
            {
                originSlot.ReturnItem();
                _itemOriginMap.Remove(target);
            }

            Destroy(target);

            // 오브젝트가 파괴된 후 다음 프레임에 지지면 영역 재계산
            if (autoUpdateRegionsOnDrop && placementFinder != null)
                Invoke(nameof(UpdateRegionsDelayed), 0.05f);
        }
    }

    public void StartDraggingSpawnedObstacle(GameObject spawnedObj, InventorySlotUI sourceSlot)
    {
        // 1. 잠금 상태이거나 최대 배치 한도를 초과한 경우 스폰 차단
        if (StageUIManager.IsLocked || _itemOriginMap.Count >= maxObstacleCount)
        {
            Debug.LogWarning($"[ObstaclePlacementController] 배치 불가: 잠금 상태({StageUIManager.IsLocked}) 또는 한도 초과({_itemOriginMap.Count}/{maxObstacleCount})");

            // 슬롯에서 이미 수량을 차감한 상태라면 원복
            if (sourceSlot != null)
                sourceSlot.ReturnItem();

            if (spawnedObj != null)
                Destroy(spawnedObj);

            return;
        }

        _selectedObstacle = spawnedObj;
        _currentSourceSlot = sourceSlot;
        _isDragging = true;
        SetHeldOutline(_selectedObstacle, true);

        Collider col = _selectedObstacle.GetComponent<Collider>();
        if (col != null) col.enabled = false;

        // A new object starts at its prefab position (e.g. under the table) and only follows the mouse once the
        // pointer leaves the inventory and hits the table. Keep it hidden until then so it never shows up elsewhere.
        HideUntilOnSurface(_selectedObstacle);
        DragObstacleOnSurface(Input.mousePosition);
    }

    private readonly System.Collections.Generic.List<Renderer> _hiddenRenderers = new System.Collections.Generic.List<Renderer>();

    // Object being dragged and already shown on the table (null otherwise); used by DragFrontArrow.
    public GameObject DraggedObject => _isDragging && _hiddenRenderers.Count == 0 ? _selectedObstacle : null;

    private void HideUntilOnSurface(GameObject obj)
    {
        ShowHiddenRenderers();
        foreach (Renderer r in obj.GetComponentsInChildren<Renderer>())
        {
            if (r.enabled)
            {
                r.enabled = false;
                _hiddenRenderers.Add(r);
            }
        }
    }

    private void ShowHiddenRenderers()
    {
        foreach (Renderer r in _hiddenRenderers)
            if (r != null) r.enabled = true;
        _hiddenRenderers.Clear();
    }

    public void FinishPlacementFromUI()
    {
        bool reachedTable = _hiddenRenderers.Count == 0;   // released over the inventory: a cancel, no message
        ShowHiddenRenderers();
        if (_selectedObstacle != null)
        {
            ResetVisualFeedback(_selectedObstacle);
            SetHeldOutline(_selectedObstacle, false);

            Collider col = _selectedObstacle.GetComponent<Collider>();
            if (col != null) col.enabled = true;

            bool isOutsideTable = !IsWithinTargetZone(_selectedObstacle);
            bool isOverlappingGoal = IsOverlappingGoalZone(_selectedObstacle, _selectedObstacle.transform.position);
            bool isOverlappingObstacle = IsOverlappingOtherObstacle(_selectedObstacle);

            if (isOutsideTable || isOverlappingGoal || isOverlappingObstacle)
            {
                string reason = isOutsideTable ? "테이블 영역 이탈" : "컵 목표 구역 침범";
                if (!isOutsideTable && !isOverlappingGoal)
                    reason = "overlapping another obstacle";
                Debug.LogWarning($"[Placement] UI 드롭 무효화 및 환불. 사유: {reason}");
                if (reachedTable) StageUIManager.ShowPlacementRefused(isOutsideTable, isOverlappingGoal);

                if (_currentSourceSlot != null)
                    _currentSourceSlot.ReturnItem();

                Destroy(_selectedObstacle);
            }
            else
            {
                SettleOnSurface(_selectedObstacle);

                if (_currentSourceSlot != null)
                {
                    _itemOriginMap[_selectedObstacle] = _currentSourceSlot;
                    _placementHistory.Push(_selectedObstacle);
                }

                if (autoUpdateRegionsOnDrop && placementFinder != null)
                    placementFinder.RunStep2();
            }

            _isDragging = false;
            _selectedObstacle = null;
            _currentSourceSlot = null;
        }
    }

    // Undo 버튼
    public bool UndoLastPlacement()
    {
        Debug.Log($"[Undo Run] 호출됨 - 남은 히스토리 개수: {_placementHistory.Count}, 잠금상태: {StageUIManager.IsLocked}");

        if (StageUIManager.IsLocked)
            return false;

        while (_placementHistory.Count > 0)
        {
            GameObject target = _placementHistory.Pop();

            if (target == null)
                continue;

            if (_itemOriginMap.TryGetValue(target, out var originSlot) && originSlot != null)
            {
                originSlot.ReturnItem();
                _itemOriginMap.Remove(target);
            }

            Destroy(target);

            if (autoUpdateRegionsOnDrop && placementFinder != null)
                Invoke(nameof(UpdateRegionsDelayed), 0.05f);

            Debug.Log("[Undo Success] 오브젝트 파괴 및 수량 복구 완료");
            return true;
        }

        Debug.LogWarning("[Undo Fail] 되돌릴 배치 이력이 없습니다.");
        return false;
    }

    private void UpdateRegionsDelayed()
    {
        if (placementFinder != null)
            placementFinder.RunStep2();
    }

    // Objects the stage placed on the table (StageData.fixedObjects) stay where they are.
    private static bool IsFixedObject(Collider col)
    {
        return col != null && col.GetComponentInParent<FixedStageObject>() != null;
    }

    private void SetHeldOutline(GameObject obstacle, bool held)
    {
        if (showHeldOutline || !held)
            HeldOutline.Set(obstacle, held, heldOutlineColor, heldOutlineWidth);
    }

    // The drag lifts the obstacle by yOffset; a valid drop lowers it so its bottom rests on the surface below it.
    private void SettleOnSurface(GameObject go)
    {
        if (go == null) return;

        Vector3 position = go.transform.position;
        if (Physics.Raycast(position + Vector3.up * 5f, Vector3.down, out RaycastHit hit, 10f, supportLayerMask, QueryTriggerInteraction.Ignore))
            go.transform.position = new Vector3(position.x, hit.point.y + GetBottomOffset(go), position.z);
        else
            go.transform.position = position - Vector3.up * yOffset;
        Physics.SyncTransforms();
    }

    // Height from the obstacle's bottom to its pivot (transform.position), so the bottom rests on the surface.
    // The collider is disabled while dragging, and a disabled collider's bounds are empty (size 0): using them sank
    // every dragged obstacle into the table by half its height (a tumbler most visibly). So read the BoxCollider's own
    // settings (valid while disabled), else the renderers' bounds; both also handle a pivot that is not at the center.
    private float GetBottomOffset(GameObject go)
    {
        if (go == null) return 0.05f;

        if (TryGetOrientedBox(go, out Vector3 center, out Vector3 half, out Quaternion rotation))
        {
            // Lowest point of the oriented box: its center minus its extent along the world vertical axis.
            Vector3 up = Quaternion.Inverse(rotation) * Vector3.up;
            float halfHeight = Mathf.Abs(up.x) * half.x + Mathf.Abs(up.y) * half.y + Mathf.Abs(up.z) * half.z;
            return go.transform.position.y - (center.y - halfHeight);
        }

        if (TryGetRendererBounds(go, out Bounds bounds))
            return go.transform.position.y - bounds.min.y;

        return 0.05f;
    }

    // 배치된 장애물 제거, 내부 관리 데이터 초기화
    public void ClearAllObstacles()
    {
        foreach (var obstacle in _itemOriginMap.Keys)
        {
            if (obstacle != null)
                Destroy(obstacle);
        }
        _itemOriginMap.Clear();
        _placementHistory.Clear();

        if (_selectedObstacle != null)
        {
            Destroy(_selectedObstacle);
            _selectedObstacle = null;
        }

        _isDragging = false;
        _currentSourceSlot = null;

        if (autoUpdateRegionsOnDrop && placementFinder != null)
            placementFinder.RunStep2();
    }

    private bool IsWithinTargetZone(GameObject obj)
    {
        if (targetZoneCollider == null || obj == null)
            return true;

        Vector3 checkPos = obj.transform.position;
        Vector3 closestPoint = targetZoneCollider.ClosestPoint(checkPos);

        // Y축 높이 차이를 배제하고, XZ 수평 평면 상에서만 테두리 이탈 여부 검사
        Vector2 horizontalDiff = new Vector2(closestPoint.x - checkPos.x, closestPoint.z - checkPos.z);
        return horizontalDiff.sqrMagnitude < 0.001f;
    }

    // 2. 컵 목표 구역(TargetZone) 침범 검사
    private bool IsOverlappingGoalZone(GameObject obstacleObj, Vector3 placePos)
    {
        if (goalZoneCollider == null || obstacleObj == null) return false;

        Physics.SyncTransforms();

        Vector3 closestPoint = goalZoneCollider.ClosestPoint(placePos);
        Vector2 horizontalDiff = new Vector2(closestPoint.x - placePos.x, closestPoint.z - placePos.z);
        if (horizontalDiff.sqrMagnitude < 0.001f)
        {
            return true;
        }

        // Oriented footprint (a rotated obstacle's world bounds are larger than the obstacle itself)
        if (TryGetOrientedBox(obstacleObj, out Vector3 boxCenter, out Vector3 boxHalf, out Quaternion boxRotation))
        {
            boxHalf.y += 0.5f;      // XZ test: the thin zone box and the lifted (yOffset) obstacle need not meet in height
            foreach (Collider hit in Physics.OverlapBox(boxCenter, boxHalf, boxRotation, Physics.AllLayers, QueryTriggerInteraction.Collide))
            {
                if (hit == goalZoneCollider)
                    return true;
            }
            return false;
        }

        // 콜라이더 바운드 검사
        Collider obstacleCol = obstacleObj.GetComponentInChildren<Collider>();
        if (obstacleCol != null && obstacleCol.enabled && goalZoneCollider.bounds.Intersects(obstacleCol.bounds))
        {
            return true;
        }

        // 드래그 중(콜라이더 비활성 상태)을 대비한 렌더러 바운드 겹침 검사
        Renderer rend = obstacleObj.GetComponentInChildren<Renderer>();
        if (rend != null && goalZoneCollider.bounds.Intersects(rend.bounds))
        {
            return true;
        }

        return false;
    }

    // 시각적 피드백
    private void UpdateVisualFeedback()
    {
        if (!useVisualFeedback || _selectedObstacle == null)
            return;

        bool isOutsideTable = !IsWithinTargetZone(_selectedObstacle);
        bool isOverlappingGoal = IsOverlappingGoalZone(_selectedObstacle, _selectedObstacle.transform.position);
        bool isInvalid = isOutsideTable || isOverlappingGoal || IsOverlappingOtherObstacle(_selectedObstacle);

        ApplyVisualFeedback(_selectedObstacle, isInvalid);
    }

    // Other obstacle under the dragged one's footprint. The dragged obstacle's collider is disabled while dragging,
    // so its footprint comes from its BoxCollider's settings (oriented, follows rotation), or from its renderers when it
    // has no BoxCollider; other obstacles are found by their colliders on obstacleLayerMask.
    private bool IsOverlappingOtherObstacle(GameObject obstacleObj)
    {
        if (!preventObstacleOverlap || obstacleObj == null)
            return false;

        Physics.SyncTransforms();

        if (!TryGetOrientedBox(obstacleObj, out Vector3 center, out Vector3 half, out Quaternion rotation))
        {
            if (!TryGetRendererBounds(obstacleObj, out Bounds footprint))
                return false;
            center = footprint.center;
            half = footprint.extents;
            rotation = Quaternion.identity;
        }

        Vector3 halfExtents = new Vector3(
            Mathf.Max(0.001f, half.x - overlapTolerance),
            half.y + 0.1f,      // reaches the table surface below the lifted (yOffset) drag position
            Mathf.Max(0.001f, half.z - overlapTolerance));

        Collider[] hits = Physics.OverlapBox(center, halfExtents, rotation, obstacleLayerMask, QueryTriggerInteraction.Ignore);
        foreach (Collider hit in hits)
        {
            if (hit == null || !hit.enabled)
                continue;
            if (hit.transform == obstacleObj.transform || hit.transform.IsChildOf(obstacleObj.transform))
                continue;
            return true;
        }

        return false;
    }

    // World-space oriented box of the obstacle's BoxCollider (valid while the collider is disabled during a drag).
    private static bool TryGetOrientedBox(GameObject go, out Vector3 center, out Vector3 halfExtents, out Quaternion rotation)
    {
        BoxCollider box = go.GetComponent<BoxCollider>();
        if (box == null)
        {
            center = Vector3.zero;
            halfExtents = Vector3.zero;
            rotation = Quaternion.identity;
            return false;
        }

        Vector3 scale = box.transform.lossyScale;
        center = box.transform.TransformPoint(box.center);
        halfExtents = new Vector3(Mathf.Abs(box.size.x * scale.x), Mathf.Abs(box.size.y * scale.y), Mathf.Abs(box.size.z * scale.z)) * 0.5f;
        rotation = box.transform.rotation;
        return true;
    }

    private static bool TryGetRendererBounds(GameObject go, out Bounds bounds)
    {
        bounds = new Bounds();
        bool found = false;
        foreach (Renderer r in go.GetComponentsInChildren<Renderer>())
        {
            if (r == null || !r.enabled || HeldOutline.IsOutlineRenderer(r))
                continue;
            if (!found) { bounds = r.bounds; found = true; }
            else bounds.Encapsulate(r.bounds);
        }
        return found;
    }

    private void ApplyVisualFeedback(GameObject target, bool isInvalid)
    {
        if (target == null) return;
        if (_propBlock == null) _propBlock = new MaterialPropertyBlock();

        Renderer[] renderers = target.GetComponentsInChildren<Renderer>();
        if (renderers == null || renderers.Length == 0) return;

        if (isInvalid)
        {
            _propBlock.SetColor(ColorProp, invalidColor);
            _propBlock.SetColor(BaseColorProp, invalidColor);

            foreach (var r in renderers)
            {
                if (r != null)
                    r.SetPropertyBlock(_propBlock);
            }
        }
        else
        {
            if (tintValidPlacement)
            {
                _propBlock.SetColor(ColorProp, validColor);
                _propBlock.SetColor(BaseColorProp, validColor);
                foreach (var r in renderers)
                {
                    if (r != null)
                        r.SetPropertyBlock(_propBlock);
                }
            }
            else
            {
                // 원본 머티리얼 상태 유지
                foreach (var r in renderers)
                {
                    if (r != null)
                        r.SetPropertyBlock(null);
                }
            }
        }
    }

    private void ResetVisualFeedback(GameObject target)
    {
        if (target == null) return;

        Renderer[] renderers = target.GetComponentsInChildren<Renderer>();
        if (renderers == null) return;

        foreach (var r in renderers)
        {
            if (r != null)
                r.SetPropertyBlock(null);
        }
    }

    public void SetMaxObstacleCount(int count)
    {
        maxObstacleCount = Mathf.Max(1, count);
    }
}