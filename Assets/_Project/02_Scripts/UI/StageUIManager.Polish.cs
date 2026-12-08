using System.Collections;
using TMPro;
using UnityEngine;
using UnityEngine.UI;

// Game polish of the game scene (no game rules here):
//   toast: short message when a dropped object is sent back to the inventory (why it could not be placed)
//   stage banner: stage number, context, title and description for a moment when a stage starts
//   result popup: same navy box and blue buttons as the pause menu / tutorial / end screen
//   menu button: the top-left button opens the pause menu (title, stage select, sound) instead of leaving at once
//   success effect: the Target Zone glows and sparkles rise from it when the cup lands inside
public partial class StageUIManager
{
    private static StageUIManager _instance;

    private static readonly Color BoxColor = new Color(0.12f, 0.15f, 0.25f, 0.96f);
    private static readonly Color ButtonColor = new Color(0.25f, 0.45f, 0.85f, 0.95f);

    private CanvasGroup _toastGroup;
    private TextMeshProUGUI _toastText;
    private Coroutine _toastRoutine;

    private CanvasGroup _bannerGroup;
    private TextMeshProUGUI _bannerHead, _bannerTitle, _bannerDesc;
    private Coroutine _bannerRoutine;

    private void SetupPolish()
    {
        _instance = this;
        StyleResultPopup();
        SetupMenuButton();
        BuildToast();
        BuildStageBanner();
        DragFrontArrow.Attach(placementController);
    }

    // ---------------- Toast ----------------
    // Called by ObstaclePlacementController when a drop is refused.
    public static void ShowPlacementRefused(bool outsideTable, bool onGoalZone)
    {
        if (_instance == null)
            return;
        string message = outsideTable ? "테이블 위에만 놓을 수 있어요"
            : onGoalZone ? "초록색 목표 구역 위에는 물건을 놓을 수 없어요"
            : "다른 물건과 겹쳐서 놓을 수 없어요";
        _instance.ShowToast(message);
    }

    public void ShowToast(string message)
    {
        if (_toastGroup == null)
            return;
        _toastText.text = message;
        _toastGroup.transform.SetAsLastSibling();
        if (_toastRoutine != null) StopCoroutine(_toastRoutine);
        _toastRoutine = StartCoroutine(FadeToast());
        GameSfx.Play(GameSfx.Sound.Remove);
    }

    private IEnumerator FadeToast()
    {
        _toastGroup.gameObject.SetActive(true);
        for (float t = 0f; t < 0.15f; t += Time.unscaledDeltaTime)
        {
            _toastGroup.alpha = t / 0.15f;
            yield return null;
        }
        _toastGroup.alpha = 1f;
        yield return new WaitForSecondsRealtime(1.8f);
        for (float t = 0f; t < 0.4f; t += Time.unscaledDeltaTime)
        {
            _toastGroup.alpha = 1f - t / 0.4f;
            yield return null;
        }
        _toastGroup.gameObject.SetActive(false);
        _toastRoutine = null;
    }

    private void BuildToast()
    {
        if (_overlayRoot == null)
            return;
        RectTransform panel = FittedPanel("Toast", new Vector2(0.5f, 1f), new Vector2(0f, -150f), new Vector2(28f, 12f),
            new Color(0.45f, 0.12f, 0.1f, 0.88f), out _toastText, 28f);
        _toastGroup = panel.gameObject.AddComponent<CanvasGroup>();
        _toastGroup.blocksRaycasts = false;
        panel.gameObject.SetActive(false);
    }

    // ---------------- Stage banner ----------------
    private void ShowStageBanner(StageData stage)
    {
        if (_bannerGroup == null || stage == null || inventoryManager == null)
            return;
        string context = ObjectNames.Context(stage);
        string number = $"STAGE {inventoryManager.CurrentStageNumber:00}";
        _bannerHead.text = string.IsNullOrEmpty(context) ? number : $"{number}   <color=#FFE3A0>{context}</color>";
        _bannerTitle.text = string.IsNullOrWhiteSpace(stage.displayTitle) ? stage.stageName : stage.displayTitle;
        _bannerDesc.text = stage.description ?? "";
        _bannerDesc.gameObject.SetActive(!string.IsNullOrWhiteSpace(stage.description));
        if (_bannerRoutine != null) StopCoroutine(_bannerRoutine);
        _bannerRoutine = StartCoroutine(PlayBanner());
    }

