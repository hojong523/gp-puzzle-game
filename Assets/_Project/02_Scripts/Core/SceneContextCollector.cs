using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;

// Collects SpatialContext + ObjectSemantic[] + Region[] into a single ScenePayload.
// Region extraction and Representative Point / Centroid computation stay in StablePlacementFinder;
// this component only gathers and packages the data (no placement or evaluation logic).
public class SceneContextCollector : MonoBehaviour
{
    [Header("References")]
    public StablePlacementFinder placementFinder;

    [Tooltip("Source of the current stage number (stageId). If empty, the first InventoryManager in the scene is used; if none, StablePlacementFinder's stageId is kept.")]
    public InventoryManager inventoryManager;

    [Header("Spatial Context")]
    public SpatialContext spatialContext = new SpatialContext();

    [Header("Target Object (object being placed)")]
    [Tooltip("ObjectSemantic of the cup. If empty, placementFinder.cupObject's ObjectSemantic is used.")]
    public ObjectSemantic targetObject;

    [Header("Options")]
    [Tooltip("Also collect ObjectSemantic components on inactive GameObjects.")]
    public bool includeInactiveObjects = false;

    public ScenePayload BuildScenePayload()
    {
        if (placementFinder == null)
        {
            Debug.LogError("[SceneContextCollector] placementFinder is not assigned.");
            return null;
        }

        // Regions (id, supportType, centroid, physicalProperties, distancesToObjects), targetZone and stageId
        // come from the existing StablePlacementFinder summary, unchanged.
        StablePlacementFinder.LlmSummary summary = placementFinder.BuildLlmSummary();
        ObjectSemantic target = ResolveTargetObject();

        return new ScenePayload
        {
            stageId = ResolveStageId(summary.stageId),
            targetZone = summary.targetZone,
            meta = BuildMeta(summary),
            targetObject = target != null ? ToSceneObject(target) : new SceneObjectPayload(),
            objects = CollectObjects(target),
            supports = CollectSupports(),
            regions = summary.regions
        };
    }

    public string BuildScenePayloadJson(bool prettyPrint = true)
    {
        ScenePayload payload = BuildScenePayload();
        return payload != null ? JsonUtility.ToJson(payload, prettyPrint) : null;
    }

    [ContextMenu("Log Scene Payload JSON")]
    public void LogScenePayloadJson()
    {
        Debug.Log("[SceneContextCollector] ScenePayload JSON\n" + BuildScenePayloadJson());
    }

    private SceneMetaPayload BuildMeta(StablePlacementFinder.LlmSummary summary)
    {
        SpatialContext ctx = spatialContext ?? new SpatialContext();
        StageData stage = ResolveInventory() != null ? inventoryManager.CurrentStageData : null;

        // The current stage's context (StageData) comes first; empty values fall back to this component's
        // SpatialContext, then to the strings configured on StablePlacementFinder.
        return new SceneMetaPayload
        {
            sceneId = ctx.sceneId,
            spatialContext = FirstNonEmpty(stage != null ? stage.spatialContext : null, ctx.spatialContext,
                summary.meta != null ? summary.meta.spatialContext : ""),
            activityContext = FirstNonEmpty(stage != null ? stage.activityContext : null, ctx.activityContext,
                summary.meta != null ? summary.meta.activityContext : "")
        };
    }

    private static string FirstNonEmpty(params string[] values)
    {
        foreach (string v in values)
        {
            if (!string.IsNullOrWhiteSpace(v))
                return v;
        }
        return "";
    }

    private InventoryManager ResolveInventory()
    {
        if (inventoryManager == null)
        {
            inventoryManager = FindFirstObjectByType<InventoryManager>();
        }
        return inventoryManager;
    }

    // Current stage number from InventoryManager (1-based); falls back to the summary value when unavailable.
    private int ResolveStageId(int fallback)
    {
        int stageNumber = ResolveInventory() != null ? inventoryManager.CurrentStageNumber : 0;
        return stageNumber > 0 ? stageNumber : fallback;
    }

    private ObjectSemantic ResolveTargetObject()
    {
        if (targetObject != null)
            return targetObject;

        if (placementFinder != null && placementFinder.cupObject != null)
            return placementFinder.cupObject.GetComponentInChildren<ObjectSemantic>(true);

        return null;
    }

    private List<SceneObjectPayload> CollectObjects(ObjectSemantic target)
    {
        FindObjectsInactive inactive = includeInactiveObjects ? FindObjectsInactive.Include : FindObjectsInactive.Exclude;

        return FindObjectsByType<ObjectSemantic>(inactive, FindObjectsSortMode.None)
            .Where(s => s != null && s != target)
            .OrderBy(s => s.gameObject.name, StringComparer.Ordinal) // deterministic order for the same scene
            .Select(ToSceneObject)
            .ToList();
    }

