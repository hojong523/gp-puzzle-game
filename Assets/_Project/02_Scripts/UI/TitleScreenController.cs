using System;
using System.Collections.Generic;
using System.Net.Sockets;
using System.Threading.Tasks;
using TMPro;
using UnityEngine;
using UnityEngine.SceneManagement;
using UnityEngine.UI;

// Title screen (TitleScene). Builds its UI at runtime: glowing title with an orbit ring, Start / How to play / Quit
// buttons and the AI server status, plus the stage select screen (TitleScreenController.StageSelect.cs).
// Art is procedural (TitleArt); a background image can be assigned instead.
// The scene itself is created by Tools > Graduate Game > Create Title Scene (Editor/TitleSceneBuilder.cs).
public partial class TitleScreenController : MonoBehaviour
{
    [Header("Scenes")]
    [Tooltip("Game scene loaded by the Start button (must be in Build Settings).")]
    public string gameSceneName = "SampleScene";

    [Header("Text")]
    public string gameTitle = "AI 컵 배치 퍼즐";
    public string subtitle = "AI가 판단하는 안전한 자리를 만들어 보세요";
    [TextArea(4, 10)]
    public string howToPlay =
        "1. <indent=1.4em>화면 아래 인벤토리의 물건을 끌어 테이블 위에 놓습니다.\n지급된 물건은 모두 놓아야 합니다.</indent>" + Gap +
        "2. <indent=1.4em>배치 버튼을 누르면 AI가 주변 물건의 위험을 판단하고,\n컵을 놓을 자리를 정합니다.</indent>" + Gap +
        "3. <indent=1.4em>컵이 목표 구역 안에 놓이면 성공입니다.\n위험한 물건이 구역 가까이 있으면 AI가 다른 곳에 컵을 둡니다.</indent>" + Gap +
        "4. <indent=1.4em>위험한 물건을 목표 구역에서 멀리 둘수록 별을 더 많이 받습니다.</indent>" + Gap + "<size=45%> </size>\n" +
        "조작: <indent=2.9em>왼쪽 클릭으로 끌어 놓기 · 끄는 중 Q/E 또는 휠로 회전\n오른쪽 클릭으로 회수 · Ctrl+Z 되돌리기 · R 배치 초기화</indent>";
    // Half-height blank line between items (TMP: the line height follows the size tag).
    private const string Gap = "\n<size=45%> </size>\n";

    [Header("Look")]
    [Tooltip("Font with Hangul glyphs (assigned by the scene builder: MALGUN SDF). Falls back to the TMP default font.")]
    public TMP_FontAsset font;
    [Tooltip("Optional background image (e.g. a desk-by-the-window illustration without text). Empty: procedural night-sky background.")]
    public Texture backgroundTexture;
    [Range(0f, 1f)]
    [Tooltip("Darkening over the background so the title and buttons stand out.")]
    public float backgroundDim = 0.25f;
    public Color accentColor = new Color(0.35f, 0.62f, 1f, 1f);

    [Header("AI Server")]
    [Tooltip("WebSocket address of the backend. Only host and port are used for the connection check.")]
    public string serverUrl = "ws://127.0.0.1:8000/ws/placement";
    [Tooltip("Start is enabled only while the AI server is reachable.")]
    public bool requireServer = true;
    public float checkIntervalSeconds = 2f;

    private const float ButtonWidth = 460f;

    private readonly List<UnityEngine.Object> _owned = new List<UnityEngine.Object>();   // runtime textures/sprites to free
    private Button _startButton;
    private Image _startGlow;
    private RawImage _orbit;
    private TextMeshProUGUI _statusText;
    private RectTransform _statusLineLeft, _statusLineRight;
    private Image _statusDot;
    private GameObject _howToPanel;
    private GameObject _mainGroup;
    private bool _serverReachable;
    private bool _checking;
    private bool _checkedOnce;
    private float _nextCheckTime;

    private void Start()
    {
        BuildUI();
        RefreshStatus();

        // Coming back from the game's 'stage select' buttons: open the stage select screen directly.
        if (StageSelection.OpenStageSelect)
        {
            StageSelection.OpenStageSelect = false;
            ShowStageSelect(true);
        }
    }

