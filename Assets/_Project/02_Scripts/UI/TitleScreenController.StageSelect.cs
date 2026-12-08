using System.Collections.Generic;
using TMPro;
using UnityEngine;
using UnityEngine.SceneManagement;
using UnityEngine.UI;

// Stage select screen of the title scene: one card per stage in Resources/StageCatalog, built at runtime so new stages
// only need a catalog entry. Each card shows a top-down map of that stage (table, Target Zone, fixed objects with
// electronics in orange), its supplied items, its context as a small tag and its best stars. Cards scroll sideways
// (arrows, wheel, drag); the visible range is shown as "STAGES 01–04". Clicking a card selects it (the only strong
// highlight on the screen; completion is shown by the stars and a check) and fills the bottom panel, which also shows
// the full description; "시작하기" starts the game scene at that stage
// (StageSelection.RequestedStage -> InventoryManager).
public partial class TitleScreenController
{
    [Header("Stage Select")]
    [Tooltip("Start opens the stage select screen. Off: Start loads the game scene from the first stage.")]
    public bool useStageSelect = true;
    [Tooltip("Locked 'coming soon' cards shown after the real stages.")]
    public int comingSoonSlots = 2;
    [Tooltip("Extra darkening over the title background on the stage select screen (0 = none).")]
    [Range(0f, 1f)] public float stageSelectDim = 0.35f;
    [Tooltip("Stages open in order (clear the previous stage to open the next). In the Editor all stages stay open " +
             "while this is on, so any stage can be tested; builds always lock.")]
    public bool unlockAllInEditor = true;

    private const float CardWidth = 410f, CardHeight = 470f, CardSpacing = 24f, CardPadding = 16f;
    private const float TileHeight = 220f;
    private static readonly Color StarOn = new Color(1f, 0.82f, 0.30f, 1f);
    private static readonly Color StarOff = new Color(1f, 1f, 1f, 0.22f);
    private static readonly Color TextMuted = new Color(0.74f, 0.79f, 0.90f, 1f);

    private static readonly HashSet<ObjectType> ElectronicTypes = new HashSet<ObjectType>
    {
        ObjectType.Laptop, ObjectType.Phone, ObjectType.OfficePhone, ObjectType.Headphones, ObjectType.Mouse,
        ObjectType.Tablet, ObjectType.PowerStrip,
    };

    private GameObject _stageSelectPanel;
    private ScrollRect _cardScroll;
    private RectTransform _cardContent;
    private GameObject _arrowLeft, _arrowRight, _scrollHint;
    private TextMeshProUGUI _rangeLabel;
    private float _scrollTarget = -1f;

    // Selection: clicking a card selects it; the Start button in the bottom panel starts the selected stage.
    private readonly List<Image> _cardHighlights = new List<Image>();
    private readonly List<Image> _cardGlows = new List<Image>();
    private readonly List<StageData> _cardStages = new List<StageData>();
    private int _selectedCard = -1;
    private Button _playStageButton;
    private TextMeshProUGUI _selectedEyebrow, _selectedTitle, _selectedDescription;

    private void ShowStageSelect(bool show)
    {
        if (_stageSelectPanel == null)
            return;
        _stageSelectPanel.SetActive(show);
        if (_mainGroup != null)
            _mainGroup.SetActive(!show);
        if (show)
        {
            LayoutRebuilder.ForceRebuildLayoutImmediate(_cardContent);
            if (_selectedCard < 0 && _cardStages.Count > 0)
            {
                // Start on the first open stage not cleared yet, else the first open one without 3 stars, else the first.
                int suggested = -1;
                for (int i = 0; i < _cardStages.Count && suggested < 0; i++)
                    if (IsStageOpen(i) && StageProgress.GetBestStars(_cardStages[i]) == 0)
                        suggested = i;
                for (int i = 0; i < _cardStages.Count && suggested < 0; i++)
                    if (IsStageOpen(i) && StageProgress.GetBestStars(_cardStages[i]) < 3)
                        suggested = i;
                SelectCard(suggested >= 0 ? suggested : 0, false);
            }
            ScrollToCard(_selectedCard, true);
            RefreshScrollState();
        }
    }

    private void UpdateStageSelect()
    {
        if (_cardScroll == null || _scrollTarget < 0f)
            return;
        float pos = Mathf.Lerp(_cardScroll.horizontalNormalizedPosition, _scrollTarget, 1f - Mathf.Exp(-Time.unscaledDeltaTime * 12f));
        _cardScroll.horizontalNormalizedPosition = pos;
        if (Mathf.Abs(pos - _scrollTarget) < 0.001f)
            _scrollTarget = -1f;
        RefreshScrollState();
    }

