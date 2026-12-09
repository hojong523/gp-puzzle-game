using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using UnityEngine;
using NativeWebSocket;

public class PlacementWebSocketClient : MonoBehaviour
{
    [Header("References")]
    public StablePlacementFinder placementFinder;

    [Header("Scene Context")]
    [Tooltip("When assigned, the submitted JSON is built by SceneContextCollector (SpatialContext + ObjectSemantic[] + Region[]). When empty, the legacy StablePlacementFinder summary is sent.")]
    public SceneContextCollector sceneContextCollector;

    [Header("UI Panel")]
    public PlacementRecommendationPanel recommendationPanel;

    [Header("Server")]
    public string serverUrl = "ws://127.0.0.1:8000/ws/placement";

    [Header("Scene Meta")]
    public string sceneId = "LLMDemo_Final";
    public string spatialContext = "Dining";
    public string activityContext = "Eating Meal";

    [Header("Target Object")]
    public string targetObjectName = "CoffeeCup_01";
    public string targetTemperature = "Hot";
    public bool targetContainsLiquid = true;

    [Header("Debug")]
    public bool verboseLog = true;
    public int rawLogMaxChars = 1200;

    [Header("Region Visualization")]
    public bool enableRegionVisualization = true;
    public bool showSamplePoints = false;
    [Range(0, 80)] public int maxSamplePointsPerRegion = 25;
    public float markerDiameter = 0.12f;
    public float markerThickness = 0.008f;
    public float markerYOffset = 0.01f;
    public float labelYOffset = 0.045f;
    public float samplePointSphereSize = 0.012f;
    public int highlightTopCount = 2;

    [Header("Label Control")]
    public bool showLabelsOnlyForImportantRegions = true;
    public bool showScoreOnLabel = true;
    public float labelCharacterSize = 0.012f;
    public int labelFontSize = 32;

    [Header("Region Colors")]
    public Color top1Color = new Color(0.15f, 0.85f, 0.25f, 0.95f);
    public Color top2Color = new Color(1.00f, 0.85f, 0.15f, 0.95f);
    public Color riskyColor = new Color(1.00f, 0.55f, 0.10f, 0.95f);
    public Color forbiddenColor = new Color(0.95f, 0.20f, 0.20f, 0.95f);
    public Color neutralColor = new Color(0.65f, 0.65f, 0.65f, 0.90f);
    public Color textColor = Color.white;

    [Header("UI")]
    public StageUIManager stageUIManager;
    [Tooltip("The waiting status stays at least this long after Submit, even when the result arrives instantly (judgment cache).")]
    public float minWaitingStatusSeconds = 1f;
    [Tooltip("If no AI result arrives within this time after Submit, the submit is cancelled with a message (0 = no limit).")]
    public float responseTimeoutSeconds = 25f;

    [Header("Measurement")]
    [Tooltip("Record submit -> cup descent latency and drag frame rate to latency_results.csv (LatencyRecorder).")]
    public bool recordLatency = true;

    [Header("Cup Animation")]
    public CupPlacementAnimator cupAnimator;

    [Header("Goal Verification")]
    public TargetZoneGoalChecker targetZoneChecker;

    public event Action<FinalRankingPayload> OnFinalRankingReceived;

    public FinalRankingPayload LatestFinalRankingPayload { get; private set; }

    private WebSocket websocket;
    private Transform regionVisualRoot;

    private readonly Dictionary<string, RegionVisual> regionVisualMap = new Dictionary<string, RegionVisual>();
    private readonly Dictionary<string, SafetyResultItem> latestSafetyMap = new Dictionary<string, SafetyResultItem>();
    private readonly HashSet<string> forbiddenRegionIds = new HashSet<string>();

    // 제출 후 서버 평가 결과를 기다리는 중인지 여부 (연결 끊김 시 입력 잠금 해제용)
    private bool awaitingEvaluation = false;
    private float submitTime;

    [Serializable]
    public class SceneMeta
    {
        public string scene_id;
        public string spatial_context;
        public string activity_context;
        public float timestamp;
    }

    [Serializable]
    public class Vector3Dto
    {
        public float x;
        public float y;
        public float z;
    }

    [Serializable]
    public class StageEvaluationResult
    {
        public string status;
        public string selectedRegionId;
        public Vector3Dto targetPlacementPos;
        public bool isTargetReached;
        public StageMetrics metrics;
        public float totalScore;
        public int stars;
        public string reasoning;
        public AiJudgment[] aiJudgments;     // per-object AI judgments for the result screen (object-judgment mode)
        public string edgeSensitivity;       // cup's edge sensitivity: low / medium / high (empty in distance-only mode)
        public LatencyRecorder.ServerTiming timing;   // server processing time, for latency measurement only
        public bool noSafePlacement;         // safety-first: no allowed candidate -> the cup is not placed
        public ScoreItem[] scoreBreakdown;   // additive scoring: points per item (empty for other scoring modes)
        public Overlay overlay;              // what 'AI 판단 보기' draws on the table (AiJudgmentOverlay)
    }