    private IEnumerator PlayBanner()
    {
        // Wait until the tutorial is closed so the banner is not hidden behind it.
        while (_tutorialPanel != null && _tutorialPanel.activeSelf)
            yield return null;
        _bannerGroup.gameObject.SetActive(true);
        _bannerGroup.transform.SetAsLastSibling();
        RectTransform rt = (RectTransform)_bannerGroup.transform;
        Vector2 home = rt.anchoredPosition = new Vector2(0f, rt.anchoredPosition.y);
        for (float t = 0f; t < 0.35f; t += Time.unscaledDeltaTime)
        {
            float k = t / 0.35f;
            _bannerGroup.alpha = k;
            rt.localScale = Vector3.one * Mathf.Lerp(0.94f, 1f, 1f - (1f - k) * (1f - k));
            yield return null;
        }
        _bannerGroup.alpha = 1f;
        rt.localScale = Vector3.one;
        // Stays up to 2.6 s; any click or key skips it.
        for (float t = 0f; t < 2.6f; t += Time.unscaledDeltaTime)
        {
            if (t > 0.3f && (Input.anyKeyDown || Input.GetMouseButtonDown(0)))
                break;
            yield return null;
        }
        for (float t = 0f; t < 0.45f; t += Time.unscaledDeltaTime)
        {
            _bannerGroup.alpha = 1f - t / 0.45f;
            yield return null;
        }
        _bannerGroup.gameObject.SetActive(false);
        rt.anchoredPosition = home;
        _bannerRoutine = null;
    }

    private void BuildStageBanner()
    {
        if (_overlayRoot == null)
            return;
        var go = new GameObject("StageBanner", typeof(RectTransform), typeof(Image), typeof(VerticalLayoutGroup), typeof(ContentSizeFitter));
        go.transform.SetParent(_overlayRoot, false);
        RectTransform rt = (RectTransform)go.transform;
        rt.anchorMin = rt.anchorMax = rt.pivot = new Vector2(0.5f, 0.5f);
        rt.anchoredPosition = new Vector2(0f, 170f);
        go.GetComponent<Image>().color = new Color(0.06f, 0.08f, 0.15f, 0.86f);
        go.GetComponent<Image>().raycastTarget = false;
        var layout = go.GetComponent<VerticalLayoutGroup>();
        layout.padding = new RectOffset(56, 56, 26, 30);
        layout.spacing = 6f;
        layout.childAlignment = TextAnchor.MiddleCenter;
        layout.childControlWidth = layout.childControlHeight = true;
        layout.childForceExpandWidth = layout.childForceExpandHeight = false;
        var fitter = go.GetComponent<ContentSizeFitter>();
        fitter.horizontalFit = fitter.verticalFit = ContentSizeFitter.FitMode.PreferredSize;

        _bannerHead = LayoutText(rt, "Head", 26f, FontStyles.Bold, new Color(0.8f, 0.86f, 1f, 1f));
        _bannerTitle = LayoutText(rt, "Title", 48f, FontStyles.Bold, Color.white);
        _bannerDesc = LayoutText(rt, "Description", 25f, FontStyles.Normal, new Color(0.88f, 0.91f, 0.98f, 1f));
        _bannerGroup = go.AddComponent<CanvasGroup>();
        _bannerGroup.blocksRaycasts = false;
        _bannerGroup.interactable = false;
        go.SetActive(false);
    }

    // ---------------- Result popup style ----------------
    private void StyleResultPopup()
    {
        if (resultPopupRoot == null)
            return;
        RectTransform popup = resultPopupRoot.transform as RectTransform;
        Image bg = resultPopupRoot.GetComponent<Image>();
        if (bg != null)
            bg.color = BoxColor;
        if (popup != null)
            popup.sizeDelta = new Vector2(Mathf.Max(popup.sizeDelta.x, 560f), Mathf.Max(popup.sizeDelta.y, 340f));
        if (titleText != null)
            titleText.color = Color.white;
        foreach (Button b in new[] { nextButton, retryButton, restartButton })
            StyleButton(b);
    }