    private void Update()
    {
        if (!_checking && Time.unscaledTime >= _nextCheckTime)
            CheckServer();

        float t = Time.unscaledTime;
        if (_startGlow != null)
        {
            Color c = _startGlow.color;
            c.a = _startButton != null && _startButton.interactable ? 0.40f + 0.18f * Mathf.Sin(t * 2.2f) : 0f;
            _startGlow.color = c;
        }
        if (_orbit != null)
            _orbit.color = new Color(1f, 1f, 1f, 0.55f + 0.12f * Mathf.Sin(t * 1.3f));

        UpdateStageSelect();
    }

    private void OnDestroy()
    {
        foreach (UnityEngine.Object o in _owned)
            if (o != null)
                Destroy(o);
        _owned.Clear();
    }

    // ---------------- AI server check (TCP connect to the backend port) ----------------
    private async void CheckServer()
    {
        _checking = true;
        _serverReachable = await IsPortOpenAsync(serverUrl, 1000);
        _checking = false;
        _checkedOnce = true;
        _nextCheckTime = Time.unscaledTime + checkIntervalSeconds;
        if (this != null)
            RefreshStatus();
    }

    private static async Task<bool> IsPortOpenAsync(string url, int timeoutMs)
    {
        if (!Uri.TryCreate(url, UriKind.Absolute, out Uri uri))
            return false;

        try
        {
            using (var client = new TcpClient())
            {
                Task connect = client.ConnectAsync(uri.Host, uri.Port);
                Task finished = await Task.WhenAny(connect, Task.Delay(timeoutMs));
                return finished == connect && !connect.IsFaulted && client.Connected;
            }
        }
        catch (Exception)
        {
            return false;
        }
    }

    private void RefreshStatus()
    {
        if (_statusText != null)
        {
            _statusText.text = _serverReachable
                ? "AI 서버 연결됨"
                : (!_checkedOnce ? "AI 서버 확인 중..." : "AI 서버에 연결할 수 없습니다. 서버(python main.py)를 실행해 주세요.");
            // Status dot: green connected, amber checking, red-orange unreachable.
            Color dotColor = _serverReachable ? new Color(0.40f, 0.90f, 0.55f)
                : !_checkedOnce ? new Color(1f, 0.76f, 0.30f) : new Color(1f, 0.45f, 0.32f);
            _statusText.color = _serverReachable ? new Color(0.62f, 0.95f, 0.70f)
                : !_checkedOnce ? new Color(0.92f, 0.92f, 0.96f) : new Color(1f, 0.74f, 0.62f);

            // Dot + text centred together, short decorative lines on both sides
            const float dotSize = 16f, gap = 12f;
            float textWidth = _statusText.GetPreferredValues(_statusText.text).x;
            float half = (dotSize + gap + textWidth) * 0.5f;
            float y = _statusText.rectTransform.anchoredPosition.y;
            _statusText.rectTransform.anchoredPosition = new Vector2((dotSize + gap) * 0.5f, y);
            if (_statusDot != null)
            {
                _statusDot.color = dotColor;
                _statusDot.rectTransform.anchoredPosition = new Vector2(-half + dotSize * 0.5f, y);
            }
            if (_statusLineLeft != null) _statusLineLeft.anchoredPosition = new Vector2(-half - 50f, y);
            if (_statusLineRight != null) _statusLineRight.anchoredPosition = new Vector2(half + 50f, y);
        }

        if (_startButton != null)
            _startButton.interactable = _serverReachable || !requireServer;
    }

    // ---------------- Buttons ----------------
    private void OnClickStart()
    {
        if (useStageSelect && _stageSelectPanel != null)
            ShowStageSelect(true);
        else
            SceneManager.LoadScene(gameSceneName);
    }

    private void OnClickHowTo(bool show)
    {
        if (_howToPanel != null)
            _howToPanel.SetActive(show);
    }

    private void OnClickQuit()
    {
#if UNITY_EDITOR
        UnityEditor.EditorApplication.isPlaying = false;
#else
        Application.Quit();
#endif
    }

