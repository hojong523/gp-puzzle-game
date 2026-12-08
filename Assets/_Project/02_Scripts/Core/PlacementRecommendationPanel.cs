using TMPro;
using UnityEngine;
using UnityEngine.UI;

public class PlacementRecommendationPanel : MonoBehaviour
{
    [Header("Root")]
    public GameObject panelRoot;
    public Image panelBackground;

    [Header("Texts")]
    public TMP_Text titleText;
    public TMP_Text connectionText;
    public TMP_Text statusText;
    public TMP_Text targetObjectText;
    public TMP_Text topRegionText;
    public TMP_Text scoreText;
    public TMP_Text safetyText;
    public TMP_Text contextText;
    public TMP_Text reasonText;

    [Header("Behavior")]
    public bool showPanelOnStart = true;
    public bool useShortConnectionText = true;

    [Header("Colors")]
    public Color connectedColor = new Color(0.25f, 0.95f, 0.35f);
    public Color disconnectedColor = new Color(0.95f, 0.25f, 0.25f);
    public Color normalTextColor = Color.white;
    public Color goodColor = new Color(0.25f, 0.95f, 0.35f);
    public Color warningColor = new Color(1.0f, 0.7f, 0.2f);

    private void Start()
    {
        if (panelRoot != null)
            panelRoot.SetActive(showPanelOnStart);

        ClearPanel();
    }

    public void SetPanelVisible(bool visible)
    {
        if (panelRoot != null)
            panelRoot.SetActive(visible);
    }

    public void ClearPanel()
    {
        SetText(titleText, "Placement Recommendation", normalTextColor);
        SetText(connectionText, "WS: Not Connected", disconnectedColor);
        SetText(statusText, "Status: Idle", normalTextColor);
        SetText(targetObjectText, "Target: -", normalTextColor);
        SetText(topRegionText, "Top Region: -", normalTextColor);
        SetText(scoreText, "Score: -", normalTextColor);
        SetText(safetyText, "Safety: -", normalTextColor);
        SetText(contextText, "Context: -", normalTextColor);
        SetText(reasonText, "Reason: -", normalTextColor);
    }

    public void SetConnectionState(bool connected, string detail = "")
    {
        string text;
        if (useShortConnectionText)
        {
            text = connected ? "WS: Connected" : "WS: Disconnected";
        }
        else
        {
            text = connected
                ? $"WS: Connected {detail}"
                : $"WS: Disconnected {detail}";
        }

        SetText(connectionText, text, connected ? connectedColor : disconnectedColor);
    }

    public void ShowProgress(string stage, string message)
    {
        string t = $"Status: {stage} - {message}";
        SetText(statusText, t, normalTextColor);
    }

    public void ShowSafetySummary(PlacementWebSocketClient.SafetyResultItem[] results)
    {
        if (results == null || results.Length == 0)
            return;
    }

    public void ShowTopRecommendation(PlacementWebSocketClient.FinalRankingPayload payload)
    {
        if (payload == null || payload.top_recommendation == null)
        {
            SetText(statusText, "Status: Final ranking received, but top result is null", warningColor);
            return;
        }

        var top = payload.top_recommendation;

        SetText(statusText, "Status: Final recommendation ready", goodColor);
        SetText(targetObjectText, $"Target: {payload.target_object}", normalTextColor);
        SetText(topRegionText, $"Top Region: {top.region_id}", goodColor);
        SetText(scoreText, $"Score: {top.final_score:F2}", normalTextColor);
        SetText(safetyText, $"Safety: {top.safety_affordance} ({top.safety_score})", normalTextColor);
        SetText(contextText, $"Context: {top.contextual_affordance} ({top.context_score:F2})", normalTextColor);
        SetText(reasonText, $"Reason: {top.reason}", normalTextColor);
    }

    // 保留这个接口，避免别的脚本以后调用时报错
    public void AppendLog(string msg)
    {
        // Recent Logs 已移除，这里故意留空
    }

    private void SetText(TMP_Text textComp, string value, Color color)
    {
        if (textComp == null)
            return;

        textComp.text = value;
        textComp.color = color;
    }
}