    private static void StyleButton(Button button)
    {
        if (button == null)
            return;
        Image image = button.GetComponent<Image>();
        if (image != null)
        {
            image.sprite = null;              // flat, like the code-built panel buttons
            image.color = ButtonColor;
        }
        ColorBlock colors = button.colors;
        colors.normalColor = Color.white;
        colors.highlightedColor = new Color(1.15f, 1.15f, 1.15f, 1f);
        colors.pressedColor = new Color(0.8f, 0.8f, 0.85f, 1f);
        colors.selectedColor = Color.white;
        colors.disabledColor = new Color(0.6f, 0.6f, 0.65f, 0.6f);
        button.colors = colors;
        TextMeshProUGUI label = button.GetComponentInChildren<TextMeshProUGUI>(true);
        if (label != null)
        {
            label.color = Color.white;
            label.fontStyle = FontStyles.Bold;
        }
    }

    // ---------------- Menu button ----------------
    // The top-left button used to leave for the title at once; now it opens the pause menu (which has '타이틀로').
    private void SetupMenuButton()
    {
        if (titleButton == null)
            return;
        titleButton.onClick.RemoveAllListeners();
        titleButton.onClick.AddListener(() =>
        {
            bool popupOpen = resultPopupRoot != null && resultPopupRoot.activeSelf;
            if (!IsLocked && !popupOpen && _pausePanel != null && !_pausePanel.activeSelf)
                ShowPause(true);
        });
        Image bg = titleButton.GetComponent<Image>();
        if (bg != null) bg.color = new Color(0.05f, 0.07f, 0.12f, 0.72f);
        // Under the stage label, on the same left edge (EdgeMargin) with a 10 px gap.
        var rt = (RectTransform)titleButton.transform;
        rt.anchorMin = rt.anchorMax = rt.pivot = new Vector2(0f, 1f);
        rt.anchoredPosition = new Vector2(EdgeMargin, -(EdgeMargin + 72f));
        rt.sizeDelta = new Vector2(180f, 50f);
        TextMeshProUGUI label = titleButton.GetComponentInChildren<TextMeshProUGUI>(true);
        if (label != null)
        {
            label.text = "메뉴 (ESC)";
            label.fontSize = 24f;
            Thicken(label);
        }
    }

    // ---------------- Success effect ----------------
    // The cup landed in the Target Zone: the zone glows twice and a burst of gold / green sparkles rises from it.
    private Coroutine _zoneGlow;

    private void CelebrateTargetZone()
    {
        TargetZone zone = FindFirstObjectByType<TargetZone>();
        if (zone == null)
            return;
        if (_zoneGlow != null) StopCoroutine(_zoneGlow);
        _zoneGlow = StartCoroutine(GlowZone(zone));
        SparkleBurst(zone);
    }

    private IEnumerator GlowZone(TargetZone zone)
    {
        Color original = zone.fillColor;
        Color bright = new Color(0.45f, 1f, 0.5f, Mathf.Min(0.75f, original.a + 0.4f));
        for (int pulse = 0; pulse < 2; pulse++)
        {
            for (float t = 0f; t < 0.5f; t += Time.unscaledDeltaTime)
            {
                zone.fillColor = Color.Lerp(bright, original, t / 0.5f);
                yield return null;
            }
        }
        zone.fillColor = original;
        _zoneGlow = null;
    }