    // ---------------- UI construction ----------------
    private void BuildUI()
    {
        GameObject canvasGo = new GameObject("TitleCanvas", typeof(Canvas), typeof(CanvasScaler), typeof(GraphicRaycaster));
        canvasGo.transform.SetParent(transform, false);
        Canvas canvas = canvasGo.GetComponent<Canvas>();
        canvas.renderMode = RenderMode.ScreenSpaceOverlay;
        CanvasScaler scaler = canvasGo.GetComponent<CanvasScaler>();
        scaler.uiScaleMode = CanvasScaler.ScaleMode.ScaleWithScreenSize;
        scaler.referenceResolution = new Vector2(1920f, 1080f);
        scaler.matchWidthOrHeight = 0.5f;
        RectTransform root = (RectTransform)canvasGo.transform;

        // Background (+ dim layer)
        RawImage bg = CreateRaw(root, "Background", backgroundTexture != null ? backgroundTexture : TitleArt.Background(960, 540, _owned),
            Vector2.zero, Vector2.zero);
        Stretch(bg.rectTransform);
        Image dim = CreateImage(root, "Dim", null, new Color(0.02f, 0.03f, 0.08f, backgroundDim), Vector2.zero, Vector2.zero);
        Stretch(dim.rectTransform);
        dim.raycastTarget = false;

        // Main menu (hidden while the stage select screen is open)
        RectTransform main = NewRect(root, "MainMenu", Vector2.zero, Vector2.zero);
        Stretch(main);
        _mainGroup = main.gameObject;
        RectTransform menuRoot = root;
        root = main;

        // Orbit ring behind the title
        _orbit = CreateRaw(root, "OrbitRing", TitleArt.OrbitRing(1200, 290, new Color(0.55f, 0.75f, 1f, 1f), _owned),
            new Vector2(0f, 272f), new Vector2(1200f, 290f));
        _orbit.rectTransform.localRotation = Quaternion.Euler(0f, 0f, 5f);

        // Title: white-to-blue gradient with a blue glow; "AI" in the accent color
        string titleText = gameTitle.StartsWith("AI")
            ? $"<color=#{ColorUtility.ToHtmlStringRGB(Color.Lerp(accentColor, Color.white, 0.25f))}>AI</color>{gameTitle.Substring(2)}"
            : gameTitle;
        TextMeshProUGUI title = CreateText(root, "Title", titleText, 132f, FontStyles.Bold, Color.white, new Vector2(0f, 262f), new Vector2(1600f, 180f));
        title.enableVertexGradient = true;
        title.colorGradient = new VertexGradient(Color.white, Color.white, new Color(0.72f, 0.84f, 1f), new Color(0.72f, 0.84f, 1f));
        ApplyGlow(title, new Color(accentColor.r, accentColor.g, accentColor.b, 0.45f), 0.35f);

        float titleHalf = title.GetPreferredValues(titleText).x * 0.5f;
        CreateRaw(root, "CubeIcon", TitleArt.LineIcon(96, TitleArt.CubeIcon, 4f, new Color(0.6f, 0.8f, 1f, 1f), _owned),
            new Vector2(titleHalf + 96f, 248f), new Vector2(76f, 76f));

        TextMeshProUGUI sub = CreateText(root, "Subtitle", subtitle, 41f, FontStyles.Normal, new Color(0.95f, 0.97f, 1f), new Vector2(0f, 116f), new Vector2(1600f, 60f));
        ApplyGlow(sub, new Color(0f, 0f, 0f, 0.5f), 0.3f);

        // Buttons
        _startGlow = CreateImage(root, "StartGlow", TitleArt.ToSprite(TitleArt.Glow((int)ButtonWidth, 96, 48f, 40, accentColor, _owned), _owned),
            Color.white, new Vector2(0f, 20f), new Vector2(ButtonWidth + 80f, 176f));
        _startGlow.raycastTarget = false;
        _startButton = CreateButton(root, "StartButton", "시작", new Vector2(0f, 20f), 96f, true,
            TitleArt.PlayIcon(64, Color.white, _owned), OnClickStart);
        CreateButton(root, "HowToButton", "게임 방법", new Vector2(0f, -88f), 84f, false,
            TitleArt.LineIcon(64, TitleArt.HelpIcon, 4f, Color.white, _owned), () => OnClickHowTo(true));
        CreateButton(root, "SettingsButton", "설정", new Vector2(0f, -186f), 84f, false,
            TitleArt.LineIcon(64, TitleArt.SlidersIcon, 4f, Color.white, _owned), () => OnClickSettings(true));
        CreateButton(root, "QuitButton", "종료", new Vector2(0f, -284f), 84f, false,
            TitleArt.LineIcon(64, TitleArt.ExitIcon, 4f, Color.white, _owned), OnClickQuit);

        // Server status with lines on both sides
        _statusText = CreateText(root, "ServerStatus", "", 28f, FontStyles.Normal, Color.white, new Vector2(0f, -390f), new Vector2(1400f, 50f));
        _statusLineLeft = CreateImage(root, "StatusLineL", null, new Color(1f, 1f, 1f, 0.35f), new Vector2(-400f, -390f), new Vector2(48f, 2f)).rectTransform;
        _statusLineRight = CreateImage(root, "StatusLineR", null, new Color(1f, 1f, 1f, 0.35f), new Vector2(400f, -390f), new Vector2(48f, 2f)).rectTransform;
        _statusDot = CreateImage(root, "StatusDot", TitleArt.ToSprite(TitleArt.RoundedRect(32, 32, 16f, Color.white, Color.white,
            new Color(0, 0, 0, 0), 0f, 0f, _owned), _owned), Color.white, new Vector2(-300f, -390f), new Vector2(16f, 16f));
        _statusDot.raycastTarget = false;

        root = menuRoot;
        BuildStageSelect(root);
        BuildHowToPanel(root);
        BuildSettingsPanel(root);
    }