    // Server rules applied to the AI judgments, for drawing on the table. Coordinates are the Representative Points
    // Unity sent (no new coordinates).
    [Serializable]
    public class Overlay
    {
        public float policyDistance;         // policy distance D (m); 0 when the policy filter is off
        public OverlayObject[] objects;
        public OverlayCandidate[] candidates;
    }

    [Serializable]
    public class OverlayObject
    {
        public string objectName;            // scene object name, e.g. Laptop_01(Clone)
        public bool policy;                  // liquid-exposure policy object: no cup within policyDistance
        public float clearance;              // distance the AI wants from the cup (m)
        public float workDepth;              // free space in front of the object (m, object's own -Z)
        public float workSide;               // extra width on each side of the work area (m)
    }

    [Serializable]
    public class OverlayCandidate
    {
        public string regionId;
        public float x, y, z;                // Representative Point
        public float total;                  // 0~100
        public string tier;                  // ALLOWED / RISKY / FORBIDDEN (empty without the policy filter)
        public bool selected;
    }

    [Serializable]
    public class ScoreItem
    {
        public string key;      // proximity / distance / work / edge / context
        public string label;    // Korean label for the result screen
        public float points;
        public float max;
    }

    [Serializable]
    public class AiJudgment
    {
        public string displayName;
        public string risk;                 // low / medium / high
        public string requiredClearance;    // none / small / medium / large
        public float clearanceMeters;
        public string hazardType;           // Korean label of the hazard kind (empty in distance-only mode)
        public string workArea;             // none / small / large: space kept free in front of the object (empty in distance-only mode)
        public string relation;             // none / nearby: used together with the cup in this context (affordance variant only)
        public string contextFit;           // attract_close / attract_reach / neutral / avoid (context-score variant only)
        public string contextBasis;         // the LLM's one-sentence reason for contextFit (empty when context is not judged)
    }

    [Serializable]
    public class StageMetrics
    {
        public float centerProximityScore;
        public float obstacleSafetyScore;
    }

    [Serializable]
    public class TargetObject
    {
        public string object_name;
        public string temperature;
        public bool contains_liquid;
    }

    [Serializable]
    public class PhysicalProperties
    {
        public bool isFlat;
        public bool isDeformable;
    }

    [Serializable]
    public class DistanceItem
    {
        public string objectName;
        public float distance;
    }

    [Serializable]
    public class RegionPayload
    {
        public string regionId;
        public string supportType;
        public PhysicalProperties physicalProperties;
        public DistanceItem[] distancesToObjects;
    }

    [Serializable]
    public class ScenePayload
    {
        public SceneMeta meta;
        public TargetObject target_object;
        public RegionPayload[] regions;
    }

    [Serializable]
    public class SceneUpdateMessage
    {
        public string type;
        public ScenePayload payload;
    }

    [Serializable]
    public class ProgressPayload
    {
        public string stage;
        public string message;
    }

    [Serializable]
    public class ProgressMessage
    {
        public string type;
        public ProgressPayload payload;
    }

    [Serializable]
    public class SafetyResultItem
    {
        public string region_id;
        public string safety_affordance;
        public string triggered_hazard_type;
        public int safety_score;
        public string reason;
    }

    [Serializable]
    public class PartialSafetyPayload
    {
        public string stage;
        public SafetyResultItem[] results;
    }

    [Serializable]
    public class PartialSafetyMessage
    {
        public string type;
        public PartialSafetyPayload payload;
    }

    [Serializable]
    public class RankingItem
    {
        public string region_id;
        public string support_type;
        public string safety_affordance;
        public int safety_score;
        public string contextual_affordance;
        public float context_score;
        public float final_score;
        public string reason;
    }

    [Serializable]
    public class DebugTraceSummary
    {
        public int count;
        public bool included_in_ws_payload;
        public int ws_trace_max;
    }

    [Serializable]
    public class FinalRankingPayload
    {
        public string type;
        public string scene_id;
        public string target_object;
        public RankingItem top_recommendation;
        public RankingItem[] all_rankings;
        public DebugTraceSummary debug_trace_summary;
    }

    [Serializable]
    public class FinalRankingMessage
    {
        public string type;
        public FinalRankingPayload payload;
    }

