using System.Collections.Generic;
using System.Linq;
using System.Text;
using System.IO;
using UnityEngine;

public class StablePlacementFinder : MonoBehaviour
{
    [Header("Cup Target (Placement Object)")]
    public GameObject cupObject;
    public bool autoComputeCupRadius = true;

    [Header("Cup Params")]
    public float cupRadius = 0.04f;
    public float margin = 0.015f;
    public float maxTiltAngleDeg = 15f;

    [Header("Sampling")]
    public int samplesPerSupport = 600;
    public float rayHeightAbove = 0.6f;

    [Tooltip("Measure the true top surface height of each support by raycasting (recommended)")]
    public bool measureTopYByRaycast = true;

    [Tooltip("Tolerance to accept points near the top face (meters). For meshes, 0.05~0.12 is typical.")]
    public float topFaceYTolerance = 0.08f;

    [Header("Region Clustering")]
    public float clusterEps = 0.10f;
    public int minPointsPerRegion = 20;

    [Header("Sub-Region Subdivision (A/B)")]
    [Tooltip("true: split large regions into sub-regions on a world-aligned XZ grid and use the valid sample point closest to the centroid as the Representative Point. false: legacy behavior (one region per connected cluster, Representative Point = mean centroid).")]
    public bool subdivideRegions = true;

    [Tooltip("Sub-region grid cell size in meters. Keep it <= the TargetZone size so a Representative Point can fall inside the zone.")]
    public float subRegionCellSize = 0.4f;

    [Tooltip("Regions whose largest XZ extent is <= cellSize * this factor are not split.")]
    public float subdivideMinExtentFactor = 1.5f;

    [Header("Layer")]
    public string supportLayerName = "SupportSurface";

    [Header("Safety Filters")]
    public bool rejectHugeSupports = true;
    public float maxSupportBoundsSize = 5.0f;

    [Header("Debug")]
    public bool drawGizmos = true;
    public bool logSupports = true;

    [Header("Target Zone")]
    public TargetZone targetZone;

    [Header("Determinism")]
    [Tooltip("With the same seed, sampling will be deterministic (Random.InitState at RunStep2 start)")]
    public int randomSeed = 1500;

    [Header("Distance Output")]
    [Tooltip("Optional explicit distance target list. If empty, targets are auto-collected from the scene (objects with Collider/Renderer).")]
    public List<GameObject> distanceTargets = new();

    [Tooltip("If true, supports (tables/folders/etc.) are also included as distance targets")]
    public bool includeSupportSurfacesAsTargets = true;

    [Tooltip("If true, cupObject is included as a distance target")]
    public bool includeCupAsTarget = false;

    [Tooltip("If multiple objects share the same name, keep only one (recommended: true)")]
    public bool dedupeTargetsByName = true;

    [Tooltip("When deduping by name: true keeps leaf/child objects; false keeps root/parent objects")]
    public bool preferLeafObjectWhenDedupe = true;

    [Header("Distance Exclusion (by name)")]
    [Tooltip("Exclude object names from distance results (comma-separated). Example: 'Table,Coffee,Floor'")]
    public string excludeDistanceTargetNamesCsv = "";

    [Header("Skip Distances For Supports (by name)")]
    [Tooltip("Skip computing distancesToObjects for specific supports (comma-separated). Example: 'Folder'")]
    public string skipDistanceForSupportNamesCsv = "";

    [Header("Debug Output Filter")]
    [Tooltip("If empty, prints detailed logs for all supports. Otherwise, only supports whose name contains any token (comma-separated) are logged.")]
    public string debugSupportNameFilterCsv = "";

    [Tooltip("Max number of points to print in console logs (to avoid flooding)")]
    public int maxPointsToLog = 5;

    [Header("LLM JSON Export")]
    public string spatialContext = "Dining";
    public string activityContext = "Eating Meal";
    public bool autoExportJsonAfterRun = true;
    public string exportFileName = "llm_region_summary.json";

    private float R;
    private float cosMaxTilt;
    private int supportLayer;

    private HashSet<string> excludeDistanceNamesSet = new HashSet<string>();
    private HashSet<string> skipDistanceSupportNamesSet = new HashSet<string>();