    private void BuildHowToPanel(RectTransform root)
    {
        Image overlay = CreateImage(root, "HowToPanel", null, new Color(0.01f, 0.02f, 0.06f, 0.8f), Vector2.zero, Vector2.zero);
        Stretch(overlay.rectTransform);
        _howToPanel = overlay.gameObject;

        Texture2D boxTex = TitleArt.RoundedRect(1300, 720, 36f, new Color(0.13f, 0.16f, 0.26f, 0.92f), new Color(0.16f, 0.15f, 0.30f, 0.92f),
            new Color(0.6f, 0.75f, 1f, 0.55f), 2f, 0.3f, _owned);
        RectTransform box = CreateImage(overlay.rectTransform, "Box", TitleArt.ToSprite(boxTex, _owned), Color.white, Vector2.zero, new Vector2(1300f, 720f)).rectTransform;

        TextMeshProUGUI head = CreateText(box, "HowToTitle", "게임 방법", 56f, FontStyles.Bold, Color.white, new Vector2(0f, 285f), new Vector2(1200f, 90f));
        ApplyGlow(head, new Color(accentColor.r, accentColor.g, accentColor.b, 0.6f), 0.4f);
        TextMeshProUGUI body = CreateText(box, "HowToBody", howToPlay, 30f, FontStyles.Normal, new Color(0.92f, 0.94f, 1f), new Vector2(0f, 5f), new Vector2(1160f, 460f));
        body.alignment = TextAlignmentOptions.TopLeft;
        body.lineSpacing = 4f;
        CreateButton(box, "CloseButton", "닫기", new Vector2(0f, -285f), 80f, false, null, () => OnClickHowTo(false));
        _howToPanel.SetActive(false);
    }

    // ---------------- Helpers ----------------
    private static void Stretch(RectTransform rt)
    {
        rt.anchorMin = Vector2.zero;
        rt.anchorMax = Vector2.one;
        rt.offsetMin = Vector2.zero;
        rt.offsetMax = Vector2.zero;
    }

    private static RectTransform NewRect(RectTransform parent, string name, Vector2 position, Vector2 size)
    {
        GameObject go = new GameObject(name, typeof(RectTransform));
        go.transform.SetParent(parent, false);
        RectTransform rt = (RectTransform)go.transform;
        rt.anchoredPosition = position;
        rt.sizeDelta = size;
        return rt;
    }

