using TMPro;
using UnityEngine;
using UnityEngine.UI;

public class PlacementRecommendationPanelAutoBuilder : MonoBehaviour
{
    [Header("Auto Build")]
    public bool buildOnStart = true;
    public bool autoLinkToPlacementClient = true;

    [Header("Canvas")]
    public string canvasName = "PlacementUICanvas";
    public int sortingOrder = 500;

    [Header("Panel")]
    public string panelName = "RecommendationPanel";
    public Vector2 panelSize = new Vector2(760f, 430f);
    public Vector2 panelAnchoredPosition = new Vector2(20f, -20f);
    public Color panelColor = new Color(0.08f, 0.08f, 0.08f, 0.74f);

    [Header("Layout")]
    public float paddingLeft = 20f;
    public float paddingRight = 20f;
    public float paddingTop = 18f;
    public float paddingBottom = 18f;
    public float spacing = 8f;

    [Header("Fonts")]
    public int titleFontSize = 28;
    public int normalFontSize = 20;
    public int smallFontSize = 18;
    public Color titleColor = Color.white;
    public Color textColor = Color.white;

    [Header("Blocks")]
    public float reasonPreferredHeight = 190f;

    private void Start()
    {
        if (buildOnStart)
            BuildPanel();
    }

    [ContextMenu("Build Recommendation Panel UI")]
    public void BuildPanel()
    {
        Canvas canvas = GetOrCreateCanvas();
        GameObject panelRoot = GetOrCreatePanelRoot(canvas.transform);

        PlacementRecommendationPanel panel = panelRoot.GetComponent<PlacementRecommendationPanel>();
        if (panel == null)
            panel = panelRoot.AddComponent<PlacementRecommendationPanel>();

        Image panelBg = panelRoot.GetComponent<Image>();
        if (panelBg == null)
            panelBg = panelRoot.AddComponent<Image>();
        panelBg.color = panelColor;

        VerticalLayoutGroup layout = panelRoot.GetComponent<VerticalLayoutGroup>();
        if (layout == null)
            layout = panelRoot.AddComponent<VerticalLayoutGroup>();

        layout.padding = new RectOffset(
            Mathf.RoundToInt(paddingLeft),
            Mathf.RoundToInt(paddingRight),
            Mathf.RoundToInt(paddingTop),
            Mathf.RoundToInt(paddingBottom)
        );
        layout.spacing = spacing;
        layout.childAlignment = TextAnchor.UpperLeft;
        layout.childControlWidth = true;
        layout.childControlHeight = false;
        layout.childForceExpandWidth = true;
        layout.childForceExpandHeight = false;

        ContentSizeFitter fitter = panelRoot.GetComponent<ContentSizeFitter>();
        if (fitter == null)
            fitter = panelRoot.AddComponent<ContentSizeFitter>();
        fitter.horizontalFit = ContentSizeFitter.FitMode.Unconstrained;
        fitter.verticalFit = ContentSizeFitter.FitMode.Unconstrained;

        ClearChildren(panelRoot.transform);

        TMP_Text titleText = CreateText(
            "TitleText",
            panelRoot.transform,
            "Placement Recommendation",
            titleFontSize,
            titleColor,
            FontStyles.Bold
        );

        AddSpacer(panelRoot.transform, 2f);

        TMP_Text connectionText = CreateText("ConnectionText", panelRoot.transform, "WS: Not Connected", smallFontSize, textColor);
        TMP_Text statusText = CreateText("StatusText", panelRoot.transform, "Status: Idle", smallFontSize, textColor);

        AddDivider(panelRoot.transform);

        TMP_Text targetObjectText = CreateText("TargetObjectText", panelRoot.transform, "Target: -", normalFontSize, textColor);
        TMP_Text topRegionText = CreateText("TopRegionText", panelRoot.transform, "Top Region: -", normalFontSize, textColor, FontStyles.Bold);
        TMP_Text scoreText = CreateText("ScoreText", panelRoot.transform, "Score: -", normalFontSize, textColor);
        TMP_Text safetyText = CreateText("SafetyText", panelRoot.transform, "Safety: -", normalFontSize, textColor);
        TMP_Text contextText = CreateText("ContextText", panelRoot.transform, "Context: -", normalFontSize, textColor);

        AddDivider(panelRoot.transform);

        CreateText("ReasonLabel", panelRoot.transform, "Reason", normalFontSize, textColor, FontStyles.Bold);
        TMP_Text reasonText = CreateText("ReasonText", panelRoot.transform, "Reason: -", smallFontSize, textColor);
        reasonText.enableWordWrapping = true;
        reasonText.overflowMode = TextOverflowModes.Overflow;
        SetPreferredHeight(reasonText.gameObject, reasonPreferredHeight);

        panel.panelRoot = panelRoot;
        panel.panelBackground = panelBg;
        panel.titleText = titleText;
        panel.connectionText = connectionText;
        panel.statusText = statusText;
        panel.targetObjectText = targetObjectText;
        panel.topRegionText = topRegionText;
        panel.scoreText = scoreText;
        panel.safetyText = safetyText;
        panel.contextText = contextText;
        panel.reasonText = reasonText;

        panel.showPanelOnStart = true;
        panel.useShortConnectionText = true;

        panel.ClearPanel();

        if (autoLinkToPlacementClient)
            TryAutoLinkToPlacementClient(panel);

        Debug.Log("[UI] Recommendation panel auto-built successfully.");
    }