    private class RegionVisual
    {
        public string regionId;
        public Vector3 centroid;
        public GameObject root;
        public Renderer markerRenderer;
        public TextMesh label;
        public List<Renderer> pointRenderers = new List<Renderer>();
        public bool labelVisible;
    }

    private async void Start()
    {
        Debug.Log("[UNITY_VIZ_BOOT] PlacementWebSocketClient loaded");
        EnsureVisualRoot();

        if (recommendationPanel != null)
        {
            recommendationPanel.ClearPanel();
            recommendationPanel.SetConnectionState(false, "(connecting...)");
        }

        await Connect();
    }

    private async void OnDestroy()
    {
        if (websocket != null)
            await websocket.Close();
    }

    private void Update()
    {
#if !UNITY_WEBGL || UNITY_EDITOR
        websocket?.DispatchMessageQueue();
#endif
        BillboardLabels();
        LatencyRecorder.Enabled = recordLatency;
        LatencyRecorder.SampleFrame(Time.unscaledDeltaTime);

        // Safety net for demos: never wait forever for the AI.
        if (awaitingEvaluation && responseTimeoutSeconds > 0f && Time.unscaledTime - submitTime > responseTimeoutSeconds)
            AbortSubmit("AI 응답이 너무 오래 걸려 제출을 취소했습니다.\n서버 창의 오류 메시지를 확인한 뒤 다시 제출해 주세요.");
    }

    // AI judgments of the most recent result (shown by 'AI 판단 보기' on the result popup).
    public AiJudgment[] LastAiJudgments { get; private set; } = new AiJudgment[0];
    public string LastEdgeSensitivity { get; private set; } = "";
    public ScoreItem[] LastScoreBreakdown { get; private set; } = new ScoreItem[0];
    public bool LastNoSafePlacement { get; private set; }   // the last result placed no cup (no safe spot)
    public Overlay LastOverlay { get; private set; }         // drawn on the table by 'AI 판단 보기' (may be empty)

    private async System.Threading.Tasks.Task Connect()
    {
        websocket = new WebSocket(serverUrl);

        websocket.OnOpen += () =>
        {
            Log("[WS] Connected -> " + serverUrl);
            if (recommendationPanel != null)
                recommendationPanel.SetConnectionState(true, $"({serverUrl})");
        };

        websocket.OnError += (e) =>
        {
            Log("[WS] Error -> " + e);
            if (recommendationPanel != null)
                recommendationPanel.SetConnectionState(false, $"(Error: {e})");
        };

        websocket.OnClose += (e) =>
        {
            Log("[WS] Closed");
            if (recommendationPanel != null)
                recommendationPanel.SetConnectionState(false, "(closed)");

            if (awaitingEvaluation)
                AbortSubmit("서버 연결이 끊어져 평가 결과를 받지 못했습니다.\n백엔드 서버 실행 상태를 확인한 뒤 다시 시도해 주세요.");
        };

        websocket.OnMessage += (bytes) =>
        {
            string raw = Encoding.UTF8.GetString(bytes);

            if (raw.Length > rawLogMaxChars)
                Log("[WS] Received raw: " + raw.Substring(0, rawLogMaxChars) + $" ...<truncated, total {raw.Length} chars>");
            else
                Log("[WS] Received raw: " + raw);

            HandleIncomingMessage(raw);
        };

        await websocket.Connect();
    }

    [ContextMenu("Send Current Scene")]
    public async void SendCurrentScene()
    {
        InventoryManager inventory = FindFirstObjectByType<InventoryManager>();
        LatencyRecorder.MarkSubmit(inventory != null ? inventory.CurrentStageNumber.ToString() : "");

        if (placementFinder == null)
        {
            Log("[UNITY] placementFinder is null.");
            AbortSubmit("공간 분석 모듈이 연결되어 있지 않아 제출할 수 없습니다.");
            return;
        }

        if (websocket == null || websocket.State != WebSocketState.Open)
        {
            Log("[UNITY] WebSocket is not connected.");
            AbortSubmit("서버에 연결되어 있지 않습니다.\n백엔드 서버 실행 상태를 확인한 뒤 다시 시도해 주세요.");
            return;
        }

        if (cupAnimator != null)
        {
            cupAnimator.ResetCup();
        }

        LatestFinalRankingPayload = null;
        latestSafetyMap.Clear();
        forbiddenRegionIds.Clear();

        placementFinder.RunStep2();

        // 유효 지지면(Region)이 하나도 없으면 서버로 전송하지 않고 제출을 중단한다.
        if (placementFinder.results == null || placementFinder.results.Count == 0)
        {
            Log("[UNITY] No valid support region. Submit aborted.");
            AbortSubmit("컵을 놓을 수 있는 지지면이 없습니다.\n장애물 배치를 조정한 뒤 다시 제출해 주세요.");
            return;
        }

        if (enableRegionVisualization)
        {
            RebuildRegionVisuals();
            ResetRegionVisualsToNeutral();
        }

        // StablePlacementFinder에서 완성된 Summary JSON 직접 추출
        string json = BuildSceneJson();

        Log("[UNITY] Sending Stage JSON to Python ->\n" + json);
        awaitingEvaluation = true;
        submitTime = Time.unscaledTime;
        await websocket.SendText(json);
        LatencyRecorder.MarkSent();
    }