    private void SelectCard(int index, bool playSound = true)
    {
        if (index < 0 || index >= _cardStages.Count)
            return;
        if (playSound)
            GameSfx.Play(GameSfx.Sound.Click);
        _selectedCard = index;
        for (int i = 0; i < _cardHighlights.Count; i++)
            _cardHighlights[i].enabled = _cardGlows[i].enabled = i == index;
        if (playSound)
            ScrollToCard(index, false);

        StageData stage = _cardStages[index];
        string context = ObjectNames.Context(stage);
        if (_selectedEyebrow != null)
            _selectedEyebrow.text = string.IsNullOrEmpty(context) ? $"SELECTED · STAGE {index + 1:00}" : $"SELECTED · STAGE {index + 1:00} · {context}";
        if (_selectedTitle != null)
            _selectedTitle.text = StageTitle(stage);
        bool open = IsStageOpen(index);
        if (_selectedDescription != null)
            _selectedDescription.text = !open ? $"앞 스테이지(STAGE {index:00})를 클리어하면 열립니다."
                : string.IsNullOrWhiteSpace(stage.description) ? "목표 구역을 확인하고 컵이 안전하게 놓이도록 배치하세요." : stage.description;
        if (_playStageButton != null)
            _playStageButton.interactable = open;
    }

    private bool IsStageOpen(int index)
    {
        return (unlockAllInEditor && Application.isEditor) || StageProgress.IsUnlocked(_cardStages, index);
    }

    private void OnClickPlayStage()
    {
        if (_selectedCard < 0 || _selectedCard >= _cardStages.Count || !IsStageOpen(_selectedCard))
            return;
        StageSelection.RequestedStage = _cardStages[_selectedCard];
        SceneManager.LoadScene(gameSceneName);
    }

    // ---------------- Construction ----------------
    private void BuildStageSelect(RectTransform root)
    {
        RectTransform panel = NewRect(root, "StageSelect", Vector2.zero, Vector2.zero);
        Stretch(panel);
        _stageSelectPanel = panel.gameObject;

        // Calmer backdrop than the main menu: the procedural background is redrawn with ~80% fewer bokeh lights and a
        // fainter skyline, then dimmed; the band behind the cards is darker still so the previews stand out.
        if (backgroundTexture == null)
        {
            RawImage calm = CreateRaw(panel, "CalmBackground", TitleArt.Background(960, 540, _owned, true), Vector2.zero, Vector2.zero);
            Stretch(calm.rectTransform);
        }
        Image dim = CreateImage(panel, "Dim", null, new Color(0.02f, 0.03f, 0.08f, stageSelectDim), Vector2.zero, Vector2.zero);
        Stretch(dim.rectTransform);
        dim.raycastTarget = false;
        Image band = CreateImage(panel, "CardBand", null, new Color(0.02f, 0.03f, 0.08f, 0.35f), new Vector2(0f, -10f), new Vector2(1920f, CardHeight + 60f));
        band.raycastTarget = false;

        StageCatalog catalog = StageCatalog.Load();
        var stages = catalog != null ? catalog.stages.FindAll(s => s != null) : new List<StageData>();

        BuildStageSelectHeader(panel);
        BuildProgressPanel(panel, stages);

        Image divider = CreateImage(panel, "Divider", null, new Color(1f, 1f, 1f, 0.12f), new Vector2(0f, 300f), new Vector2(1800f, 2f));
        divider.raycastTarget = false;

        _rangeLabel = CreateText(panel, "Range", "", 24f, FontStyles.Bold, TextMuted, new Vector2(-720f, 258f), new Vector2(360f, 36f));
        _rangeLabel.alignment = TextAlignmentOptions.Left;
        TextMeshProUGUI hint = CreateText(panel, "ScrollHint", "← 좌우로 탐색 →", 22f, FontStyles.Normal, Color.Lerp(accentColor, Color.white, 0.3f),
            new Vector2(750f, 258f), new Vector2(300f, 36f));
        hint.alignment = TextAlignmentOptions.Right;
        _scrollHint = hint.gameObject;

        BuildCards(panel, stages);
        BuildSelectedPanel(panel);

        _stageSelectPanel.SetActive(false);
    }

