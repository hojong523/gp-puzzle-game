using TMPro;
using UnityEngine;
using UnityEngine.UI;

// Title screen settings panel ('설정'): effect / music volume sliders and the screen mode, the same settings as the
// game scene's pause menu (GameSfx / GameMusic volumes are kept in PlayerPrefs, so both places stay in sync).
public partial class TitleScreenController
{
    private const float SettingsWidth = 900f, SettingsHeight = 520f;

    private GameObject _settingsPanel;
    private TextMeshProUGUI _sfxValue, _bgmValue, _screenModeLabel;
    private Slider _sfxSlider, _bgmSlider;
    private float _nextSfxPreview;

    private void OnClickSettings(bool show)
    {
        if (_settingsPanel == null)
            return;
        _settingsPanel.SetActive(show);
        if (show)
        {
            // Values may have changed in the game scene's pause menu.
            _sfxSlider.SetValueWithoutNotify(GameSfx.Volume);
            _bgmSlider.SetValueWithoutNotify(GameMusic.Volume);
            RefreshSettingsLabels();
        }
    }

    private void BuildSettingsPanel(RectTransform root)
    {
        Image overlay = CreateImage(root, "SettingsPanel", null, new Color(0.01f, 0.02f, 0.06f, 0.8f), Vector2.zero, Vector2.zero);
        Stretch(overlay.rectTransform);
        _settingsPanel = overlay.gameObject;

        Texture2D boxTex = TitleArt.RoundedRect((int)SettingsWidth, (int)SettingsHeight, 36f, new Color(0.13f, 0.16f, 0.26f, 0.92f),
            new Color(0.16f, 0.15f, 0.30f, 0.92f), new Color(0.6f, 0.75f, 1f, 0.55f), 2f, 0.3f, _owned);
        RectTransform box = CreateImage(overlay.rectTransform, "Box", TitleArt.ToSprite(boxTex, _owned), Color.white, Vector2.zero,
            new Vector2(SettingsWidth, SettingsHeight)).rectTransform;

        TextMeshProUGUI head = CreateText(box, "SettingsTitle", "설정", 56f, FontStyles.Bold, Color.white, new Vector2(0f, 190f), new Vector2(800f, 90f));
        ApplyGlow(head, new Color(accentColor.r, accentColor.g, accentColor.b, 0.6f), 0.4f);

        _sfxSlider = SettingsRow(box, "효과음", 85f, out _sfxValue);
        _sfxSlider.value = GameSfx.Volume;
        _sfxSlider.onValueChanged.AddListener(v =>
        {
            GameSfx.Volume = v;
            RefreshSettingsLabels();
            if (Time.unscaledTime > _nextSfxPreview)
            {
                _nextSfxPreview = Time.unscaledTime + 0.15f;
                GameSfx.Play(GameSfx.Sound.Click);
            }
        });
        _bgmSlider = SettingsRow(box, "배경음", 5f, out _bgmValue);
        _bgmSlider.value = GameMusic.Volume;
        _bgmSlider.onValueChanged.AddListener(v =>
        {
            GameMusic.Volume = v;
            RefreshSettingsLabels();
        });

        // Screen mode row: name | a translucent button with the current mode (click switches)
        TextMeshProUGUI name = CreateText(box, "ScreenName", "화면", 32f, FontStyles.Bold, Color.white, new Vector2(-280f, -75f), new Vector2(180f, 60f));
        name.alignment = TextAlignmentOptions.Left;
        Texture2D modeTex = TitleArt.RoundedRect(540, 60, 30f, new Color(1f, 1f, 1f, 0.10f), new Color(1f, 1f, 1f, 0.10f),
            new Color(0.8f, 0.86f, 1f, 0.35f), 1.5f, 0f, _owned);
        Image mode = CreateImage(box, "ScreenMode", TitleArt.ToSprite(modeTex, _owned), Color.white, new Vector2(90f, -75f), new Vector2(540f, 60f));
        Button modeButton = mode.gameObject.AddComponent<Button>();
        modeButton.onClick.AddListener(() =>
        {
            GameSfx.Play(GameSfx.Sound.Click);
            ToggleScreenMode();
        });
        _screenModeLabel = CreateText(mode.rectTransform, "Label", "", 26f, FontStyles.Normal, Color.white, Vector2.zero, new Vector2(540f, 60f));

        CreateButton(box, "CloseButton", "닫기", new Vector2(0f, -185f), 80f, false, null, () => OnClickSettings(false));
        RefreshSettingsLabels();
        _settingsPanel.SetActive(false);
    }

    // name (left) | slider | value (right), lined up with the screen mode button below
    private Slider SettingsRow(RectTransform box, string label, float y, out TextMeshProUGUI value)
    {
        TextMeshProUGUI name = CreateText(box, label + "Name", label, 32f, FontStyles.Bold, Color.white, new Vector2(-280f, y), new Vector2(180f, 60f));
        name.alignment = TextAlignmentOptions.Left;
        value = CreateText(box, label + "Value", "", 28f, FontStyles.Normal, new Color(0.88f, 0.91f, 0.98f, 1f), new Vector2(310f, y), new Vector2(100f, 60f));
        value.alignment = TextAlignmentOptions.Right;
        return UiSlider.Create(box, new Vector2(40f, y), new Vector2(440f, 32f));
    }

    private void ToggleScreenMode()
    {
        if (Screen.fullScreenMode == FullScreenMode.Windowed)
        {
            Resolution native = Screen.currentResolution;
            Screen.SetResolution(native.width, native.height, FullScreenMode.FullScreenWindow);
        }
        else
        {
            Screen.SetResolution(1280, 720, FullScreenMode.Windowed);
        }
        Invoke(nameof(RefreshSettingsLabels), 0.1f);      // the switch is applied at the end of the frame
    }

    private void RefreshSettingsLabels()
    {
        if (_sfxValue != null)
            _sfxValue.text = GameSfx.Volume <= 0.005f ? "끔" : $"{Mathf.RoundToInt(GameSfx.Volume * 100f)}%";
        if (_bgmValue != null)
            _bgmValue.text = GameMusic.Volume <= 0.005f ? "끔" : $"{Mathf.RoundToInt(GameMusic.Volume * 100f)}%";
        if (_screenModeLabel != null)
            _screenModeLabel.text = Screen.fullScreenMode == FullScreenMode.Windowed ? "창 모드  ·  눌러서 전체화면" : "전체화면  ·  눌러서 창 모드";
    }
}