    // Scene JSON for submission: SceneContextCollector payload when assigned, otherwise the legacy region summary.
    private string BuildSceneJson()
    {
        if (sceneContextCollector != null)
        {
            string collected = sceneContextCollector.BuildScenePayloadJson(true);
            if (!string.IsNullOrEmpty(collected))
                return collected;

            Log("[UNITY] SceneContextCollector returned no payload. Falling back to the legacy summary.");
        }

        return JsonUtility.ToJson(placementFinder.BuildLlmSummary(), true);
    }

    // 제출을 진행할 수 없을 때 안내 팝업을 띄우고 입력 잠금을 해제한다.
    private void AbortSubmit(string message)
    {
        awaitingEvaluation = false;
        LatencyRecorder.Cancel();
        Log("[UNITY] Submit aborted -> " + message);

        if (stageUIManager != null)
            stageUIManager.ShowSubmitFailedPopup(message);
    }

    private static bool IsFailStatus(string rawJson)
    {
        return Regex.IsMatch(rawJson, "\"status\"\\s*:\\s*\"fail\"");
    }

    private static string ExtractJsonStringField(string rawJson, string key)
    {
        Match m = Regex.Match(rawJson, "\"" + key + "\"\\s*:\\s*\"([^\"]*)\"");
        return m.Success ? m.Groups[1].Value : "";
    }

    private ScenePayload BuildScenePayload()
    {
        var regions = new List<RegionPayload>();

        foreach (var rr in placementFinder.results)
        {
            string supportName = rr.supportCollider != null ? rr.supportCollider.gameObject.name : rr.supportId;
            string supportType = InferSupportType(supportName);

            var distances = rr.distancesToObjects
                .Select(d => new DistanceItem
                {
                    objectName = d.objectName,
                    distance = d.distance
                })
                .ToArray();

            regions.Add(new RegionPayload
            {
                regionId = rr.supportId,
                supportType = supportType,
                physicalProperties = new PhysicalProperties
                {
                    isFlat = true,
                    isDeformable = supportType.Equals("Cushion", StringComparison.OrdinalIgnoreCase)
                },
                distancesToObjects = distances
            });
        }

        return new ScenePayload
        {
            meta = new SceneMeta
            {
                scene_id = sceneId,
                spatial_context = spatialContext,
                activity_context = activityContext,
                timestamp = Time.time
            },
            target_object = new TargetObject
            {
                object_name = targetObjectName,
                temperature = targetTemperature,
                contains_liquid = targetContainsLiquid
            },
            regions = regions.ToArray()
        };
    }

    private string InferSupportType(string supportName)
    {
        string n = (supportName ?? "").ToLowerInvariant();

        if (n.Contains("table") || n.Contains("desk")) return "Table";
        if (n.Contains("plate")) return "Plate";
        if (n.Contains("laptop")) return "Laptop";
        if (n.Contains("book")) return "Book";
        if (n.Contains("cushion")) return "Cushion";
        if (n.Contains("folder")) return "Folder";
        return supportName ?? "Unknown";
    }

    private string ExtractTopLevelType(string rawJson)
    {
        if (string.IsNullOrWhiteSpace(rawJson))
            return "";

        Match m = Regex.Match(rawJson, "\"type\"\\s*:\\s*\"([^\"]+)\"");
        if (m.Success && m.Groups.Count > 1)
            return m.Groups[1].Value;

        return "";
    }