    private void BuildStageSelectHeader(RectTransform panel)
    {
        TextMeshProUGUI back = CreateText(panel, "BackLink", "← 메인으로", 26f, FontStyles.Normal, Color.Lerp(accentColor, Color.white, 0.35f),
            new Vector2(-760f, 478f), new Vector2(280f, 40f));
        back.alignment = TextAlignmentOptions.Left;
        back.raycastTarget = true;
        Button backButton = back.gameObject.AddComponent<Button>();
        backButton.onClick.AddListener(() => GameSfx.Play(GameSfx.Sound.Click));
        backButton.onClick.AddListener(() => ShowStageSelect(false));

        TextMeshProUGUI head = CreateText(panel, "Header", "스테이지 선택", 64f, FontStyles.Bold, Color.white, new Vector2(-560f, 412f), new Vector2(680f, 84f));
        head.alignment = TextAlignmentOptions.Left;
        TextMeshProUGUI sub = CreateText(panel, "HeaderSub", "원하는 상황을 골라 배치 퍼즐에 도전하세요.", 26f, FontStyles.Normal, TextMuted,
            new Vector2(-460f, 350f), new Vector2(880f, 40f));
        sub.alignment = TextAlignmentOptions.Left;
        sub.textWrappingMode = TextWrappingModes.NoWrap;
    }

    // "획득 별  N / M ★" with a bar. M = 3 x the number of stages in the catalog, so it grows with new stages.
    private void BuildProgressPanel(RectTransform panel, List<StageData> stages)
    {
        int earned = 0;
        foreach (StageData s in stages)
            earned += StageProgress.GetBestStars(s);
        int max = stages.Count * 3;

        Image box = CreateImage(panel, "Progress", TitleArt.ToSprite(TitleArt.RoundedRect(420, 150, 22f, new Color(0.14f, 0.18f, 0.32f, 0.88f),
                new Color(0.14f, 0.18f, 0.32f, 0.88f), new Color(0.8f, 0.88f, 1f, 0.25f), 1.5f, 0f, _owned), _owned),
            Color.white, new Vector2(690f, 400f), new Vector2(420f, 150f));
        RectTransform b = box.rectTransform;

        TextMeshProUGUI label = CreateText(b, "Label", "획득 별", 24f, FontStyles.Normal, TextMuted, new Vector2(-50f, 42f), new Vector2(280f, 32f));
        label.alignment = TextAlignmentOptions.Left;
        TextMeshProUGUI count = CreateText(b, "Count", $"{earned} / {max}", 48f, FontStyles.Bold, Color.white, new Vector2(-70f, -4f), new Vector2(240f, 60f));
        count.alignment = TextAlignmentOptions.Left;
        count.textWrappingMode = TextWrappingModes.NoWrap;
        count.enableAutoSizing = true;
        count.fontSizeMin = 30f;
        count.fontSizeMax = 48f;
        RawImage star = CreateRaw(b, "Star", TitleArt.FilledPolygon(64, TitleArt.StarShape(), Color.white, _owned), new Vector2(150f, -4f), new Vector2(44f, 44f));
        star.color = StarOn;

        const float barWidth = 360f;
        CreateImage(b, "BarBack", null, new Color(1f, 1f, 1f, 0.15f), new Vector2(0f, -50f), new Vector2(barWidth, 10f));
        float ratio = max > 0 ? (float)earned / max : 0f;
        Image fill = CreateImage(b, "BarFill", null, accentColor, new Vector2(-barWidth * 0.5f + barWidth * ratio * 0.5f, -50f), new Vector2(barWidth * ratio, 10f));
        fill.raycastTarget = false;
    }