    [System.Serializable]
    public class RegionResult
    {
        public string supportId;
        public Collider supportCollider;

        public List<Vector3> points = new();
        public Vector3 centroid;

        public List<NamedDistance> distancesToObjects = new();
    }

    [System.Serializable]
    public class NamedDistance
    {
        public string objectName;
        public float distance;
        public Vector3 objectCenter;
    }

    [System.Serializable]
    public class LlmMeta
    {
        public string spatialContext;
        public string activityContext;
    }

    [System.Serializable]
    public class LlmPhysicalProperties
    {
        public bool isFlat;
        public bool isDeformable;
    }

    [System.Serializable]
    public class Vector3Dto
    {
        public float x;
        public float y;
        public float z;
        public Vector3Dto(Vector3 v) { x = v.x; y = v.y; z = v.z; }
    }

    [System.Serializable]
    public class TargetZoneDto
    {
        public float centerX;
        public float centerZ;
        public float sizeX;
        public float sizeZ;
    }

    [System.Serializable]
    public class LlmDistance
    {
        public string objectName;
        public float distance;
    }

    [System.Serializable]
    public class LlmRegion
    {
        public string regionId;
        public string supportType;
        public Vector3Dto centroid; // 중심점 좌표 추가
        public LlmPhysicalProperties physicalProperties;
        public List<LlmDistance> distancesToObjects = new();
    }

    [System.Serializable]
    public class LlmSummary
    {
        public int stageId = 1;
        public TargetZoneDto targetZone; // 목표 구역 정보 추가
        public LlmMeta meta;
        public List<LlmRegion> regions = new();
    }

    public List<RegionResult> results = new();

    void Start()
    {
        if (autoComputeCupRadius && cupObject != null)
        {
            cupRadius = EstimateCupRadius(cupObject);
            if (logSupports) Debug.Log($"[Step2] Auto cupRadius={cupRadius:F4} from {cupObject.name}");
        }

        R = cupRadius + margin;
        cosMaxTilt = Mathf.Cos(maxTiltAngleDeg * Mathf.Deg2Rad);
        supportLayer = LayerMask.NameToLayer(supportLayerName);

        if (supportLayer < 0)
        {
            Debug.LogError($"[Step2] Layer '{supportLayerName}' not found.");
            return;
        }

        excludeDistanceNamesSet = ParseCsvToLowerSet(excludeDistanceTargetNamesCsv);
        skipDistanceSupportNamesSet = ParseCsvToLowerSet(skipDistanceForSupportNamesCsv);

        RunStep2();
    }