    private void SparkleBurst(TargetZone zone)
    {
        Shader shader = Shader.Find("GraduateGame/OverlayUnlit");     // in Resources, so it is in builds too
        if (shader == null)
            return;
        var go = new GameObject("SuccessSparkles");
        Bounds b = zone.WorldBounds;
        go.transform.position = new Vector3(b.center.x, b.max.y + 0.01f, b.center.z);
        go.transform.rotation = Quaternion.Euler(-90f, 0f, 0f);      // emit upward

        ParticleSystem ps = go.AddComponent<ParticleSystem>();
        ps.Stop(true, ParticleSystemStopBehavior.StopEmittingAndClear);
        ParticleSystem.MainModule main = ps.main;
        main.duration = 1f;
        main.loop = false;
        main.playOnAwake = false;
        main.startLifetime = new ParticleSystem.MinMaxCurve(0.7f, 1.2f);
        main.startSpeed = new ParticleSystem.MinMaxCurve(0.6f, 1.3f);
        main.startSize = new ParticleSystem.MinMaxCurve(0.012f, 0.026f);
        main.startColor = new ParticleSystem.MinMaxGradient(new Color(1f, 0.85f, 0.3f, 1f), new Color(0.5f, 1f, 0.55f, 1f));
        main.gravityModifier = 1.1f;
        main.simulationSpace = ParticleSystemSimulationSpace.World;
        main.maxParticles = 120;

        ParticleSystem.EmissionModule emission = ps.emission;
        emission.rateOverTime = 0f;
        emission.SetBursts(new[] { new ParticleSystem.Burst(0f, 70), new ParticleSystem.Burst(0.25f, 30) });

        ParticleSystem.ShapeModule shape = ps.shape;
        shape.shapeType = ParticleSystemShapeType.Cone;
        shape.angle = 28f;
        shape.radius = Mathf.Min(b.extents.x, b.extents.z) * 0.6f;

        ParticleSystem.ColorOverLifetimeModule fade = ps.colorOverLifetime;
        fade.enabled = true;
        var gradient = new Gradient();
        gradient.SetKeys(new[] { new GradientColorKey(Color.white, 0f), new GradientColorKey(Color.white, 1f) },
            new[] { new GradientAlphaKey(1f, 0f), new GradientAlphaKey(1f, 0.6f), new GradientAlphaKey(0f, 1f) });
        fade.color = gradient;

        ParticleSystemRenderer renderer = go.GetComponent<ParticleSystemRenderer>();
        renderer.material = new Material(shader) { name = "SuccessSparkles (runtime)" };
        renderer.renderMode = ParticleSystemRenderMode.Billboard;
        renderer.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
        renderer.receiveShadows = false;

        ps.Play();
        Destroy(go, 2.5f);
    }

    // ---------------- Result title colour ----------------
    // StageUIManager.cs sets pure red / green / yellow; on the navy box a lighter tone of each reads better.
    private void SoftenResultTitle()
    {
        if (titleText == null)
            return;
        Color c = titleText.color;
        if (c == Color.red) titleText.color = new Color(1f, 0.45f, 0.42f, 1f);
        else if (c == Color.green) titleText.color = new Color(0.45f, 0.93f, 0.55f, 1f);
        else if (c == Color.yellow) titleText.color = new Color(1f, 0.85f, 0.32f, 1f);
    }

    // ---------------- helpers ----------------
    // Panel that sizes itself to its single text line (padding around it).
    private RectTransform FittedPanel(string name, Vector2 anchor, Vector2 position, Vector2 padding, Color color, out TextMeshProUGUI text, float fontSize)
    {
        var go = new GameObject(name, typeof(RectTransform), typeof(Image), typeof(HorizontalLayoutGroup), typeof(ContentSizeFitter));
        go.transform.SetParent(_overlayRoot, false);
        RectTransform rt = (RectTransform)go.transform;
        rt.anchorMin = rt.anchorMax = rt.pivot = anchor;
        rt.anchoredPosition = position;
        Image image = go.GetComponent<Image>();
        image.color = color;
        image.raycastTarget = false;
        var layout = go.GetComponent<HorizontalLayoutGroup>();
        layout.padding = new RectOffset((int)padding.x, (int)padding.x, (int)padding.y, (int)padding.y);
        layout.childControlWidth = layout.childControlHeight = true;
        layout.childForceExpandWidth = layout.childForceExpandHeight = false;
        var fitter = go.GetComponent<ContentSizeFitter>();
        fitter.horizontalFit = fitter.verticalFit = ContentSizeFitter.FitMode.PreferredSize;
        text = LayoutText(rt, "Text", fontSize, FontStyles.Bold, Color.white);
        return rt;
    }

    private TextMeshProUGUI LayoutText(RectTransform parent, string name, float size, FontStyles style, Color color)
    {
        TextMeshProUGUI label = CreateBoxText(parent, "", size, style, Vector2.zero, new Vector2(100f, 40f));
        label.name = name;
        label.color = color;
        label.textWrappingMode = TextWrappingModes.NoWrap;
        return label;
    }
}