    private void BuildCards(RectTransform panel, List<StageData> stages)
    {
        // Scroll view: viewport (clips) -> content (horizontal layout, width fits the cards)
        RectTransform viewport = NewRect(panel, "CardViewport", new Vector2(0f, -10f), new Vector2(1800f, CardHeight + 40f));
        viewport.gameObject.AddComponent<RectMask2D>();
        Image hit = viewport.gameObject.AddComponent<Image>();
        hit.color = Color.clear;       // receives drag / scroll events between cards

        _cardContent = NewRect(viewport, "Content", Vector2.zero, Vector2.zero);
        _cardContent.anchorMin = new Vector2(0f, 0f);
        _cardContent.anchorMax = new Vector2(0f, 1f);
        _cardContent.pivot = new Vector2(0f, 0.5f);
        _cardContent.anchoredPosition = Vector2.zero;
        HorizontalLayoutGroup layout = _cardContent.gameObject.AddComponent<HorizontalLayoutGroup>();
        layout.spacing = CardSpacing;
        layout.padding = new RectOffset((int)CardPadding, (int)CardPadding, 0, 0);
        layout.childAlignment = TextAnchor.MiddleLeft;
        layout.childControlWidth = layout.childControlHeight = false;
        layout.childForceExpandWidth = layout.childForceExpandHeight = false;
        ContentSizeFitter fitter = _cardContent.gameObject.AddComponent<ContentSizeFitter>();
        fitter.horizontalFit = ContentSizeFitter.FitMode.PreferredSize;

        _cardScroll = viewport.gameObject.AddComponent<ScrollRect>();
        _cardScroll.viewport = viewport;
        _cardScroll.content = _cardContent;
        _cardScroll.horizontal = true;
        _cardScroll.vertical = false;
        _cardScroll.movementType = ScrollRect.MovementType.Clamped;
        _cardScroll.scrollSensitivity = 30f;
        _cardScroll.onValueChanged.AddListener(_ => RefreshScrollState());

        // Shared textures for all cards
        Sprite cardSprite = TitleArt.ToSprite(TitleArt.RoundedRect((int)CardWidth, (int)CardHeight, 20f, new Color(0.11f, 0.14f, 0.25f, 0.55f),
            new Color(0.11f, 0.14f, 0.25f, 0.55f), new Color(1f, 1f, 1f, 0.08f), 1.5f, 0f, _owned), _owned);
        Color outlineColor = Color.Lerp(accentColor, Color.white, 0.45f);
        Sprite highlightSprite = TitleArt.ToSprite(TitleArt.RoundedRect((int)CardWidth + 12, (int)CardHeight + 12, 24f, new Color(0, 0, 0, 0),
            new Color(0, 0, 0, 0), outlineColor, 3f, 0f, _owned), _owned);
        Sprite glowSprite = TitleArt.ToSprite(TitleArt.Glow((int)CardWidth, (int)CardHeight, 20f, 22, accentColor, _owned), _owned);
        Texture2D starTex = TitleArt.FilledPolygon(48, TitleArt.StarShape(), Color.white, _owned);
        Texture2D checkTex = TitleArt.LineIcon(48, TitleArt.CheckIcon, 6f, Color.white, _owned);

        for (int i = 0; i < stages.Count; i++)
            BuildStageCard(i, stages[i], cardSprite, highlightSprite, glowSprite, starTex, checkTex);
        for (int i = 0; i < comingSoonSlots; i++)
            BuildLockedCard(stages.Count + i, cardSprite, starTex);

        // Arrows (shown only when the cards do not fit)
        _arrowLeft = BuildArrow(panel, "ArrowLeft", TitleArt.ChevronLeftIcon, new Vector2(-920f, -10f), -1);
        _arrowRight = BuildArrow(panel, "ArrowRight", TitleArt.ChevronRightIcon, new Vector2(920f, -10f), 1);
    }