    [ContextMenu("Run Step2")]
    public void RunStep2()
    {
        if (autoComputeCupRadius && cupObject != null)
        {
            cupRadius = EstimateCupRadius(cupObject);
        }
        R = cupRadius + margin;
        cosMaxTilt = Mathf.Cos(maxTiltAngleDeg * Mathf.Deg2Rad);
        supportLayer = LayerMask.NameToLayer(supportLayerName);
        excludeDistanceNamesSet = ParseCsvToLowerSet(excludeDistanceTargetNamesCsv);
        skipDistanceSupportNamesSet = ParseCsvToLowerSet(skipDistanceForSupportNamesCsv);

        if (supportLayer < 0)
        {
            Debug.LogError($"[Step2] Layer '{supportLayerName}' not found.");
            return;
        }

        UnityEngine.Random.InitState(randomSeed);
        results.Clear();

        var supports = FindObjectsOfType<Collider>()
            .Where(c => c && c.enabled && !c.isTrigger && c.gameObject.layer == supportLayer)
            .ToList();

        if (rejectHugeSupports)
        {
            supports = supports.Where(c =>
            {
                var s = c.bounds.size;
                return Mathf.Max(s.x, s.z) <= maxSupportBoundsSize;
            }).ToList();
        }

        if (logSupports)
        {
            Debug.Log("[Step2] Supports:\n" + string.Join("\n", supports.Select(c =>
            {
                var b = c.bounds;
                return $"- {c.name} boundsSize=({b.size.x:F2},{b.size.y:F2},{b.size.z:F2})";
            })));
        }

        var targets = BuildDistanceTargetsIfNeeded(supports);

        foreach (var col in supports)
        {
            var b = col.bounds;

            float minX = b.min.x, maxX = b.max.x;
            float minZ = b.min.z, maxZ = b.max.z;

            float topY = measureTopYByRaycast ? MeasureTopY(col, b) : b.max.y;

            if (logSupports)
                Debug.Log($"[Step2] {col.name}: topY(measured)={topY:F3}  bounds.max.y={b.max.y:F3}");

            var validPoints = new List<Vector3>();

            for (int i = 0; i < samplesPerSupport; i++)
            {
                float x = UnityEngine.Random.Range(minX, maxX);
                float z = UnityEngine.Random.Range(minZ, maxZ);

                Vector3 origin = new Vector3(x, topY + rayHeightAbove, z);

                if (!Physics.Raycast(origin, Vector3.down, out RaycastHit hit, rayHeightAbove + 3f))
                    continue;

                if (hit.collider != col)
                    continue;

                if (Mathf.Abs(hit.point.y - topY) > topFaceYTolerance)
                    continue;

                if (Vector3.Dot(hit.normal.normalized, Vector3.up) < cosMaxTilt)
                    continue;

                if (!IsStableAtPoint(hit.point, col))
                    continue;

                validPoints.Add(hit.point);
            }

            if (logSupports)
                Debug.Log($"[Step2] {col.name}: validPoints={validPoints.Count}/{samplesPerSupport}");

            var regions = ClusterPoints(validPoints, clusterEps, minPointsPerRegion);

            if (subdivideRegions)
            {
                var subRegions = new List<List<Vector3>>();
                foreach (var cluster in regions)
                    subRegions.AddRange(RegionSubdivider.Split(cluster, b.min.x, b.min.z, subRegionCellSize, subdivideMinExtentFactor, minPointsPerRegion));
                regions = subRegions;
            }

            bool skipDistancesForThisSupport = ShouldSkipDistancesForSupport(col.gameObject.name);

            if (logSupports)
                Debug.Log($"[Step2] {col.name}: skipDistancesForThisSupport={skipDistancesForThisSupport}  skipCsv='{skipDistanceForSupportNamesCsv}'");

            int idx = 0;
            foreach (var region in regions)
            {
                var rr = new RegionResult
                {
                    supportCollider = col,
                    supportId = $"{col.gameObject.name}.R{idx}",
                    points = region,
                    // centroid is the Representative Point: nearest valid sample point when subdividing, mean centroid in legacy mode
                    centroid = subdivideRegions ? RegionSubdivider.PickRepresentativePoint(region) : ComputeCentroid(region)
                };

                rr.distancesToObjects = skipDistancesForThisSupport
                    ? new List<NamedDistance>()
                    : ComputeDistancesPolicyAware(
                        from: rr.centroid,
                        targets: targets,
                        supportGO: col.gameObject
                    );

                results.Add(rr);

                if (ShouldDebugPrintForSupport(col.gameObject.name))
                    DebugLogRegion(rr, skipDistancesForThisSupport);

                idx++;
            }
        }

       // Debug.Log($"[Step2] Found {results.Count} regions total.");

        if (autoExportJsonAfterRun)
        {
            ExportLlmJson();
        }
    }

    [ContextMenu("Export LLM JSON")]
    public void ExportLlmJson()
    {
        var summary = BuildLlmSummary();
        string json = JsonUtility.ToJson(summary, true);

        Debug.Log("[LLM JSON]\n" + json);

        string path = Path.Combine(Application.dataPath, exportFileName);
        File.WriteAllText(path, json, Encoding.UTF8);

        Debug.Log($"[LLM JSON] Exported to: {path}");
    }