    private void HandleIncomingMessage(string rawJson)
    {
        if (string.IsNullOrWhiteSpace(rawJson))
        {
            Log("[UNITY] Received empty WebSocket message.");
            return;
        }

        // 서버가 평가를 수행하지 못한 경우 (예: 유효 지지면 없음, 잘못된 요청)
        if (IsFailStatus(rawJson))
        {
            string reason = ExtractJsonStringField(rawJson, "reason");
            AbortSubmit("서버가 평가를 수행하지 못했습니다." + (string.IsNullOrEmpty(reason) ? "" : $" ({reason})") + "\n배치를 확인한 뒤 다시 제출해 주세요.");
            return;
        }

        if (rawJson.Contains("isTargetReached"))
        {
            if (!awaitingEvaluation)
            {
                Log("[UNITY] Ignored a late AI result (the submit was already cancelled).");
                return;
            }
            awaitingEvaluation = false;
            LatencyRecorder.MarkResponse(ParseTiming(rawJson));

            // Keep the waiting status for at least minWaitingStatusSeconds before placing the cup.
            float remaining = minWaitingStatusSeconds - (Time.unscaledTime - submitTime);
            if (remaining > 0f)
                StartCoroutine(HandleEvaluationAfterDelay(rawJson, remaining));
            else
                HandleEvaluation(rawJson);

            return;
        }

        HandleOtherMessage(rawJson);
    }

    private static LatencyRecorder.ServerTiming ParseTiming(string rawJson)
    {
        try
        {
            return JsonUtility.FromJson<StageEvaluationResult>(rawJson).timing;
        }
        catch (Exception)
        {
            return null;
        }
    }

    private IEnumerator HandleEvaluationAfterDelay(string rawJson, float delay)
    {
        yield return new WaitForSecondsRealtime(delay);
        HandleEvaluation(rawJson);
    }

    private void HandleEvaluation(string rawJson)
    {
        // AI evaluation received: hide the waiting status while the cup is placed.
        if (stageUIManager != null)
            stageUIManager.HideStatus();

        try
        {
            StageEvaluationResult eval = JsonUtility.FromJson<StageEvaluationResult>(rawJson);
            LastAiJudgments = eval.aiJudgments ?? new AiJudgment[0];
            LastEdgeSensitivity = eval.edgeSensitivity ?? "";
            LastScoreBreakdown = eval.scoreBreakdown ?? new ScoreItem[0];
            LastNoSafePlacement = eval.noSafePlacement;
            LastOverlay = eval.overlay;
            Log($"<color=cyan>[Stage Result]</color> Clear: {eval.isTargetReached} | Stars: {eval.stars} | Score: {eval.totalScore}");

            // 안전 우선: 허용 후보가 없으면 좌표가 주입되지 않는다 -> 컵을 놓지 않고 결과만 보여 준다
            if (eval.noSafePlacement)
            {
                LatencyRecorder.Cancel();
                Log("[Game Loop] 안전한 자리가 없어 컵을 배치하지 않습니다.");
                if (stageUIManager != null)
                    stageUIManager.ShowResultPopup(false, 0, 0f, true, eval.reasoning);
                return;
            }

            if (regionVisualMap.TryGetValue(eval.selectedRegionId, out var visual))
            {
                Color resultColor = eval.isTargetReached ? top1Color : forbiddenColor;
                string label = eval.isTargetReached ? $"★ x {eval.stars}\n{eval.totalScore:F1}" : $"FAIL\n{eval.totalScore:F1}";
                SetRegionVisualStyle(visual, resultColor, label, true);
            }

            // 서버에서 반환받은 최종 좌표로 부드러운 컵 배치 실행
            if (cupAnimator != null && eval.targetPlacementPos != null)
            {
                Vector3 targetWorldPos = new Vector3(eval.targetPlacementPos.x, eval.targetPlacementPos.y, eval.targetPlacementPos.z);
                LatencyRecorder.MarkDescentStart();
                cupAnimator.AnimatePlacement(targetWorldPos, (isStable) =>
                {
                    Log($"[Game Loop] 컵 물리 안착 확인 완료. (Stable: {isStable})");

                    // 1. 유니티 로컬 TargetZone 내부 진입 여부 판정
                    bool isInsideZone = targetZoneChecker != null && targetZoneChecker.CheckCupInside();

                    // 2. 서버 판정(isTargetReached)과 유니티 구역 안착을 모두 만족해야 최종 클리어
                    bool isClear = eval.isTargetReached && isInsideZone;

                    Log($"[Game Loop] 최종 판정 -> TargetZone 내부: {isInsideZone} | 서버 도달: {eval.isTargetReached} | 최종 성공: {isClear}");

                    // 3. 결과 UI 팝업 출력
                    if (stageUIManager != null)
                    {
                        stageUIManager.ShowResultPopup(isClear, eval.stars, eval.totalScore, isStable, eval.reasoning);
                    }
                });
            }
        }
        catch (Exception ex)
        {
            Log($"[WS Parse Error] {ex.Message}");
            AbortSubmit("서버 응답을 해석하지 못했습니다. 다시 시도해 주세요.");
        }
    }