    private void BuildStageCard(int index, StageData stage, Sprite cardSprite, Sprite highlightSprite, Sprite glowSprite, Texture2D starTex,
        Texture2D checkTex)
    {
        RectTransform card = NewRect(_cardContent, $"Card_{index + 1}", Vector2.zero, new Vector2(CardWidth, CardHeight));

        // Selection highlight: light outline + faint glow, only on the selected card.
        Image glow = CreateImage(card, "Glow", glowSprite, new Color(1f, 1f, 1f, 0.4f), Vector2.zero, new Vector2(CardWidth + 44f, CardHeight + 44f));
        glow.raycastTarget = false;
        Image outline = CreateImage(card, "Highlight", highlightSprite, Color.white, Vector2.zero, new Vector2(CardWidth + 12f, CardHeight + 12f));
        outline.raycastTarget = false;
        glow.enabled = outline.enabled = false;
        _cardHighlights.Add(outline);
        _cardGlows.Add(glow);
        _cardStages.Add(stage);

        Image bg = CreateImage(card, "Background", cardSprite, Color.white, Vector2.zero, new Vector2(CardWidth, CardHeight));
        Button button = bg.gameObject.AddComponent<Button>();
        ColorBlock colors = button.colors;
        colors.normalColor = new Color(0.9f, 0.9f, 0.92f, 1f);
        colors.highlightedColor = Color.white;
        colors.pressedColor = new Color(0.75f, 0.78f, 0.85f, 1f);
        colors.selectedColor = colors.normalColor;
        button.colors = colors;
        button.onClick.AddListener(() => SelectCard(index));

        // Preview tile: this stage's table, Target Zone and fixed objects, on a tint of its context.
        Color tint = ContextTint(stage);
        float tileY = CardHeight * 0.5f - TileHeight * 0.5f;
        Image tile = CreateImage(card, "Tile", TitleArt.ToSprite(TitleArt.RoundedRect((int)CardWidth, (int)TileHeight, 20f, tint, tint,
            new Color(0, 0, 0, 0), 0f, 0f, _owned), _owned), Color.white, new Vector2(0f, tileY), new Vector2(CardWidth, TileHeight));
        tile.raycastTarget = false;
        SplitFixed(stage, out List<Rect> fixedOthers, out List<Rect> fixedElectronics);
        Texture preview = stage.previewImage != null
            ? stage.previewImage.texture
            : TitleArt.StageMap(360, 176, ResolveZoneCenter(stage), new Vector2(0.4f, 0.4f), _owned, fixedOthers, fixedElectronics, new Color(0, 0, 0, 0));
        RawImage map = CreateRaw(card, "Preview", preview, new Vector2(0f, tileY - 16f), new Vector2(360f, 176f));
        map.raycastTarget = false;

        TextMeshProUGUI tag = CreateText(card, "Tag", $"STAGE {index + 1:00}", 22f, FontStyles.Bold, Color.white,
            new Vector2(-100f, CardHeight * 0.5f - 26f), new Vector2(190f, 30f));
        tag.alignment = TextAlignmentOptions.Left;
        tag.raycastTarget = false;
        // Text: title; context tag + item counts; description (at most two lines, the full text is in the bottom panel);
        // stars + status, with a check when the stage is complete.
        float textTop = tileY - TileHeight * 0.5f;
        float textWidth = CardWidth - 32f, textLeft = -textWidth * 0.5f;
        TextMeshProUGUI titleText = CreateText(card, "Title", StageTitle(stage), 30f, FontStyles.Bold, Color.white,
            new Vector2(0f, textTop - 32f), new Vector2(textWidth, 40f));
        titleText.alignment = TextAlignmentOptions.Left;
        titleText.textWrappingMode = TextWrappingModes.NoWrap;
        titleText.enableAutoSizing = true;
        titleText.fontSizeMin = 22f;
        titleText.fontSizeMax = 30f;
        titleText.raycastTarget = false;

        string context = ObjectNames.Context(stage);
        float rowLeft = textLeft;
        if (!string.IsNullOrEmpty(context))
        {
            Image pill = CreateImage(card, "ContextTag", TitleArt.ToSprite(TitleArt.RoundedRect(96, 30, 15f, new Color(1f, 1f, 1f, 0.10f),
                new Color(1f, 1f, 1f, 0.10f), new Color(1f, 1f, 1f, 0.25f), 1.5f, 0f, _owned), _owned), Color.white,
                new Vector2(rowLeft + 48f, textTop - 72f), new Vector2(96f, 30f));
            pill.raycastTarget = false;
            TextMeshProUGUI pillText = CreateText(pill.rectTransform, "Label", context, 18f, FontStyles.Normal, Color.white, Vector2.zero, new Vector2(96f, 30f));
            pillText.raycastTarget = false;
            rowLeft += 108f;
        }
        float rowWidth = -textLeft - rowLeft;
        TextMeshProUGUI items = CreateText(card, "Items", DescribeCounts(stage), 19f, FontStyles.Normal, TextMuted,
            new Vector2(rowLeft + rowWidth * 0.5f, textTop - 72f), new Vector2(rowWidth, 30f));
        items.alignment = TextAlignmentOptions.Left;
        items.textWrappingMode = TextWrappingModes.NoWrap;
        items.overflowMode = TextOverflowModes.Ellipsis;
        items.raycastTarget = false;

        TextMeshProUGUI desc = CreateText(card, "Description", stage.description ?? "", 20f, FontStyles.Normal, new Color(0.86f, 0.89f, 0.96f, 1f),
            new Vector2(0f, textTop - 122f), new Vector2(textWidth, 58f));
        desc.alignment = TextAlignmentOptions.TopLeft;
        desc.textWrappingMode = TextWrappingModes.Normal;
        desc.maxVisibleLines = 2;
        desc.overflowMode = TextOverflowModes.Ellipsis;
        desc.lineSpacing = -4f;
        desc.raycastTarget = false;

        if (!IsStageOpen(index))
        {
            CanvasGroup group = card.gameObject.AddComponent<CanvasGroup>();
            group.alpha = 0.55f;                       // still clickable: selecting it says which stage opens it
            Image shade = CreateImage(card, "LockShade", null, new Color(0.03f, 0.05f, 0.1f, 0.55f), new Vector2(0f, tileY), new Vector2(CardWidth, TileHeight));
            shade.raycastTarget = false;
            RawImage lockIcon = CreateRaw(card, "Lock", TitleArt.LineIcon(64, TitleArt.LockIcon, 5f, new Color(0.8f, 0.87f, 1f), _owned),
                new Vector2(0f, tileY), new Vector2(72f, 72f));
            lockIcon.raycastTarget = false;
        }

        int stars = StageProgress.GetBestStars(stage);
        float starY = -CardHeight * 0.5f + 32f;
        for (int i = 0; i < 3; i++)
        {
            RawImage s = CreateRaw(card, $"Star{i + 1}", starTex, new Vector2(textLeft + 16f + 38f * i, starY), new Vector2(32f, 32f));
            s.color = i < stars ? StarOn : StarOff;
            s.raycastTarget = false;
        }
        TextMeshProUGUI status = CreateText(card, "Status", stars >= 3 ? "완료" : stars > 0 ? "클리어" : IsStageOpen(index) ? "미도전" : "잠김", 20f, FontStyles.Normal,
            stars > 0 ? Color.white : TextMuted, new Vector2(-textLeft - 60f, starY), new Vector2(120f, 30f));
        status.alignment = TextAlignmentOptions.Right;
        status.raycastTarget = false;
        if (stars >= 3)
        {
            RawImage check = CreateRaw(card, "Check", checkTex, new Vector2(-textLeft - 64f, starY), new Vector2(26f, 26f));
            check.color = new Color(0.55f, 0.88f, 0.62f, 1f);
            status.color = check.color;
        }
    }