    public LlmSummary BuildLlmSummary()
    {
        var summary = new LlmSummary
        {
            meta = new LlmMeta
            {
                spatialContext = spatialContext,
                activityContext = activityContext
            },
            regions = new List<LlmRegion>()
        };

        // TargetZone 정보 주입
        if (targetZone != null)
        {
            summary.targetZone = new TargetZoneDto
            {
                centerX = targetZone.transform.position.x,
                centerZ = targetZone.transform.position.z,
                sizeX = targetZone.zoneSize.x,
                sizeZ = targetZone.zoneSize.z
            };
        }

        foreach (var rr in results)
        {
            string supportName = rr.supportCollider != null ? rr.supportCollider.gameObject.name : "Unknown";
            string supportType = GetSupportTypeFromName(supportName);

            var region = new LlmRegion
            {
                regionId = rr.supportId,
                supportType = supportType,
                centroid = new Vector3Dto(rr.centroid), // Centroid 주입
                physicalProperties = new LlmPhysicalProperties
                {
                    isFlat = IsSupportFlat(supportType),
                    isDeformable = IsSupportDeformable(supportType)
                },
                distancesToObjects = rr.distancesToObjects
                    .Select(d => new LlmDistance
                    {
                        objectName = d.objectName,
                        distance = (float)System.Math.Round(d.distance, 3)
                    })
                    .ToList()
            };

            summary.regions.Add(region);
        }

        return summary;
    }

    string GetSupportTypeFromName(string supportName)
    {
        if (string.IsNullOrWhiteSpace(supportName))
            return "Unknown";

        string n = supportName.ToLowerInvariant();

        if (n.Contains("table") || n.Contains("desk")) return "Table";
        if (n.Contains("plate")) return "Plate";
        if (n.Contains("laptop")) return "Laptop";
        if (n.Contains("book")) return "Book";
        if (n.Contains("cushion")) return "Cushion";
        if (n.Contains("folder")) return "Folder";

        int idx = supportName.IndexOf('_');
        if (idx > 0)
            return supportName.Substring(0, idx);

        return supportName;
    }

    bool IsSupportFlat(string supportType)
    {
        switch (supportType)
        {
            case "Table":
            case "Plate":
            case "Laptop":
            case "Book":
            case "Cushion":
            case "Folder":
                return true;
            default:
                return true;
        }
    }

    bool IsSupportDeformable(string supportType)
    {
        switch (supportType)
        {
            case "Cushion":
                return true;
            default:
                return false;
        }
    }

    static bool IsTableName(string name)
    {
        if (string.IsNullOrWhiteSpace(name)) return false;
        string n = name.ToLowerInvariant();
        return n.Contains("table") || n.Contains("desk");
    }

    static bool IsCoffeeCupName(string name)
    {
        if (string.IsNullOrWhiteSpace(name)) return false;
        string n = name.ToLowerInvariant();
        return n.Contains("coffeecup") || n.Contains("coffee_cup") || (n.Contains("coffee") && n.Contains("cup"));
    }

    bool ShouldDebugPrintForSupport(string supportName)
    {
        if (string.IsNullOrWhiteSpace(debugSupportNameFilterCsv))
            return true;

        var tokens = debugSupportNameFilterCsv
            .Split(',')
            .Select(s => s.Trim())
            .Where(s => !string.IsNullOrWhiteSpace(s))
            .Select(s => s.ToLowerInvariant())
            .ToList();

        if (tokens.Count == 0) return true;

        string n = supportName.ToLowerInvariant();
        return tokens.Any(t => n.Contains(t));
    }

    bool ShouldSkipDistancesForSupport(string supportName)
    {
        if (IsTableName(supportName))
            return false;

        if (skipDistanceSupportNamesSet == null || skipDistanceSupportNamesSet.Count == 0)
            return false;

        string n = supportName.ToLowerInvariant();
        return skipDistanceSupportNamesSet.Any(k => n.Contains(k));
    }

    void DebugLogRegion(RegionResult rr, bool distancesSkipped)
    {
        var sb = new StringBuilder();
        sb.AppendLine($"[Step2][Region] {rr.supportId}");
        sb.AppendLine($"- centroid = ({rr.centroid.x:F3}, {rr.centroid.y:F3}, {rr.centroid.z:F3})");
        sb.AppendLine($"- pointsCount = {rr.points.Count}");

        int n = Mathf.Min(maxPointsToLog, rr.points.Count);
        sb.AppendLine($"- points (first {n}/{rr.points.Count}):");
        for (int i = 0; i < n; i++)
        {
            var p = rr.points[i];
            sb.AppendLine($"  [{i}] ({p.x:F3}, {p.y:F3}, {p.z:F3})");
        }

        if (distancesSkipped)
        {
            sb.AppendLine("- distancesToObjects: (skipped for this support)");
        }
        else
        {
            sb.AppendLine("- distancesToObjects (sorted by nearest):");
            foreach (var d in rr.distancesToObjects)
            {
                sb.AppendLine($"  {d.objectName}: dist={d.distance:F3}  center=({d.objectCenter.x:F3},{d.objectCenter.y:F3},{d.objectCenter.z:F3})");
            }
        }

       // Debug.Log(sb.ToString());
    }

