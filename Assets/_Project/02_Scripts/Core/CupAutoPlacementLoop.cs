using System.Collections;
using UnityEngine;

public class CupAutoPlacementLoop : MonoBehaviour
{
    [Header("References")]
    [SerializeField] private PlacementWebSocketClient placementClient;
    [SerializeField] private GameObject cupPrefab;
    [SerializeField] private Transform cupSpawnPoint;

    [Header("Current Target Cup")]
    [SerializeField] private GameObject currentCup;

    [Header("Placement Settings")]
    [SerializeField] private float moveDuration = 0.6f;
    [SerializeField] private float extraYOffset = 0.01f;
    [SerializeField] private bool keepPlacedCupInScene = true;

    [Header("Naming")]
    [SerializeField] private string currentTargetCupName = "CoffeeCup_01";
    [SerializeField] private string placedCupNamePrefix = "PlacedCup_";

    private bool _isBusy = false;
    private int _placedIndex = 1;

    private void Start()
    {
        if (currentCup == null)
            currentCup = FindCurrentTargetCup();

        if (currentCup == null && cupPrefab != null && cupSpawnPoint != null)
            SpawnNewCup();
    }

    [ContextMenu("Execute Placement From Latest Recommendation")]
    public void ExecutePlacementFromLatestRecommendation()
    {
        if (_isBusy)
        {
            Debug.LogWarning("[CupAutoPlacementLoop] Busy now, please wait.");
            return;
        }

        if (placementClient == null)
        {
            Debug.LogWarning("[CupAutoPlacementLoop] placementClient is null.");
            return;
        }

        if (!placementClient.TryGetLatestTopRecommendation(out var topRecommendation) || topRecommendation == null)
        {
            Debug.LogWarning("[CupAutoPlacementLoop] No latest recommendation. Please click SendCurrentScene first.");
            return;
        }

        if (string.IsNullOrEmpty(topRecommendation.region_id))
        {
            Debug.LogWarning("[CupAutoPlacementLoop] Latest recommendation has empty region_id.");
            return;
        }

        if (currentCup == null)
            currentCup = FindCurrentTargetCup();

        if (currentCup == null && cupPrefab != null && cupSpawnPoint != null)
            SpawnNewCup();

        if (currentCup == null)
        {
            Debug.LogWarning("[CupAutoPlacementLoop] currentCup is null, cannot move.");
            return;
        }

        // 先清掉之前的UI和标识
        placementClient.ClearRecommendationView();

        Debug.Log("[CupAutoPlacementLoop] Execute placement -> " + topRecommendation.region_id);
        StartCoroutine(PlaceCupAndSpawnNext(topRecommendation.region_id));
    }

    public void SpawnOnlyIfNeeded()
    {
        if (currentCup == null)
            currentCup = FindCurrentTargetCup();

        if (currentCup == null && cupPrefab != null && cupSpawnPoint != null)
            SpawnNewCup();
    }

    private IEnumerator PlaceCupAndSpawnNext(string targetRegionId)
    {
        _isBusy = true;

        if (placementClient == null)
        {
            Debug.LogWarning("[CupAutoPlacementLoop] placementClient is null.");
            _isBusy = false;
            yield break;
        }

        if (!placementClient.TryGetRegionPlacementPoint(targetRegionId, out var regionCenter, out var surfaceY))
        {
            Debug.LogWarning("[CupAutoPlacementLoop] Cannot find computed region data: " + targetRegionId);
            _isBusy = false;
            yield break;
        }

        yield return MoveCupToRegion(currentCup, regionCenter, surfaceY);

        if (keepPlacedCupInScene)
        {
            currentCup.name = placedCupNamePrefix + _placedIndex.ToString("000");
            _placedIndex++;
        }
        else
        {
            Destroy(currentCup);
        }

        currentCup = null;

        if (cupSpawnPoint != null)
        {
            SpawnNewCup();
        }
        else
        {
            Debug.LogWarning("[CupAutoPlacementLoop] cupSpawnPoint is null, cannot spawn next cup.");
        }

        _isBusy = false;
    }

    private IEnumerator MoveCupToRegion(GameObject cup, Vector3 regionCenter, float surfaceY)
    {
        if (cup == null)
            yield break;

        Rigidbody rb = cup.GetComponent<Rigidbody>();
        bool hadRb = rb != null;
        bool oldKinematic = false;

        if (hadRb)
        {
            oldKinematic = rb.isKinematic;
            rb.linearVelocity = Vector3.zero;
            rb.angularVelocity = Vector3.zero;
            rb.isKinematic = true;
        }

        Vector3 startPos = cup.transform.position;
        Quaternion startRot = cup.transform.rotation;

        Vector3 targetPos = CalculatePlacementPosition(regionCenter, surfaceY, cup);
        Quaternion targetRot = Quaternion.Euler(0f, startRot.eulerAngles.y, 0f);

        float t = 0f;
        while (t < moveDuration)
        {
            t += Time.deltaTime;
            float k = Mathf.Clamp01(t / moveDuration);
            float smooth = Mathf.SmoothStep(0f, 1f, k);

            cup.transform.position = Vector3.Lerp(startPos, targetPos, smooth);
            cup.transform.rotation = Quaternion.Slerp(startRot, targetRot, smooth);

            yield return null;
        }

        cup.transform.position = targetPos;
        cup.transform.rotation = targetRot;

        if (hadRb)
        {
            rb.isKinematic = oldKinematic;
            rb.linearVelocity = Vector3.zero;
            rb.angularVelocity = Vector3.zero;
        }
    }

    private Vector3 CalculatePlacementPosition(Vector3 regionCenter, float surfaceY, GameObject cup)
    {
        float cupHalfHeight = 0.05f;

        Collider cupCol = cup.GetComponentInChildren<Collider>();
        if (cupCol != null)
        {
            cupHalfHeight = cupCol.bounds.extents.y;
        }
        else
        {
            Renderer cupRenderer = cup.GetComponentInChildren<Renderer>();
            if (cupRenderer != null)
                cupHalfHeight = cupRenderer.bounds.extents.y;
        }

        return new Vector3(regionCenter.x, surfaceY + cupHalfHeight + extraYOffset, regionCenter.z);
    }

    private void SpawnNewCup()
    {
        if (cupPrefab == null)
        {
            Debug.LogWarning("[CupAutoPlacementLoop] cupPrefab is null, cannot spawn.");
            return;
        }

        if (cupSpawnPoint == null)
        {
            Debug.LogWarning("[CupAutoPlacementLoop] cupSpawnPoint is null, cannot spawn.");
            return;
        }

        GameObject newCup = Instantiate(cupPrefab, cupSpawnPoint.position, cupSpawnPoint.rotation);
        newCup.name = currentTargetCupName;
        currentCup = newCup;

        Rigidbody rb = newCup.GetComponent<Rigidbody>();
        if (rb != null)
        {
            rb.linearVelocity = Vector3.zero;
            rb.angularVelocity = Vector3.zero;
            rb.isKinematic = false;
        }

        Debug.Log("[CupAutoPlacementLoop] Spawned new cup: " + newCup.name);
    }

    private GameObject FindCurrentTargetCup()
    {
        return GameObject.Find(currentTargetCupName);
    }

    public GameObject GetCurrentCup()
    {
        return currentCup;
    }

    public void SetCurrentCup(GameObject cup)
    {
        currentCup = cup;
        if (currentCup != null)
            currentCup.name = currentTargetCupName;
    }
}