    private void BuildLockedCard(int index, Sprite cardSprite, Texture2D starTex)
    {
        RectTransform card = NewRect(_cardContent, $"Card_{index + 1}_Locked", Vector2.zero, new Vector2(CardWidth, CardHeight));
        CanvasGroup group = card.gameObject.AddComponent<CanvasGroup>();
        group.alpha = 0.55f;
        CreateImage(card, "Background", cardSprite, Color.white, Vector2.zero, new Vector2(CardWidth, CardHeight));
        float tileY = CardHeight * 0.5f - TileHeight * 0.5f;
        Color tint = new Color(0.20f, 0.24f, 0.36f, 1f);
        CreateImage(card, "Tile", TitleArt.ToSprite(TitleArt.RoundedRect((int)CardWidth, (int)TileHeight, 20f, tint, tint, new Color(0, 0, 0, 0), 0f, 0f, _owned), _owned),
            Color.white, new Vector2(0f, tileY), new Vector2(CardWidth, TileHeight));
        CreateRaw(card, "Lock", TitleArt.LineIcon(64, TitleArt.LockIcon, 5f, new Color(0.7f, 0.8f, 1f), _owned), new Vector2(0f, tileY), new Vector2(72f, 72f));
        TextMeshProUGUI tag = CreateText(card, "Tag", $"STAGE {index + 1:00}", 22f, FontStyles.Bold, Color.white,
            new Vector2(-100f, CardHeight * 0.5f - 26f), new Vector2(190f, 30f));
        tag.alignment = TextAlignmentOptions.Left;
        float textTop = tileY - TileHeight * 0.5f;
        TextMeshProUGUI title = CreateText(card, "Title", "준비 중", 30f, FontStyles.Bold, Color.white, new Vector2(0f, textTop - 34f), new Vector2(CardWidth - 32f, 40f));
        title.alignment = TextAlignmentOptions.Left;
        TextMeshProUGUI desc = CreateText(card, "Description", "새로운 스테이지가 추가될 예정입니다.", 20f, FontStyles.Normal, TextMuted,
            new Vector2(0f, textTop - 76f), new Vector2(CardWidth - 32f, 30f));
        desc.alignment = TextAlignmentOptions.Left;
    }