    private static Image CreateImage(RectTransform parent, string name, Sprite sprite, Color color, Vector2 position, Vector2 size)
    {
        Image image = NewRect(parent, name, position, size).gameObject.AddComponent<Image>();
        image.sprite = sprite;
        image.color = color;
        return image;
    }

    private static RawImage CreateRaw(RectTransform parent, string name, Texture texture, Vector2 position, Vector2 size)
    {
        RawImage raw = NewRect(parent, name, position, size).gameObject.AddComponent<RawImage>();
        raw.texture = texture;
        raw.raycastTarget = false;
        return raw;
    }

    private TextMeshProUGUI CreateText(RectTransform parent, string name, string text, float fontSize, FontStyles style, Color color,
        Vector2 position, Vector2 size)
    {
        TextMeshProUGUI label = NewRect(parent, name, position, size).gameObject.AddComponent<TextMeshProUGUI>();
        if (font != null)
            label.font = font;
        label.text = text;
        label.fontSize = fontSize;
        label.fontStyle = style;
        label.color = color;
        label.alignment = TextAlignmentOptions.Center;
        label.raycastTarget = false;
        return label;
    }

    // TMP SDF glow (per-text material instance).
    private static void ApplyGlow(TextMeshProUGUI label, Color color, float outer)
    {
        Material m = label.fontMaterial;
        m.EnableKeyword(ShaderUtilities.Keyword_Glow);
        m.SetColor(ShaderUtilities.ID_GlowColor, color);
        m.SetFloat(ShaderUtilities.ID_GlowOuter, outer);
        m.SetFloat(ShaderUtilities.ID_GlowPower, 0.7f);
        label.UpdateMeshPadding();
    }

    // Primary: blue gradient pill with a bright border. Secondary: dark translucent glass pill.
    private Button CreateButton(RectTransform parent, string name, string text, Vector2 position, float height, bool primary,
        Texture2D icon, UnityEngine.Events.UnityAction onClick)
    {
        int w = (int)ButtonWidth, h = (int)height;
        Texture2D tex = primary
            ? TitleArt.RoundedRect(w, h, h * 0.5f, new Color(0.22f, 0.50f, 1f, 1f), new Color(0.32f, 0.42f, 0.95f, 1f),
                new Color(0.80f, 0.90f, 1f, 0.8f), 2f, 0.65f, _owned)
            : TitleArt.RoundedRect(w, h, h * 0.5f, new Color(0.13f, 0.16f, 0.27f, 0.70f), new Color(0.11f, 0.13f, 0.23f, 0.70f),
                new Color(0.80f, 0.86f, 1f, 0.30f), 1.5f, 0.25f, _owned);

        Image image = CreateImage(parent, name, TitleArt.ToSprite(tex, _owned), Color.white, position, new Vector2(w, h));
        Button button = image.gameObject.AddComponent<Button>();
        ColorBlock colors = button.colors;
        colors.normalColor = new Color(0.92f, 0.92f, 0.92f, 1f);
        colors.highlightedColor = Color.white;
        colors.pressedColor = new Color(0.75f, 0.75f, 0.8f, 1f);
        colors.selectedColor = colors.normalColor;
        colors.disabledColor = new Color(0.5f, 0.5f, 0.55f, 0.6f);
        button.colors = colors;
        button.onClick.AddListener(() => GameSfx.Play(GameSfx.Sound.Click));
        button.onClick.AddListener(onClick);

        TextMeshProUGUI label = CreateText(image.rectTransform, "Label", text, primary ? 44f : 38f, FontStyles.Bold, Color.white, Vector2.zero, new Vector2(w, h));
        if (icon != null)
        {
            label.rectTransform.anchoredPosition = new Vector2(16f, 0f);
            // Same icon size and left inset on every button, whatever its height
            RawImage iconImage = CreateRaw(image.rectTransform, "Icon", icon, new Vector2(-w * 0.5f + 76f, 0f), new Vector2(40f, 40f));
            iconImage.color = new Color(1f, 1f, 1f, 0.95f);
        }
        return button;
    }
}