    private Canvas GetOrCreateCanvas()
    {
        GameObject canvasGo = GameObject.Find(canvasName);
        if (canvasGo == null)
            canvasGo = new GameObject(canvasName);

        Canvas canvas = canvasGo.GetComponent<Canvas>();
        if (canvas == null)
            canvas = canvasGo.AddComponent<Canvas>();

        canvas.renderMode = RenderMode.ScreenSpaceOverlay;
        canvas.sortingOrder = sortingOrder;

        CanvasScaler scaler = canvasGo.GetComponent<CanvasScaler>();
        if (scaler == null)
            scaler = canvasGo.AddComponent<CanvasScaler>();

        scaler.uiScaleMode = CanvasScaler.ScaleMode.ScaleWithScreenSize;
        scaler.referenceResolution = new Vector2(1920, 1080);
        scaler.screenMatchMode = CanvasScaler.ScreenMatchMode.MatchWidthOrHeight;
        scaler.matchWidthOrHeight = 0.5f;

        GraphicRaycaster raycaster = canvasGo.GetComponent<GraphicRaycaster>();
        if (raycaster == null)
            canvasGo.AddComponent<GraphicRaycaster>();

        return canvas;
    }

    private GameObject GetOrCreatePanelRoot(Transform canvasTransform)
    {
        Transform existing = canvasTransform.Find(panelName);
        GameObject panelGo;

        if (existing != null)
        {
            panelGo = existing.gameObject;
        }
        else
        {
            panelGo = new GameObject(panelName);
            panelGo.transform.SetParent(canvasTransform, false);
        }

        RectTransform rt = panelGo.GetComponent<RectTransform>();
        if (rt == null)
            rt = panelGo.AddComponent<RectTransform>();

        rt.anchorMin = new Vector2(0f, 1f);
        rt.anchorMax = new Vector2(0f, 1f);
        rt.pivot = new Vector2(0f, 1f);
        rt.sizeDelta = panelSize;
        rt.anchoredPosition = panelAnchoredPosition;

        return panelGo;
    }

    private TMP_Text CreateText(
        string name,
        Transform parent,
        string text,
        int fontSize,
        Color color,
        FontStyles fontStyle = FontStyles.Normal)
    {
        GameObject go = new GameObject(name);
        go.transform.SetParent(parent, false);

        RectTransform rt = go.AddComponent<RectTransform>();
        rt.sizeDelta = new Vector2(0f, 28f);

        TextMeshProUGUI tmp = go.AddComponent<TextMeshProUGUI>();
        tmp.text = text;
        tmp.fontSize = fontSize;
        tmp.color = color;
        tmp.fontStyle = fontStyle;
        tmp.alignment = TextAlignmentOptions.TopLeft;
        tmp.enableWordWrapping = false;
        tmp.overflowMode = TextOverflowModes.Overflow;
        tmp.raycastTarget = false;

        return tmp;
    }

    private void AddDivider(Transform parent)
    {
        GameObject divider = new GameObject("Divider");
        divider.transform.SetParent(parent, false);

        divider.AddComponent<RectTransform>().sizeDelta = new Vector2(0f, 2f);

        Image img = divider.AddComponent<Image>();
        img.color = new Color(1f, 1f, 1f, 0.18f);

        LayoutElement le = divider.AddComponent<LayoutElement>();
        le.preferredHeight = 2f;
    }

    private void AddSpacer(Transform parent, float height)
    {
        GameObject spacer = new GameObject("Spacer");
        spacer.transform.SetParent(parent, false);

        spacer.AddComponent<RectTransform>().sizeDelta = new Vector2(0f, height);

        LayoutElement le = spacer.AddComponent<LayoutElement>();
        le.preferredHeight = height;
    }

    private void SetPreferredHeight(GameObject go, float height)
    {
        LayoutElement le = go.GetComponent<LayoutElement>();
        if (le == null)
            le = go.AddComponent<LayoutElement>();

        le.preferredHeight = height;
    }

    private void ClearChildren(Transform parent)
    {
        for (int i = parent.childCount - 1; i >= 0; i--)
        {
#if UNITY_EDITOR
            if (!Application.isPlaying)
                DestroyImmediate(parent.GetChild(i).gameObject);
            else
                Destroy(parent.GetChild(i).gameObject);
#else
            Destroy(parent.GetChild(i).gameObject);
#endif
        }
    }

    private void TryAutoLinkToPlacementClient(PlacementRecommendationPanel panel)
    {
        PlacementWebSocketClient client = FindObjectOfType<PlacementWebSocketClient>();
        if (client == null)
        {
            Debug.LogWarning("[UI] PlacementWebSocketClient not found, auto-link skipped.");
            return;
        }

        client.recommendationPanel = panel;
        Debug.Log("[UI] recommendationPanel auto-linked to PlacementWebSocketClient.");
    }
}