    private void HandleOtherMessage(string rawJson)
    {
        string msgType = ExtractTopLevelType(rawJson);
        Log($"[UNITY] Parsed top-level message type = {msgType}");

        switch (msgType)
        {
            case "progress":
                {
                    ProgressMessage msg = JsonUtility.FromJson<ProgressMessage>(rawJson);
                    string stage = msg != null && msg.payload != null ? msg.payload.stage : "";
                    string message = msg != null && msg.payload != null ? msg.payload.message : "";

                    Log($"[UNITY] Progress update <- stage={stage}, message={message}");
                    if (awaitingEvaluation && stageUIManager != null)
                        stageUIManager.ShowJudgmentProgress(stage);     // 대기 문구: 세 판단의 진행
                    if (recommendationPanel != null)
                        recommendationPanel.ShowProgress(stage, message);
                    break;
                }

            case "partial_result":
                {
                    PartialSafetyMessage msg = JsonUtility.FromJson<PartialSafetyMessage>(rawJson);
                    int count = (msg != null && msg.payload != null && msg.payload.results != null) ? msg.payload.results.Length : 0;

                    Log($"[UNITY] Partial safety result <- count={count}");

                    if (msg != null && msg.payload != null && msg.payload.results != null)
                    {
                        foreach (var item in msg.payload.results)
                        {
                            latestSafetyMap[item.region_id] = item;
                            if (item.safety_affordance == "Forbidden")
                                forbiddenRegionIds.Add(item.region_id);
                        }
                    }

                    ApplySafetyVisualization();

                    if (recommendationPanel != null && msg != null && msg.payload != null)
                        recommendationPanel.ShowSafetySummary(msg.payload.results);
                    break;
                }

            case "final_ranking":
                {
                    FinalRankingMessage msg = JsonUtility.FromJson<FinalRankingMessage>(rawJson);

                    if (msg != null && msg.payload != null)
                        LatestFinalRankingPayload = msg.payload;

                    if (msg != null && msg.payload != null && msg.payload.all_rankings != null)
                    {
                        ApplyRankingVisualization(msg.payload.all_rankings);
                    }

                    if (recommendationPanel != null && msg != null)
                        recommendationPanel.ShowTopRecommendation(msg.payload);

                    if (msg != null && msg.payload != null)
                        OnFinalRankingReceived?.Invoke(msg.payload);

                    break;
                }

            case "error":
                {
                    Log("[UNITY] Backend returned an error message:\n" + rawJson);
                    if (recommendationPanel != null)
                        recommendationPanel.AppendLog("Backend error received");
                    break;
                }

            default:
                {
                    Log("[UNITY] Unknown message type. Raw message:");
                    if (rawJson.Length > rawLogMaxChars)
                        Log(rawJson.Substring(0, rawLogMaxChars) + $" ...<truncated, total {rawJson.Length} chars>");
                    else
                        Log(rawJson);
                    break;
                }
        }
    }

    private void EnsureVisualRoot()
    {
        if (regionVisualRoot != null) return;

        Transform existing = transform.Find("RegionVisualRoot");
        if (existing != null)
        {
            regionVisualRoot = existing;
            return;
        }

        GameObject root = new GameObject("RegionVisualRoot");
        root.transform.SetParent(transform, false);
        regionVisualRoot = root.transform;
    }

    private void ClearRegionVisuals()
    {
        EnsureVisualRoot();

        for (int i = regionVisualRoot.childCount - 1; i >= 0; i--)
            Destroy(regionVisualRoot.GetChild(i).gameObject);

        regionVisualMap.Clear();
    }

    private void RebuildRegionVisuals()
    {
        if (!enableRegionVisualization || placementFinder == null)
            return;

        EnsureVisualRoot();
        ClearRegionVisuals();

        foreach (var rr in placementFinder.results)
        {
            RegionVisual visual = CreateRegionVisual(rr);
            regionVisualMap[rr.supportId] = visual;
        }
    }