    List<GameObject> BuildDistanceTargetsIfNeeded(List<Collider> supports)
    {
        if (distanceTargets != null && distanceTargets.Count > 0)
        {
            return distanceTargets
                .Where(go => go != null && go.activeInHierarchy)
                .Distinct()
                .ToList();
        }

        var set = new HashSet<GameObject>();

        foreach (var c in FindObjectsOfType<Collider>())
        {
            if (!c || !c.enabled) continue;
            set.Add(c.gameObject);
        }

        foreach (var r in FindObjectsOfType<Renderer>())
        {
            if (!r || !r.enabled) continue;
            // A 3D model under "Visual" belongs to its owner (the object with the collider), not a separate target.
            Collider owner = r.GetComponentInParent<Collider>();
            if (owner != null) set.Add(owner.gameObject);
            else set.Add(r.gameObject);
        }

        if (!includeSupportSurfacesAsTargets)
        {
            foreach (var s in supports)
                set.Remove(s.gameObject);
        }

        if (!includeCupAsTarget && cupObject != null)
            set.Remove(cupObject);

        set.Remove(this.gameObject);

        var list = set.Where(go => go != null && go.activeInHierarchy).ToList();

        if (excludeDistanceNamesSet != null && excludeDistanceNamesSet.Count > 0)
        {
            list = list.Where(go => !excludeDistanceNamesSet.Contains(go.name.ToLowerInvariant())).ToList();
        }

        if (!dedupeTargetsByName)
            return list;

        var byName = new Dictionary<string, GameObject>(System.StringComparer.OrdinalIgnoreCase);

        foreach (var go in list)
        {
            if (!go) continue;

            string n = go.name;

            if (!byName.TryGetValue(n, out var chosen))
            {
                byName[n] = go;
                continue;
            }

            bool goIsLeaf = go.transform.childCount == 0;
            bool chosenIsLeaf = chosen.transform.childCount == 0;

            if (preferLeafObjectWhenDedupe)
            {
                if (goIsLeaf && !chosenIsLeaf)
                    byName[n] = go;
            }
            else
            {
                if (!goIsLeaf && chosenIsLeaf)
                    byName[n] = go;
            }
        }

        return byName.Values.ToList();
    }

    List<NamedDistance> ComputeDistancesPolicyAware(Vector3 from, List<GameObject> targets, GameObject supportGO)
    {
        bool supportIsTable = IsTableName(supportGO != null ? supportGO.name : "");

        var list = new List<NamedDistance>(targets.Count);

        foreach (var go in targets)
        {
            if (!go) continue;

            if (go == supportGO) continue;

            string goName = go.name;

            if (excludeDistanceNamesSet != null && excludeDistanceNamesSet.Contains(goName.ToLowerInvariant()))
                continue;

            if (supportIsTable)
            {
                if (IsCoffeeCupName(goName))
                    continue;
            }
            else
            {
                if (IsTableName(goName) || IsCoffeeCupName(goName))
                    continue;
            }

            Vector3 c = GetObjectCenter(go);
            float d = Vector3.Distance(from, c);

            list.Add(new NamedDistance
            {
                objectName = goName,
                distance = d,
                objectCenter = c
            });
        }

        return list.OrderBy(x => x.distance).ToList();
    }

    Vector3 GetObjectCenter(GameObject go)
    {
        var col = go.GetComponentInChildren<Collider>();
        if (col != null && col.enabled) return col.bounds.center;

        var rend = go.GetComponentInChildren<Renderer>();
        if (rend != null && rend.enabled) return rend.bounds.center;

        return go.transform.position;
    }

    static HashSet<string> ParseCsvToLowerSet(string csv)
    {
        if (string.IsNullOrWhiteSpace(csv)) return new HashSet<string>();
        return csv.Split(',')
            .Select(s => s.Trim())
            .Where(s => !string.IsNullOrWhiteSpace(s))
            .Select(s => s.ToLowerInvariant())
            .ToHashSet();
    }