    // Bottom panel: the selected stage (eyebrow, title, description) and the Start button.
    private void BuildSelectedPanel(RectTransform panel)
    {
        Image box = CreateImage(panel, "SelectedPanel", TitleArt.ToSprite(TitleArt.RoundedRect(1800, 150, 22f, new Color(0.13f, 0.17f, 0.31f, 0.92f),
                new Color(0.13f, 0.17f, 0.31f, 0.92f), new Color(0.8f, 0.88f, 1f, 0.2f), 1.5f, 0f, _owned), _owned),
            Color.white, new Vector2(0f, -398f), new Vector2(1800f, 150f));
        RectTransform b = box.rectTransform;

        // Eyebrow (stage number, context) is secondary; the title and the full one-line description carry the panel.
        _selectedEyebrow = CreateText(b, "Eyebrow", "", 18f, FontStyles.Normal, TextMuted, new Vector2(-300f, 50f), new Vector2(1120f, 26f));
        _selectedEyebrow.alignment = TextAlignmentOptions.Left;
        _selectedTitle = CreateText(b, "Title", "스테이지를 선택하세요", 40f, FontStyles.Bold, Color.white, new Vector2(-300f, 12f), new Vector2(1120f, 50f));
        _selectedTitle.alignment = TextAlignmentOptions.Left;
        _selectedTitle.textWrappingMode = TextWrappingModes.NoWrap;
        _selectedDescription = CreateText(b, "Description", "", 24f, FontStyles.Normal, new Color(0.88f, 0.91f, 0.98f, 1f), new Vector2(-300f, -38f), new Vector2(1120f, 34f));
        _selectedDescription.alignment = TextAlignmentOptions.Left;
        _selectedDescription.textWrappingMode = TextWrappingModes.NoWrap;
        _selectedDescription.enableAutoSizing = true;     // shrink to keep the whole description on one line
        _selectedDescription.fontSizeMin = 18f;
        _selectedDescription.fontSizeMax = 24f;
        _selectedDescription.overflowMode = TextOverflowModes.Ellipsis;

        _playStageButton = CreateButton(b, "PlayStageButton", "시작하기", new Vector2(620f, 0f), 96f, true,
            TitleArt.PlayIcon(64, Color.white, _owned), OnClickPlayStage);
        // Softer border and top highlight than the main menu's Start button, to sit with the other panels.
        _playStageButton.GetComponent<Image>().sprite = TitleArt.ToSprite(TitleArt.RoundedRect((int)ButtonWidth, 96, 48f,
            new Color(0.22f, 0.50f, 1f, 1f), new Color(0.32f, 0.42f, 0.95f, 1f), new Color(0.80f, 0.90f, 1f, 0.45f), 1.5f, 0.35f, _owned), _owned);
        _playStageButton.interactable = false;
    }

    private GameObject BuildArrow(RectTransform panel, string name, Vector2[][] icon, Vector2 position, int direction)
    {
        Image circle = CreateImage(panel, name, TitleArt.ToSprite(TitleArt.RoundedRect(64, 64, 32f, new Color(0.2f, 0.24f, 0.36f, 0.75f),
                new Color(0.2f, 0.24f, 0.36f, 0.75f), new Color(0.85f, 0.9f, 1f, 0.6f), 2f, 0.4f, _owned), _owned),
            Color.white, position, new Vector2(64f, 64f));
        circle.gameObject.AddComponent<Button>().onClick.AddListener(() => ScrollCards(direction));
        CreateRaw(circle.rectTransform, "Icon", TitleArt.LineIcon(64, icon, 5f, Color.white, _owned), Vector2.zero, new Vector2(34f, 34f));
        return circle.gameObject;
    }

    // ---------------- Scrolling ----------------
    private float CardStep => CardWidth + CardSpacing;

    private void ScrollCards(int direction)
    {
        float overflow = ScrollOverflow();
        if (overflow <= 0f)
            return;
        int visible = Mathf.Max(1, VisibleCardCount());
        float from = _scrollTarget >= 0f ? _scrollTarget : _cardScroll.horizontalNormalizedPosition;
        _scrollTarget = Mathf.Clamp01(from + CardStep * visible * direction / overflow);
    }

    // Brings a card into view (instantly when the screen opens, smoothly otherwise).
    private void ScrollToCard(int index, bool instant)
    {
        float overflow = ScrollOverflow();
        if (index < 0 || overflow <= 0f)
            return;
        float viewport = _cardScroll.viewport.rect.width;
        float left = CardPadding + index * CardStep;
        float current = _cardScroll.horizontalNormalizedPosition * overflow;
        float target = current;
        if (left < current)
            target = left - CardPadding;
        else if (left + CardWidth > current + viewport)
            target = left + CardWidth + CardPadding - viewport;
        float normalized = Mathf.Clamp01(target / overflow);
        if (instant)
        {
            _cardScroll.horizontalNormalizedPosition = normalized;
            _scrollTarget = -1f;
        }
        else
        {
            _scrollTarget = normalized;
        }
    }

    private float ScrollOverflow()
    {
        if (_cardScroll == null || _cardContent == null)
            return 0f;
        return _cardContent.rect.width - _cardScroll.viewport.rect.width;
    }

    private int VisibleCardCount()
    {
        if (_cardScroll == null)
            return 1;
        return Mathf.Max(1, Mathf.FloorToInt((_cardScroll.viewport.rect.width - CardPadding + CardSpacing) / CardStep));
    }