    private RegionVisual CreateRegionVisual(StablePlacementFinder.RegionResult rr)
    {
        RegionVisual visual = new RegionVisual
        {
            regionId = rr.supportId,
            centroid = rr.centroid
        };

        GameObject root = new GameObject(rr.supportId + "_Visual");
        root.transform.SetParent(regionVisualRoot, false);
        visual.root = root;

        GameObject marker = GameObject.CreatePrimitive(PrimitiveType.Cylinder);
        marker.name = "Marker";
        marker.transform.SetParent(root.transform, false);
        marker.transform.position = rr.centroid + Vector3.up * markerYOffset;
        marker.transform.localScale = new Vector3(markerDiameter * 0.5f, markerThickness * 0.5f, markerDiameter * 0.5f);

        Collider markerCol = marker.GetComponent<Collider>();
        if (markerCol != null) Destroy(markerCol);

        visual.markerRenderer = marker.GetComponent<Renderer>();

        GameObject labelGo = new GameObject("Label");
        labelGo.transform.SetParent(root.transform, false);
        labelGo.transform.position = rr.centroid + Vector3.up * labelYOffset;

        TextMesh tm = labelGo.AddComponent<TextMesh>();
        tm.text = "";
        tm.characterSize = labelCharacterSize;
        tm.fontSize = labelFontSize;
        tm.anchor = TextAnchor.MiddleCenter;
        tm.alignment = TextAlignment.Center;
        tm.color = textColor;

        MeshRenderer labelRenderer = labelGo.GetComponent<MeshRenderer>();
        if (labelRenderer != null)
        {
            labelRenderer.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
            labelRenderer.receiveShadows = false;
        }

        visual.label = tm;
        visual.labelVisible = false;
        labelGo.SetActive(false);

        if (showSamplePoints && rr.points != null && rr.points.Count > 0)
        {
            int count = Mathf.Min(maxSamplePointsPerRegion, rr.points.Count);
            for (int i = 0; i < count; i++)
            {
                GameObject p = GameObject.CreatePrimitive(PrimitiveType.Sphere);
                p.name = "Pt_" + i;
                p.transform.SetParent(root.transform, false);
                p.transform.position = rr.points[i] + Vector3.up * 0.005f;
                p.transform.localScale = Vector3.one * samplePointSphereSize;

                Collider c = p.GetComponent<Collider>();
                if (c != null) Destroy(c);

                Renderer r = p.GetComponent<Renderer>();
                if (r != null) visual.pointRenderers.Add(r);
            }
        }

        SetRegionVisualStyle(visual, neutralColor, "", false);
        return visual;
    }

    private void ResetRegionVisualsToNeutral()
    {
        foreach (var kv in regionVisualMap)
            SetRegionVisualStyle(kv.Value, neutralColor, "", false);
    }

    private void ApplySafetyVisualization()
    {
        foreach (var kv in regionVisualMap)
        {
            string regionId = kv.Key;
            RegionVisual visual = kv.Value;

            if (!latestSafetyMap.TryGetValue(regionId, out var safety))
            {
                SetRegionVisualStyle(visual, neutralColor, "", false);
                continue;
            }

            if (safety.safety_affordance == "Forbidden")
            {
                SetRegionVisualStyle(visual, forbiddenColor, "X", true);
            }
            else if (safety.safety_affordance == "Risky")
            {
                SetRegionVisualStyle(visual, riskyColor, "!", true);
            }
            else
            {
                SetRegionVisualStyle(
                    visual,
                    neutralColor,
                    showLabelsOnlyForImportantRegions ? "" : regionId,
                    !showLabelsOnlyForImportantRegions
                );
            }
        }
    }

    private void ApplyRankingVisualization(RankingItem[] rankings)
    {
        foreach (var kv in regionVisualMap)
        {
            string regionId = kv.Key;
            RegionVisual visual = kv.Value;

            if (forbiddenRegionIds.Contains(regionId))
            {
                SetRegionVisualStyle(visual, forbiddenColor, "X", true);
            }
            else if (latestSafetyMap.TryGetValue(regionId, out var safety) && safety.safety_affordance == "Risky")
            {
                SetRegionVisualStyle(visual, riskyColor, "!", true);
            }
            else
            {
                SetRegionVisualStyle(visual, neutralColor, "", false);
            }
        }

        if (rankings == null) return;

        int count = Mathf.Min(highlightTopCount, rankings.Length);

        for (int i = 0; i < rankings.Length; i++)
        {
            var item = rankings[i];
            if (!regionVisualMap.TryGetValue(item.region_id, out var visual))
                continue;

            if (forbiddenRegionIds.Contains(item.region_id))
                continue;

            if (i == 0)
            {
                string text = showScoreOnLabel
                    ? $"TOP1\n{item.final_score:F1}"
                    : "TOP1";
                SetRegionVisualStyle(visual, top1Color, text, true);
            }
            else if (i < count)
            {
                string text = showScoreOnLabel
                    ? $"TOP{i + 1}\n{item.final_score:F1}"
                    : $"TOP{i + 1}";
                SetRegionVisualStyle(visual, top2Color, text, true);
            }
            else
            {
                if (latestSafetyMap.TryGetValue(item.region_id, out var safety) && safety.safety_affordance == "Risky")
                {
                    SetRegionVisualStyle(visual, riskyColor, "!", true);
                }
                else
                {
                    SetRegionVisualStyle(visual, neutralColor, "", false);
                }
            }
        }
    }