    float MeasureTopY(Collider col, Bounds b)
    {
        const int N = 30;
        var ys = new List<float>(N);

        for (int i = 0; i < N; i++)
        {
            float x = UnityEngine.Random.Range(b.min.x, b.max.x);
            float z = UnityEngine.Random.Range(b.min.z, b.max.z);
            Vector3 origin = new Vector3(x, b.max.y + 1.0f, z);

            if (Physics.Raycast(origin, Vector3.down, out RaycastHit hit, 5.0f))
            {
                if (hit.collider == col)
                    ys.Add(hit.point.y);
            }
        }

        if (ys.Count == 0) return b.max.y;

        ys.Sort();
        int idx = Mathf.Clamp(Mathf.FloorToInt(0.9f * (ys.Count - 1)), 0, ys.Count - 1);
        return ys[idx];
    }

    float EstimateCupRadius(GameObject cup)
    {
        var col = cup.GetComponentInChildren<Collider>();
        if (col != null)
        {
            var s = col.bounds.size;
            return Mathf.Max(0.001f, 0.5f * Mathf.Min(s.x, s.z));
        }

        var rend = cup.GetComponentInChildren<Renderer>();
        if (rend != null)
        {
            var s = rend.bounds.size;
            return Mathf.Max(0.001f, 0.5f * Mathf.Min(s.x, s.z));
        }

        Debug.LogWarning("[Step2] Cannot estimate cupRadius. Using existing value.");
        return cupRadius;
    }

    bool IsStableAtPoint(Vector3 p, Collider support)
    {
        int dirs = 8;
        float yUp = 0.25f;

        for (int i = 0; i < dirs; i++)
        {
            float a = (Mathf.PI * 2f) * i / dirs;
            Vector3 offset = new Vector3(Mathf.Cos(a), 0, Mathf.Sin(a)) * R;
            Vector3 origin = p + offset + Vector3.up * yUp;

            if (!Physics.Raycast(origin, Vector3.down, out RaycastHit hit, yUp + 1f))
                return false;

            if (hit.collider != support)
                return false;

            if (Vector3.Dot(hit.normal.normalized, Vector3.up) < cosMaxTilt)
                return false;

            if (Mathf.Abs(hit.point.y - p.y) > 0.05f)
                return false;
        }

        var hits = Physics.OverlapSphere(p + Vector3.up * 0.02f, R);
        foreach (var h in hits)
        {
            if (h == support) continue;
            if (h.isTrigger) continue;
            if (h.bounds.max.y > p.y - 0.02f)
                return false;
        }

        return true;
    }

    static Vector3 ComputeCentroid(List<Vector3> pts)
    {
        Vector3 sum = Vector3.zero;
        foreach (var p in pts) sum += p;
        return sum / Mathf.Max(1, pts.Count);
    }

    static List<List<Vector3>> ClusterPoints(List<Vector3> pts, float eps, int minPts)
    {
        var clusters = new List<List<Vector3>>();
        var visited = new HashSet<int>();

        for (int i = 0; i < pts.Count; i++)
        {
            if (visited.Contains(i)) continue;

            var cluster = new List<Vector3> { pts[i] };
            visited.Add(i);

            bool grown = true;
            while (grown)
            {
                grown = false;
                for (int j = 0; j < pts.Count; j++)
                {
                    if (visited.Contains(j)) continue;
                    if (cluster.Any(p => Vector3.Distance(p, pts[j]) <= eps))
                    {
                        visited.Add(j);
                        cluster.Add(pts[j]);
                        grown = true;
                    }
                }
            }

            if (cluster.Count >= minPts)
                clusters.Add(cluster);
        }

        return clusters;
    }

    void OnDrawGizmos()
    {
        if (!drawGizmos || results == null) return;

        Gizmos.color = Color.green;
        foreach (var r in results)
            foreach (var p in r.points.Take(250))
                Gizmos.DrawSphere(p, 0.01f);

        Gizmos.color = Color.cyan;
        foreach (var r in results)
            Gizmos.DrawSphere(r.centroid, 0.035f);
    }
}