    private List<SupportSurfacePayload> CollectSupports()
    {
        var list = new List<SupportSurfacePayload>();
        int layer = LayerMask.NameToLayer(placementFinder.supportLayerName);
        if (layer < 0)
            return list;

        foreach (Collider c in FindObjectsByType<Collider>(FindObjectsInactive.Exclude, FindObjectsSortMode.None)
                     .Where(c => c != null && c.gameObject.layer == layer)
                     .OrderBy(c => c.gameObject.name, StringComparer.Ordinal))
        {
            list.Add(new SupportSurfacePayload
            {
                supportName = c.gameObject.name,
                sizeMeters = new StablePlacementFinder.Vector3Dto(c.bounds.size),
                center = new StablePlacementFinder.Vector3Dto(c.bounds.center)
            });
        }
        return list;
    }

    // Combined collider size (renderers if there is no enabled collider), measured in the object's own frame (around its
    // vertical axis) so that rotating an obstacle on the table does not change the size sent to the server.
    // An unrotated object gives the same values as its world bounds. Null when the object has neither.
    private static StablePlacementFinder.Vector3Dto MeasureSize(GameObject go)
    {
        Quaternion toLocal = Quaternion.Inverse(Quaternion.Euler(0f, go.transform.eulerAngles.y, 0f));
        Vector3 origin = go.transform.position;
        Bounds b = new Bounds();
        bool has = false;

        // Colliders first: they define the object's size for distances and placement. A 3D model under "Visual"
        // (Tools > Graduate Game > Apply Visual Model) is fitted inside the collider and does not change the size.
        foreach (Collider c in go.GetComponentsInChildren<Collider>(true))
        {
            if (!c.enabled) continue;   // a disabled collider has empty bounds
            foreach (Vector3 corner in Corners(c))
                Add(ref b, ref has, toLocal * (corner - origin));
        }

        if (!has)
        {
            foreach (Renderer r in go.GetComponentsInChildren<Renderer>(true))
            {
                if (HeldOutline.IsOutlineRenderer(r)) continue;   // the held-object outline is not part of the object
                foreach (Vector3 corner in Corners(r.bounds))
                    Add(ref b, ref has, toLocal * (corner - origin));
            }
        }

        // Millimeter precision: rotating an object leaves float noise (0.35000002) that would change the LLM input.
        return has ? new StablePlacementFinder.Vector3Dto(RoundMm(b.size)) : null;
    }

    private static Vector3 RoundMm(Vector3 v)
    {
        return new Vector3(Mathf.Round(v.x * 1000f) / 1000f, Mathf.Round(v.y * 1000f) / 1000f, Mathf.Round(v.z * 1000f) / 1000f);
    }

    private static void Add(ref Bounds b, ref bool has, Vector3 point)
    {
        if (!has) { b = new Bounds(point, Vector3.zero); has = true; }
        else b.Encapsulate(point);
    }

    // World corners of a collider: the oriented box for a BoxCollider, otherwise its world bounds.
    private static IEnumerable<Vector3> Corners(Collider c)
    {
        if (!(c is BoxCollider box))
            return Corners(c.bounds);

        var corners = new List<Vector3>(8);
        Vector3 half = box.size * 0.5f;
        for (int i = 0; i < 8; i++)
        {
            Vector3 local = box.center + new Vector3((i & 1) == 0 ? -half.x : half.x, (i & 2) == 0 ? -half.y : half.y, (i & 4) == 0 ? -half.z : half.z);
            corners.Add(box.transform.TransformPoint(local));
        }
        return corners;
    }

    private static IEnumerable<Vector3> Corners(Bounds bounds)
    {
        Vector3 min = bounds.min, max = bounds.max;
        for (int i = 0; i < 8; i++)
            yield return new Vector3((i & 1) == 0 ? min.x : max.x, (i & 2) == 0 ? min.y : max.y, (i & 4) == 0 ? min.z : max.z);
    }

    private static SceneObjectPayload ToSceneObject(ObjectSemantic s)
    {
        return new SceneObjectPayload
        {
            objectName = s.gameObject.name,
            position = new StablePlacementFinder.Vector3Dto(s.transform.position),
            semantic = s.ToPayload(),
            sizeMeters = MeasureSize(s.gameObject),
            yawDegrees = Mathf.Round(s.transform.eulerAngles.y * 10f) / 10f,
            playerPlaced = s.GetComponentInParent<PlayerPlacedObject>() != null
        };
    }
}