    private void SetRegionVisualStyle(RegionVisual visual, Color color, string labelText, bool showLabel)
    {
        if (visual == null) return;

        if (visual.markerRenderer != null)
            ApplyColorToRenderer(visual.markerRenderer, color);

        foreach (var r in visual.pointRenderers)
        {
            if (r == null) continue;
            Color pointColor = color;
            pointColor.a = Mathf.Min(0.65f, color.a);
            ApplyColorToRenderer(r, pointColor);
        }

        if (visual.label != null)
        {
            visual.label.text = labelText;
            visual.label.color = textColor;
            visual.labelVisible = showLabel;
            visual.label.gameObject.SetActive(showLabel && !string.IsNullOrWhiteSpace(labelText));
        }
    }

    private void ApplyColorToRenderer(Renderer renderer, Color color)
    {
        if (renderer == null) return;

        Material mat = renderer.material;
        if (mat == null) return;

        if (mat.HasProperty("_Color"))
            mat.color = color;

        if (mat.HasProperty("_BaseColor"))
            mat.SetColor("_BaseColor", color);
    }

    private void BillboardLabels()
    {
        if (regionVisualMap.Count == 0) return;

        Camera cam = Camera.main;
        if (cam == null) return;

        foreach (var kv in regionVisualMap)
        {
            RegionVisual rv = kv.Value;
            if (rv == null || rv.label == null || !rv.labelVisible) continue;

            Transform t = rv.label.transform;
            Vector3 dir = t.position - cam.transform.position;
            if (dir.sqrMagnitude > 0.0001f)
                t.rotation = Quaternion.LookRotation(dir.normalized, Vector3.up);
        }
    }

    private void Log(string msg)
    {
        if (verboseLog)
            Debug.Log(msg);
    }

    public bool HasLatestRecommendation()
    {
        return LatestFinalRankingPayload != null
               && LatestFinalRankingPayload.top_recommendation != null
               && !string.IsNullOrEmpty(LatestFinalRankingPayload.top_recommendation.region_id);
    }

    public bool TryGetLatestTopRecommendation(out RankingItem topRecommendation)
    {
        topRecommendation = null;

        if (!HasLatestRecommendation())
            return false;

        topRecommendation = LatestFinalRankingPayload.top_recommendation;
        return true;
    }

    public bool TryGetRegionPlacementPoint(string regionId, out Vector3 center, out float surfaceY)
    {
        center = Vector3.zero;
        surfaceY = 0f;

        if (placementFinder == null || placementFinder.results == null)
            return false;

        foreach (var rr in placementFinder.results)
        {
            if (rr.supportId != regionId)
                continue;

            center = rr.centroid;
            surfaceY = rr.centroid.y;

            if (rr.supportCollider != null)
            {
                center = new Vector3(rr.centroid.x, rr.supportCollider.bounds.center.y, rr.centroid.z);
                surfaceY = rr.supportCollider.bounds.max.y;
                return true;
            }

            GameObject supportObj = null;

            if (rr.supportCollider != null)
                supportObj = rr.supportCollider.gameObject;
            else
                supportObj = GameObject.Find(rr.supportId);

            if (supportObj != null)
            {
                Renderer r = supportObj.GetComponent<Renderer>();
                if (r == null)
                    r = supportObj.GetComponentInChildren<Renderer>();

                if (r != null)
                {
                    center = new Vector3(rr.centroid.x, r.bounds.center.y, rr.centroid.z);
                    surfaceY = r.bounds.max.y;
                    return true;
                }
            }

            return true;
        }

        return false;
    }

    public Vector3 GetRegionCentroidOrFallback(string regionId)
    {
        if (TryGetRegionPlacementPoint(regionId, out var center, out _))
            return center;

        return Vector3.zero;
    }


    public void ClearRecommendationView()
    {
        // 清空最近一次推荐缓存
        LatestFinalRankingPayload = null;

        // 清空安全结果缓存
        latestSafetyMap.Clear();
        forbiddenRegionIds.Clear();

        // 清掉场景中的区域可视化
        if (enableRegionVisualization)
        {
            ClearRegionVisuals();
        }

        // 清空UI面板
        if (recommendationPanel != null)
        {
            recommendationPanel.ClearPanel();
            recommendationPanel.SetConnectionState(true, $"({serverUrl})");
        }

        Log("[UNITY] Cleared previous recommendation UI and region markers.");
    }
}