    // Arrows and the "좌우로 탐색" hint appear only when the cards do not fit; the range label names the visible cards.
    private void RefreshScrollState()
    {
        float overflow = ScrollOverflow();
        bool scrolls = overflow > 1f;
        float pos = _cardScroll != null ? _cardScroll.horizontalNormalizedPosition : 0f;
        if (_arrowLeft != null)
            _arrowLeft.SetActive(scrolls && pos > 0.01f);
        if (_arrowRight != null)
            _arrowRight.SetActive(scrolls && pos < 0.99f);
        if (_scrollHint != null)
            _scrollHint.SetActive(scrolls);

        if (_rangeLabel != null)
        {
            int total = _cardStages.Count;
            if (total == 0)
            {
                _rangeLabel.text = "";
                return;
            }
            float offset = scrolls ? pos * overflow : 0f;
            int first = Mathf.Clamp(Mathf.RoundToInt(offset / CardStep), 0, total - 1);
            int last = Mathf.Clamp(first + VisibleCardCount() - 1, first, total - 1);
            _rangeLabel.text = $"STAGES {first + 1:00}–{last + 1:00}  /  {total}";
        }
    }

    // ---------------- Card text ----------------
    private static string StageTitle(StageData stage)
    {
        return string.IsNullOrWhiteSpace(stage.displayTitle) ? stage.stageName : stage.displayTitle;
    }

    // "장애물 3 · 전자기기 2 · 고정 2": supplied items, how many of them are electronic, objects already on the table.
    private static string DescribeCounts(StageData stage)
    {
        int total = 0, electronic = 0;
        foreach (StageItemData item in stage.items)
        {
            if (item.obstaclePrefab == null || item.count <= 0)
                continue;
            total += item.count;
            ObjectSemantic semantic = item.obstaclePrefab.GetComponent<ObjectSemantic>();
            if (semantic != null && ElectronicTypes.Contains(semantic.objectType))
                electronic += item.count;
        }
        int fixedCount = stage.fixedObjects != null ? stage.fixedObjects.FindAll(f => f.prefab != null).Count : 0;
        string text = $"장애물 {total} · 전자기기 {electronic}";
        return fixedCount > 0 ? text + $" · 고정 {fixedCount}" : text;
    }

    private static Color ContextTint(StageData stage)
    {
        switch ((stage.spatialContext ?? "").Trim())
        {
            case "Dining": return new Color(0.33f, 0.52f, 0.60f, 1f);
            case "Office": return new Color(0.30f, 0.40f, 0.58f, 1f);
            case "Study": return new Color(0.42f, 0.42f, 0.60f, 1f);
            default: return new Color(0.34f, 0.42f, 0.56f, 1f);
        }
    }

    private static Vector2 ResolveZoneCenter(StageData stage)
    {
        if (stage.overrideTargetZone)
            return stage.targetZoneCenterXZ;
        TargetZone zone = FindFirstObjectByType<TargetZone>();      // not in the title scene; default scene position otherwise
        return zone != null ? new Vector2(zone.transform.position.x, zone.transform.position.z) : new Vector2(0.62f, 0.03f);
    }

    // Footprints of the stage's fixed objects (prefab collider size; rotations of 90/270 degrees swap width and depth),
    // split into electronic and other objects so the map can colour them differently.
    private static void SplitFixed(StageData stage, out List<Rect> others, out List<Rect> electronics)
    {
        others = new List<Rect>();
        electronics = new List<Rect>();
        if (stage.fixedObjects == null)
            return;
        foreach (StageFixedObjectData f in stage.fixedObjects)
        {
            if (f.prefab == null)
                continue;
            Vector3 size = f.prefab.transform.localScale;
            BoxCollider box = f.prefab.GetComponent<BoxCollider>();
            if (box != null)
                size = Vector3.Scale(size, box.size);
            float w = Mathf.Abs(size.x), d = Mathf.Abs(size.z);
            if (Mathf.Abs(Mathf.DeltaAngle(f.rotationY, 90f)) < 45f || Mathf.Abs(Mathf.DeltaAngle(f.rotationY, -90f)) < 45f)
                (w, d) = (d, w);
            var rect = new Rect(f.positionXZ.x - w * 0.5f, f.positionXZ.y - d * 0.5f, w, d);
            ObjectSemantic semantic = f.prefab.GetComponent<ObjectSemantic>();
            if (semantic != null && ElectronicTypes.Contains(semantic.objectType))
                electronics.Add(rect);
            else
                others.Add(rect);
        }
    }
}
