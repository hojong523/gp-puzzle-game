using System.Collections;
using System.Collections.Generic;
using System.Text;
using TMPro;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.SceneManagement;
using UnityEngine.UI;

// Game-feel features of the game scene, kept apart from StageUIManager.cs (cp949 file):
//   result popup: score line with the distance to the next star (hidden on failure), star-by-star animation,
//                 attempt count, 'AI 판단 보기' toggle, Target Zone flash on failure, keyboard shortcuts
//   pause menu (ESC), first-time tutorial on the first stage, controls hint, sound effects (GameSfx)
//   'stage select' instead of restart after the last stage
public partial class StageUIManager
{
    [Header("Game Feel")]
    [Tooltip("Show a one-line controls hint at the bottom-left.")]
    [SerializeField] private bool showControlsHint = true;
    [Tooltip("Show the 'AI 판단 보기' button on the result popup (per-object AI judgments after the result).")]
    [SerializeField] private bool showAiJudgmentButton = true;
    [Tooltip("Show the short tutorial the first time the first stage is played.")]
    [SerializeField] private bool showTutorial = true;

    private const string TutorialSeenKey = "TutorialSeen";
    private static readonly float[] StarThresholds = { 0f, 60f, 85f };   // total score needed for 1 / 2 / 3 stars (server rule)

    private RectTransform _overlayRoot;
    private GameObject _pausePanel, _tutorialPanel;
    private TextMeshProUGUI _volumeLabel;
    private Button _aiButton;
    private TextMeshProUGUI _aiButtonLabel;
    private string _resultReasoning;
    private bool _showingAi;
    private Coroutine _starRoutine, _zoneFlash;
    private StageData _attemptStage;
    private int _attempts;
    private int _lastPlacedCount = -1;
    private const float ControlsHintWidth = 600f;
    private const float ControlsHintHeight = 64f;
    // Outer margin of the HUD on every screen edge (the text backdrops add 14 px left and 7 px top/bottom around the text).
    private const float EdgeMargin = 24f;
    private TextMeshProUGUI _controlsHint;
    private float _nextHintLayout;

    // Name tooltip (inventory slots and obstacles on the table)
    private Canvas _overlayCanvas;
    private RectTransform _tooltip;
    private TextMeshProUGUI _tooltipText;
    private Image _reasoningBackdrop;
    private string _reasoningBackdropText;
    private readonly List<RaycastResult> _uiHits = new List<RaycastResult>();
    private int _obstacleMask;

    // ---------------- Setup (called from Start) ----------------
    private void SetupGameFeatures()
    {
        Canvas canvas = submitButton != null ? submitButton.GetComponentInParent<Canvas>() : FindFirstObjectByType<Canvas>();
        if (canvas == null)
            return;
        _overlayRoot = (RectTransform)canvas.rootCanvas.transform;
        _overlayCanvas = canvas.rootCanvas;

        if (submitButton != null)
            submitButton.onClick.AddListener(OnSubmitPressed);

        if (showControlsHint)
        {
            // Two short lines at the bottom-left; the width is clamped to stay left of the inventory (UpdateControlsHint).
            _controlsHint = CreateLabel("ControlsHint", new Vector2(0f, 0f), new Vector2(EdgeMargin + 14f, EdgeMargin + 7f), new Vector2(ControlsHintWidth, ControlsHintHeight), 22f,
                TextAlignmentOptions.BottomLeft);
            if (_controlsHint != null)
            {
                _controlsHint.fontStyle = FontStyles.Bold;
                _controlsHint.color = Color.white;
                _controlsHint.textWrappingMode = TextWrappingModes.NoWrap;   // shrink to fit instead of breaking a line
                _controlsHint.enableAutoSizing = true;
                _controlsHint.fontSizeMin = 14f;
                _controlsHint.fontSizeMax = 22f;
                _controlsHint.text = "왼쪽 클릭: 끌어 놓기 · Q/E·휠: 회전 · 오른쪽 클릭: 회수\nEnter: 배치 · Ctrl+Z: 되돌리기 · R: 배치 초기화 · ESC: 메뉴";
            }
        }

        // After the last stage: '마치기' opens the end screen (StageUIManager.Ending.cs) instead of restarting from stage 1.
        if (restartButton != null)
        {
            restartButton.onClick.RemoveAllListeners();
            restartButton.onClick.AddListener(() => ShowEnding(true));
            TextMeshProUGUI label = restartButton.GetComponentInChildren<TextMeshProUGUI>(true);
            if (label != null)
            {
                // The scene's button is narrow: keep the label on one line and shrink it to fit.
                label.textWrappingMode = TextWrappingModes.NoWrap;
                label.enableAutoSizing = true;
                label.fontSizeMax = label.fontSize;
                label.fontSizeMin = 10f;
                label.text = "마치기";
            }
        }

        ApplyReadableText();
        BuildAiJudgmentButton();
        _pausePanel = BuildPauseMenu();
        _tutorialPanel = BuildTutorial();
        BuildTooltip();
        SetupPolish();      // StageUIManager.Polish.cs
    }

    // ---------------- Readability ----------------
    // White HUD text sits straight on the room and table: a dark outline keeps it readable on light walls.
    // White HUD text sits straight on the light room: thicker strokes, a thin dark edge and a dark panel behind it.
    private readonly List<KeyValuePair<TextMeshProUGUI, Image>> _hudBackdrops = new List<KeyValuePair<TextMeshProUGUI, Image>>();
    private float _nextBackdropLayout;

    private void ApplyReadableText()
    {
        if (stageText != null)
            stageText.rectTransform.anchoredPosition = new Vector2(EdgeMargin + 14f, -(EdgeMargin + 7f));
        Thicken(stageText);
        Thicken(statusText);
        Thicken(_controlsHint);
        AddBackdrop(stageText);
        AddBackdrop(statusText);
        AddBackdrop(_controlsHint);
        if (titleButton != null)
        {
            Image bg = titleButton.GetComponent<Image>();
            if (bg != null) bg.color = new Color(0.05f, 0.07f, 0.12f, 0.72f);
            Thicken(titleButton.GetComponentInChildren<TextMeshProUGUI>(true));
        }
        if (scoreText != null)
            scoreText.color = new Color(0.93f, 0.95f, 1f, 1f);    // was gray on the popup
    }

    private static void Thicken(TextMeshProUGUI label)
    {
        if (label == null)
            return;
        Material m = label.fontMaterial;                  // instantiates a material for this label only
        m.SetFloat(ShaderUtilities.ID_FaceDilate, 0.2f);  // the outline eats into the face; dilate it back
        label.outlineWidth = 0.15f;
        label.outlineColor = new Color32(10, 14, 26, 255);
    }

    private void AddBackdrop(TextMeshProUGUI label)
    {
        if (label == null)
            return;
        var go = new GameObject(label.name + "Backdrop", typeof(RectTransform));
        go.layer = label.gameObject.layer;
        go.transform.SetParent(label.transform.parent, false);
        go.transform.SetSiblingIndex(label.transform.GetSiblingIndex());    // drawn just before the text
        Image image = go.AddComponent<Image>();
        image.color = new Color(0.03f, 0.05f, 0.1f, 0.55f);
        image.raycastTarget = false;
        image.enabled = false;
        _hudBackdrops.Add(new KeyValuePair<TextMeshProUGUI, Image>(label, image));
    }

    // Fits each HUD backdrop to its text (text, size and visibility change with the stage and the window).
    private void UpdateHudBackdrops()
    {
        if (Time.unscaledTime < _nextBackdropLayout)
            return;
        _nextBackdropLayout = Time.unscaledTime + 0.2f;
        foreach (KeyValuePair<TextMeshProUGUI, Image> pair in _hudBackdrops)
        {
            TextMeshProUGUI label = pair.Key;
            Image back = pair.Value;
            if (label == null || back == null)
                continue;
            bool show = label.isActiveAndEnabled && !string.IsNullOrWhiteSpace(label.text);
            back.enabled = show;
            if (!show)
                continue;
            label.ForceMeshUpdate();
            Bounds bounds = label.textBounds;
            RectTransform text = label.rectTransform, rt = back.rectTransform;
            rt.anchorMin = text.anchorMin;
            rt.anchorMax = text.anchorMax;
            rt.pivot = new Vector2(0.5f, 0.5f);
            // textBounds are relative to the text's pivot; both rects use the same point anchor.
            rt.anchoredPosition = text.anchoredPosition + (Vector2)bounds.center;
            rt.sizeDelta = (Vector2)bounds.size + new Vector2(28f, 14f);
        }
    }

    // ---------------- Per frame (called from Update) ----------------
    private void UpdateGameFeatures()
    {
        UpdateTooltip();
        UpdateControlsHint();
        UpdateReasoningBackdrop();
        UpdateHudBackdrops();

        // New stage: reset the attempt counter, show the tutorial once on the first stage.
        StageData stage = inventoryManager != null ? inventoryManager.CurrentStageData : null;
        if (stage != _attemptStage)
        {
            _attemptStage = stage;
            _attempts = 0;
            _lastPlacedCount = -1;      // clearing the previous stage's obstacles is not a 'remove' sound
            if (showTutorial && stage != null && inventoryManager.CurrentStageNumber == 1 && PlayerPrefs.GetInt(TutorialSeenKey, 0) == 0)
                ShowTutorial(true);
            ShowStageBanner(stage);
        }

        // Placement sounds (count goes up = placed, down = removed)
        int placed = inventoryManager != null ? inventoryManager.PlacedObstacleCount : 0;
        if (_lastPlacedCount >= 0 && placed != _lastPlacedCount)
            GameSfx.Play(placed > _lastPlacedCount ? GameSfx.Sound.Place : GameSfx.Sound.Remove);
        _lastPlacedCount = placed;

        bool popupOpen = resultPopupRoot != null && resultPopupRoot.activeSelf;
        if (Input.GetKeyDown(KeyCode.Escape))
        {
            if (_tutorialPanel != null && _tutorialPanel.activeSelf) ShowTutorial(false);
            else if (_pausePanel != null && _pausePanel.activeSelf) ShowPause(false);
            else if (popupOpen && IsUsable(retryButton)) retryButton.onClick.Invoke();   // result popup: ESC closes it = retry
            else if (!IsLocked && !popupOpen) ShowPause(true);
        }

        bool enter = Input.GetKeyDown(KeyCode.Return) || Input.GetKeyDown(KeyCode.KeypadEnter);
        bool overlayOpen = (_pausePanel != null && _pausePanel.activeSelf) || (_tutorialPanel != null && _tutorialPanel.activeSelf) ||
                           (_endingPanel != null && _endingPanel.activeSelf);

        // During play: Enter = submit (the same as the submit button; skipped when the EventSystem already submits it
        // because the button is selected, so it is never sent twice).
        if (enter && !popupOpen && !overlayOpen && !IsLocked && IsUsable(submitButton) &&
            (EventSystem.current == null || EventSystem.current.currentSelectedGameObject != submitButton.gameObject))
        {
            submitButton.onClick.Invoke();
        }
        // During play: Ctrl+Z = undo, R = reset placements (not while dragging an object).
        else if (!popupOpen && !overlayOpen && !IsLocked && !Input.GetMouseButton(0))
        {
            bool ctrl = Input.GetKey(KeyCode.LeftControl) || Input.GetKey(KeyCode.RightControl) ||
                        Input.GetKey(KeyCode.LeftCommand) || Input.GetKey(KeyCode.RightCommand);
            if (ctrl && Input.GetKeyDown(KeyCode.Z) && IsUsable(undoButton))
                undoButton.onClick.Invoke();
            else if (!ctrl && Input.GetKeyDown(KeyCode.R) && IsUsable(resetPlacementsButton))
                resetPlacementsButton.onClick.Invoke();
        }
        // Result popup shortcuts: Enter = next (or the end screen / retry), R or ESC = retry
        else if (popupOpen && !overlayOpen)
        {
            if (enter)
            {
                Button target = IsUsable(nextButton) ? nextButton : IsUsable(restartButton) ? restartButton : retryButton;
                if (IsUsable(target)) target.onClick.Invoke();
            }
            else if (Input.GetKeyDown(KeyCode.R) && IsUsable(retryButton))
            {
                retryButton.onClick.Invoke();
            }
        }
    }

    private static bool IsUsable(Button b)
    {
        return b != null && b.gameObject.activeInHierarchy && b.interactable;
    }

    private void OnSubmitPressed()
    {
        _attempts++;
        GameSfx.Play(GameSfx.Sound.Submit);
    }

    // ---------------- Result popup ----------------
    // Called at the end of ShowResultPopup.
    private void OnResultShown(bool finalClear, int stars, float totalScore)
    {
        SoftenResultTitle();
        StageData stage = inventoryManager != null ? inventoryManager.CurrentStageData : null;
        if (finalClear)
            StageProgress.RecordAttempts(stage, _attempts);

        if (scoreText != null)
        {
            scoreText.enableAutoSizing = true;
            scoreText.fontSizeMin = 14f;
            if (finalClear)
            {
                string next = stars >= 3 ? "최고 등급!" : $"다음 별까지 {Mathf.Max(0.1f, StarThresholds[stars] - totalScore):F1}점";
                int best = StageProgress.GetBestAttempts(stage);
                int tries = Mathf.Max(1, _attempts);
                scoreText.textWrappingMode = TextWrappingModes.NoWrap;
                scoreText.text = $"점수 {totalScore:F1} / 100  ·  {next}  ·  시도 {tries}회" + (best > 0 && best < tries ? $" (최소 {best}회)" : "");
            }
            else
            {
                // The score of a spot outside the zone is not meaningful to the player; show only the outcome.
                bool noSafe = webSocketClient != null && webSocketClient.LastNoSafePlacement;
                scoreText.text = noSafe ? "안전한 자리가 없어 컵을 놓지 않았습니다" : "목표 구역에 도달하지 못했습니다";
            }
        }

        if (starsText != null)
        {
            if (_starRoutine != null) StopCoroutine(_starRoutine);
            _starRoutine = StartCoroutine(RevealStars(finalClear ? stars : 0));
        }

        GameSfx.Play(finalClear ? GameSfx.Sound.Success : GameSfx.Sound.Fail);
        if (!finalClear)
            FlashTargetZone();
        else
            CelebrateTargetZone();          // StageUIManager.Polish.cs

        if (finalClear && reasoningText != null)
        {
            string breakdown = DescribeScoreBreakdown();
            if (breakdown.Length > 0)
                reasoningText.text = (reasoningText.text ?? "").TrimEnd() + "\n" + breakdown;
        }
        _resultReasoning = reasoningText != null ? reasoningText.text : "";
        _showingAi = false;
        AiJudgmentOverlay.Hide();
        PlacementWebSocketClient.AiJudgment[] judgments = webSocketClient != null ? webSocketClient.LastAiJudgments : null;
        if (_aiButton != null)
        {
            _aiButton.gameObject.SetActive(showAiJudgmentButton && judgments != null && judgments.Length > 0);
            _aiButtonLabel.text = "AI 판단 보기";
        }
    }

    // Points per item from the server (additive scoring), e.g. "목표 구역 28/30 · 맥락 6/20", plus the item that lost the most.
    // Empty when the server did not send a breakdown (other scoring modes).
    private string DescribeScoreBreakdown()
    {
        PlacementWebSocketClient.ScoreItem[] items = webSocketClient != null ? webSocketClient.LastScoreBreakdown : null;
        if (items == null || items.Length == 0)
            return "";
        var sb = new StringBuilder("• 항목별 점수\n");
        PlacementWebSocketClient.ScoreItem worst = null;
        int perRow = items.Length > 3 ? (items.Length + 1) / 2 : items.Length;
        for (int i = 0; i < items.Length; i++)
        {
            PlacementWebSocketClient.ScoreItem item = items[i];
            if (i > 0) sb.Append(i % perRow == 0 ? "\n" : " · ");
            sb.Append($"{item.label} {item.points:0.#}/{item.max:0}");
            if (worst == null || item.max - item.points > worst.max - worst.points)
                worst = item;
        }
        if (worst != null && worst.max - worst.points >= 1f)
            sb.Append($"\n가장 많이 잃은 항목: {worst.label} (-{worst.max - worst.points:0.#}점)");
        return sb.ToString();
    }

    // Called at the end of ShowSubmitFailedPopup.
    private void OnSubmitFailedShown()
    {
        SoftenResultTitle();
        if (_aiButton != null)
            _aiButton.gameObject.SetActive(false);
        GameSfx.Play(GameSfx.Sound.Fail);
    }

    private IEnumerator RevealStars(int stars)
    {
        const string on = "★", off = "☆";
        starsText.text = off + off + off;
        RectTransform rt = starsText.rectTransform;
        for (int i = 0; i < stars; i++)
        {
            yield return new WaitForSecondsRealtime(i == 0 ? 0.35f : 0.28f);
            var sb = new StringBuilder();
            for (int k = 0; k < 3; k++)
                sb.Append(k <= i ? on : off);
            starsText.text = sb.ToString();
            GameSfx.Play(GameSfx.Sound.Star);

            for (float t = 0f; t < 0.18f; t += Time.unscaledDeltaTime)
            {
                rt.localScale = Vector3.one * (1f + 0.25f * Mathf.Sin(t / 0.18f * Mathf.PI));
                yield return null;
            }
            rt.localScale = Vector3.one;
        }
        _starRoutine = null;
    }

    // A failed result briefly flashes the Target Zone red so the player sees where the cup had to go.
    private void FlashTargetZone()
    {
        TargetZone zone = FindFirstObjectByType<TargetZone>();
        if (zone == null)
            return;
        if (_zoneFlash != null) StopCoroutine(_zoneFlash);
        _zoneFlash = StartCoroutine(FlashZone(zone));
    }

    private IEnumerator FlashZone(TargetZone zone)
    {
        Color original = zone.fillColor;
        Color alert = new Color(1f, 0.3f, 0.25f, Mathf.Max(0.45f, original.a));
        for (int i = 0; i < 3; i++)
        {
            zone.fillColor = alert;
            yield return new WaitForSecondsRealtime(0.25f);
            zone.fillColor = original;
            yield return new WaitForSecondsRealtime(0.2f);
        }
        _zoneFlash = null;
    }

    // Panel behind the result text under the popup (target / hint / overall lines, or the AI judgments), in the popup's
    // colour, so it reads on the table. Resized whenever the text changes.
    private void UpdateReasoningBackdrop()
    {
        if (reasoningText == null)
            return;
        if (_reasoningBackdrop == null)
        {
            var go = new GameObject("ReasoningBackdrop", typeof(RectTransform));
            go.layer = reasoningText.gameObject.layer;
            go.transform.SetParent(reasoningText.transform.parent, false);
            go.transform.SetSiblingIndex(reasoningText.transform.GetSiblingIndex());    // drawn just before the text
            _reasoningBackdrop = go.AddComponent<Image>();
            _reasoningBackdrop.raycastTarget = false;
            Image popupPanel = titleText != null && titleText.transform.parent != null ? titleText.transform.parent.GetComponent<Image>() : null;
            // Opaque, in the result box colour: the table overlay (AI 판단 보기) must not show through the text.
            _reasoningBackdrop.color = new Color(0.12f, 0.15f, 0.25f, 1f);
            _reasoningBackdropText = null;
        }

        bool show = reasoningText.isActiveAndEnabled && !string.IsNullOrWhiteSpace(reasoningText.text);
        _reasoningBackdrop.enabled = show;
        if (!show || reasoningText.text == _reasoningBackdropText)
            return;
        if (!reasoningText.text.Contains("<indent"))
            reasoningText.text = HangBullets(reasoningText.text);
        LayoutReasoningText();
        _reasoningBackdropText = reasoningText.text;

        reasoningText.ForceMeshUpdate();
        Bounds bounds = reasoningText.textBounds;              // local space of the text, origin at its pivot
        RectTransform text = reasoningText.rectTransform, back = _reasoningBackdrop.rectTransform;
        back.anchorMin = text.anchorMin;
        back.anchorMax = text.anchorMax;
        back.pivot = new Vector2(0.5f, 0.5f);
        // Same centre as the text rect (the popup's centre), as wide as the text rect plus padding (at least the popup's
        // width, LayoutReasoningText), as tall as the text.
        back.anchoredPosition = new Vector2(text.anchoredPosition.x, text.anchoredPosition.y + bounds.center.y);
        back.sizeDelta = new Vector2(text.rect.width + 2f * ReasoningPadX, bounds.size.y + 32f);
    }

    // Bullet lines ("• ...") get a hanging indent so a wrapped line starts under the text, not under the bullet.
    // The indent runs on through the bullet's follow-up lines until the next bullet or a blank line.
    private static string HangBullets(string text)
    {
        if (string.IsNullOrEmpty(text))
            return text;
        string[] lines = text.Replace("\r", "").Split('\n');
        var output = new List<string>(lines.Length);
        bool open = false;
        foreach (string raw in lines)
        {
            string line = raw.Trim();
            // TMP fixes a line's start position when the line begins, so the indent must be closed before the
            // line break; closing it at the start of the next line would push that line's bullet in as well.
            if (open && (line.StartsWith("•") || line.Length == 0))
            {
                output[output.Count - 1] += "</indent>";
                open = false;
            }
            if (line.StartsWith("•"))
            {
                output.Add("•<indent=1em>" + line.Substring(1).TrimStart());
                open = true;
            }
            else
            {
                output.Add(line);
            }
        }
        if (open)
            output[output.Count - 1] += "</indent>";
        return string.Join("\n", output);
    }

    // The result text hangs below the popup: left-aligned, as wide as its longest line (up to the scene width), and
    // the font shrinks a little when the text would run past the bottom of the screen (long AI judgment lists).
    private float _reasoningMaxWidth, _reasoningFontSize;
    private const float ReasoningPadX = 28f;

    private void LayoutReasoningText()
    {
        RectTransform text = reasoningText.rectTransform;
        RectTransform popup = text.parent as RectTransform;
        if (popup == null || _overlayRoot == null)
            return;
        if (_reasoningMaxWidth <= 0f)
        {
            _reasoningMaxWidth = Mathf.Max(text.sizeDelta.x, 600f);
            _reasoningFontSize = reasoningText.fontSize;
        }
        reasoningText.enableAutoSizing = false;
        reasoningText.textWrappingMode = TextWrappingModes.Normal;
        reasoningText.alignment = TextAlignmentOptions.TopLeft;

        float top = popup.rect.height * 0.5f + 16f;
        float available = Mathf.Max(120f, _overlayRoot.rect.height * 0.5f - popup.rect.height * 0.5f - 16f - 20f);
        reasoningText.fontSize = _reasoningFontSize;
        Vector2 size = reasoningText.GetPreferredValues(reasoningText.text, _reasoningMaxWidth, 0f);
        while (size.y > available && reasoningText.fontSize > 16f)
        {
            reasoningText.fontSize -= 1f;
            size = reasoningText.GetPreferredValues(reasoningText.text, _reasoningMaxWidth, 0f);
        }

        text.anchorMin = text.anchorMax = new Vector2(0.5f, 0.5f);
        text.pivot = new Vector2(0.5f, 1f);
        text.anchoredPosition = new Vector2(0f, -top);
        // At least the popup's inner width, so the backdrop below lines up with the popup's edges.
        float width = Mathf.Min(_reasoningMaxWidth, Mathf.Max(size.x + 4f, popup.rect.width - 2f * ReasoningPadX));
        text.sizeDelta = new Vector2(width, Mathf.Max(size.y, 10f));
    }

    private void BuildAiJudgmentButton()
    {
        if (resultPopupRoot == null)
            return;
        RectTransform popup = resultPopupRoot.transform as RectTransform;
        if (popup == null)
            return;

        _aiButton = CreatePanelButton(popup, "AiJudgmentButton", "AI 판단 보기", new Vector2(1f, 1f), new Vector2(-10f, -10f), new Vector2(180f, 46f), 21f,
            ToggleAiJudgments);
        _aiButtonLabel = _aiButton.GetComponentInChildren<TextMeshProUGUI>();
        _aiButton.gameObject.SetActive(false);
    }

    private void ToggleAiJudgments()
    {
        if (reasoningText == null)
            return;
        _showingAi = !_showingAi;
        reasoningText.text = _showingAi ? DescribeAiJudgments() : _resultReasoning;
        _aiButtonLabel.text = _showingAi ? "결과 보기" : "AI 판단 보기";
        // 테이블 위에 서버 규칙을 그린다 (정책 거리 원, 작업 공간, 후보 자리 점수). 결과 창이 닫히면 사라진다.
        AiJudgmentOverlay.SetVisible(_showingAi, webSocketClient != null ? webSocketClient.LastOverlay : null, resultPopupRoot);
        GameSfx.Play(GameSfx.Sound.Click);
    }

    private string DescribeAiJudgments()
    {
        var sb = new StringBuilder("AI가 판단한 물건별 위험과 필요한 공간\n");
        foreach (PlacementWebSocketClient.AiJudgment j in webSocketClient.LastAiJudgments)
        {
            string risk = LevelLabel(j.risk);
            string kind = string.IsNullOrEmpty(j.hazardType) || j.hazardType == "없음" ? "" : $"{j.hazardType} ";
            string need = j.clearanceMeters > 0f ? $"컵과 {j.clearanceMeters:0.0} m 이상" : "가까워도 괜찮음";
            string work = j.workArea == "large" ? " · 앞 공간 넓게" : j.workArea == "small" ? " · 앞 공간 조금" : "";
            string near = j.relation == "nearby" ? " · 함께 쓰니 가까이" : "";
            if (j.contextFit == "attract_close") near = " · 함께 써서 바로 옆";
            else if (j.contextFit == "attract_reach") near = " · 함께 써서 손 닿는 곳";
            else if (j.contextFit == "avoid") near = " · 이 상황에선 떨어뜨림";
            sb.Append($"\n• {j.displayName}: {kind}위험 {risk} · {need}");
            string extra = (work + near).TrimStart(' ', '·');
            if (extra.Length > 0)
                sb.Append($"\n{extra.Trim()}");
        }
        string edge = webSocketClient.LastEdgeSensitivity;
        if (!string.IsNullOrEmpty(edge))
            sb.Append($"\n• 컵: 테이블 가장자리 위험 {LevelLabel(edge)}");
        PlacementWebSocketClient.Overlay overlay = webSocketClient.LastOverlay;
        if (overlay != null && overlay.candidates != null && overlay.candidates.Length > 0)
        {
            sb.Append("\n\n테이블 표시");
            if (overlay.policyDistance > 0f)
                sb.Append($"\n• 빨간 원: 전기 물건에서 {overlay.policyDistance:0.0} m (안에는 컵을 놓지 않음)");
            sb.Append("\n• 주황 원: 필요 거리 · 파란 칸: 작업 공간");
            sb.Append("\n• 점: 후보 자리 (숫자 = 총점, 회색 = 제외, 흰 테 = 선택)");
        }
        return sb.ToString();
    }

    // ---------------- Waiting progress ----------------
    // The server reports when each of the three judgments (risk / context / work area) is done while the first
    // submit waits for the LLM (resubmits reuse the cached judgment and send nothing). The waiting text follows it.
    private readonly HashSet<string> _doneJudgments = new HashSet<string>();

    public void ShowJudgmentProgress(string stage)
    {
        if (stage == "start")
            _doneJudgments.Clear();
        else
            _doneJudgments.Add(stage);
        if (_doneJudgments.Contains("risk") && _doneJudgments.Contains("context") && _doneJudgments.Contains("work"))
        {
            ShowStatus("AI가 판단을 마치고 컵을 놓을 자리를 고르고 있습니다");
            return;
        }
        // Two lines: the header (with the waiting dots) and a smaller line with the three judgments, done ones in green.
        string Step(string key, string label) => _doneJudgments.Contains(key) ? $"<color=#9BE8A6>{label} 완료</color>" : $"{label} 판단 중";
        ShowStatus($"AI가 장면을 판단하고 있습니다\n<size=72%>{Step("risk", "위험")}  ·  {Step("context", "맥락")}  ·  {Step("work", "작업 공간")}</size>");
    }

    private static string LevelLabel(string level)
    {
        return level == "high" ? "높음" : level == "medium" ? "중간" : "낮음";
    }

    // ---------------- Pause menu ----------------
    // Pause menu laid out top-down on one spacing rule: title, the actions (same size, 12 px apart), a divider, then the
    // settings as rows of 'label | control | value' (sound sliders, screen mode), with equal top and bottom padding.
    private const float MenuWidth = 560f, MenuPad = 40f, MenuButtonHeight = 60f, MenuGap = 12f, MenuRowHeight = 46f;

    private GameObject BuildPauseMenu()
    {
        RectTransform panel = CreateOverlay("PauseMenu");
        if (panel == null)
            return null;
        bool hasTitle = Application.CanStreamedLevelBeLoaded(titleSceneName);
        int buttons = hasTitle ? 5 : 3;
        float height = MenuPad + 56f + 24f + buttons * MenuButtonHeight + (buttons - 1) * MenuGap + 28f + 1f + 22f
                       + 3 * MenuRowHeight + 2 * MenuGap + MenuPad;
        RectTransform box = CreateBox(panel, new Vector2(MenuWidth, height));
        float contentWidth = MenuWidth - 2f * 60f;
        float y = height * 0.5f - MenuPad;                       // running top edge

        CreateBoxText(box, "일시정지", 42f, FontStyles.Bold, new Vector2(0f, y - 28f), new Vector2(contentWidth, 56f));
        y -= 56f + 24f;

        void Action(string name, string label, UnityEngine.Events.UnityAction onClick)
        {
            CreatePanelButton(box, name, label, new Vector2(0.5f, 0.5f), new Vector2(0f, y - MenuButtonHeight * 0.5f),
                new Vector2(contentWidth, MenuButtonHeight), 26f, onClick);
            y -= MenuButtonHeight + MenuGap;
        }
        Action("Resume", "계속하기", () => ShowPause(false));
        Action("Replace", "다시 배치하기", () =>
        {
            ShowPause(false);
            OnClickResetPlacements();
        });
        Action("HowTo", "게임 방법", () =>
        {
            ShowPause(false);
            ShowTutorial(true);
        });
        if (hasTitle)
        {
            Action("StageSelect", "스테이지 선택", GoToStageSelect);
            Action("Title", "타이틀로", OnClickTitle);
        }
        y += MenuGap;

        // Divider between the actions and the settings
        y -= 28f;
        var line = new GameObject("Divider", typeof(RectTransform), typeof(Image));
        line.transform.SetParent(box, false);
        ((RectTransform)line.transform).sizeDelta = new Vector2(contentWidth, 1f);
        ((RectTransform)line.transform).anchoredPosition = new Vector2(0f, y);
        line.GetComponent<Image>().color = new Color(1f, 1f, 1f, 0.18f);
        line.GetComponent<Image>().raycastTarget = false;
        y -= 1f + 22f;

        float left = -contentWidth * 0.5f;
        _volumeLabel = SettingRow(box, "효과음", left, contentWidth, ref y, out Slider sfx);
        sfx.value = GameSfx.Volume;
        sfx.onValueChanged.AddListener(v =>
        {
            GameSfx.Volume = v;
            RefreshVolumeLabel();
            if (Time.unscaledTime > _nextVolumeClick)       // short preview click while dragging
            {
                _nextVolumeClick = Time.unscaledTime + 0.15f;
                GameSfx.Play(GameSfx.Sound.Click);
            }
        });
        _musicLabel = SettingRow(box, "배경음", left, contentWidth, ref y, out Slider bgm);
        bgm.value = GameMusic.Volume;
        bgm.onValueChanged.AddListener(v =>
        {
            GameMusic.Volume = v;
            RefreshVolumeLabel();
        });

        // Screen mode: label | a button showing the current mode (click switches)
        float rowY = y - MenuRowHeight * 0.5f;
        TextMeshProUGUI screenName = CreateBoxText(box, "화면", 24f, FontStyles.Bold, new Vector2(left + 50f, rowY), new Vector2(100f, MenuRowHeight));
        screenName.alignment = TextAlignmentOptions.Left;
        Button screen = CreatePanelButton(box, "ScreenMode", "", new Vector2(0.5f, 0.5f), new Vector2(left + 110f + (contentWidth - 110f) * 0.5f, rowY),
            new Vector2(contentWidth - 110f, MenuRowHeight - 4f), 22f, ToggleScreenMode);
        screen.GetComponent<Image>().color = new Color(1f, 1f, 1f, 0.12f);
        _screenLabel = screen.GetComponentInChildren<TextMeshProUGUI>();
        RefreshVolumeLabel();

        panel.gameObject.SetActive(false);
        return panel.gameObject;
    }

    private float _nextVolumeClick;

    // One settings row: name at the left, a slider in the middle, the value at the right. Returns the value label.
    private TextMeshProUGUI SettingRow(RectTransform box, string name, float left, float width, ref float y, out Slider slider)
    {
        float rowY = y - MenuRowHeight * 0.5f;
        TextMeshProUGUI label = CreateBoxText(box, name, 24f, FontStyles.Bold, new Vector2(left + 50f, rowY), new Vector2(100f, MenuRowHeight));
        label.alignment = TextAlignmentOptions.Left;
        TextMeshProUGUI value = CreateBoxText(box, "", 22f, FontStyles.Normal, new Vector2(-left - 35f, rowY), new Vector2(70f, MenuRowHeight));
        value.alignment = TextAlignmentOptions.Right;
        float sliderWidth = width - 110f - 84f;
        slider = UiSlider.Create(box, new Vector2(left + 110f + sliderWidth * 0.5f, rowY), new Vector2(sliderWidth, 28f));
        y -= MenuRowHeight + MenuGap;
        return value;
    }

    private void ShowPause(bool show)
    {
        if (_pausePanel == null)
            return;
        _pausePanel.SetActive(show);
        SetInputLock(show);
        GameSfx.Play(GameSfx.Sound.Click);
    }

    private TextMeshProUGUI _musicLabel, _screenLabel;

    // Full screen (borderless, desktop resolution) <-> a 1280x720 window. The switch is applied at the end of the
    // frame, so the label is refreshed a couple of frames later.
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
        GameSfx.Play(GameSfx.Sound.Click);
        StartCoroutine(RefreshLabelsLater());
    }

    private IEnumerator RefreshLabelsLater()
    {
        yield return null;
        yield return null;
        RefreshVolumeLabel();
    }

    private void RefreshVolumeLabel()
    {
        if (_volumeLabel != null)
            _volumeLabel.text = GameSfx.Volume <= 0.005f ? "끔" : $"{Mathf.RoundToInt(GameSfx.Volume * 100f)}%";
        if (_screenLabel != null)
            _screenLabel.text = Screen.fullScreenMode == FullScreenMode.Windowed ? "창 모드  ·  눌러서 전체화면" : "전체화면  ·  눌러서 창 모드";
        if (_musicLabel != null)
            _musicLabel.text = GameMusic.Volume <= 0.005f ? "끔" : $"{Mathf.RoundToInt(GameMusic.Volume * 100f)}%";
    }

    private void GoToStageSelect()
    {
        StageSelection.OpenStageSelect = true;
        SetInputLock(false);
        SceneManager.LoadScene(titleSceneName);
    }

    // ---------------- Tutorial ----------------
    private GameObject BuildTutorial()
    {
        RectTransform panel = CreateOverlay("Tutorial");
        if (panel == null)
            return null;
        RectTransform box = CreateBox(panel, new Vector2(1000f, 640f));
        CreateBoxText(box, "AI 컵 배치 퍼즐 플레이 방법", 40f, FontStyles.Bold, new Vector2(0f, 255f), new Vector2(920f, 64f));
        const string gap = "\n<size=45%> </size>\n";
        TextMeshProUGUI body = CreateBoxText(box,
            "1. <indent=1.4em>아래 인벤토리의 물건을 끌어 테이블 위에 놓으세요.\n" +
            "지급된 물건은 모두 놓아야 합니다.\n" +
            "끄는 중에는 Q/E 키나 마우스 휠로 돌릴 수 있습니다.</indent>" + gap +
            "2. <indent=1.4em>배치 버튼을 누르면 AI가 물건들을 살펴보고\n" +
            "커피컵을 놓을 자리를 정합니다.</indent>" + gap +
            "3. <indent=1.4em>컵이 초록색 목표 구역 안에 놓이면 성공!\n" +
            "위험한 물건이 구역 가까이 있으면\n" +
            "AI가 컵을 다른 곳에 둡니다.</indent>" + gap +
            "위험한 물건을 구역에서 멀리 둘수록 별을 더 받습니다.",
            26f, FontStyles.Normal, new Vector2(0f, 0f), new Vector2(900f, 420f));
        body.alignment = TextAlignmentOptions.TopLeft;
        CreatePanelButton(box, "Close", "시작하기", new Vector2(0.5f, 0.5f), new Vector2(0f, -255f), new Vector2(300f, 68f), 28f, () => ShowTutorial(false));
        panel.gameObject.SetActive(false);
        return panel.gameObject;
    }

    private void ShowTutorial(bool show)
    {
        if (_tutorialPanel == null)
            return;
        _tutorialPanel.SetActive(show);
        SetInputLock(show);
        if (!show)
        {
            PlayerPrefs.SetInt(TutorialSeenKey, 1);
            PlayerPrefs.Save();
        }
    }

    // Keeps the controls hint left of the inventory slots, whatever the screen size or inventory position.
    private void UpdateControlsHint()
    {
        if (_controlsHint == null || _overlayRoot == null || Time.unscaledTime < _nextHintLayout)
            return;
        _nextHintLayout = Time.unscaledTime + 0.5f;

        float width = ControlsHintWidth;
        InventorySlotUI slot = FindFirstObjectByType<InventorySlotUI>();
        RectTransform container = slot != null ? slot.transform.parent as RectTransform : null;
        if (container != null)
        {
            var corners = new Vector3[4];
            container.GetWorldCorners(corners);
            Camera uiCamera = _overlayCanvas != null && _overlayCanvas.renderMode != RenderMode.ScreenSpaceOverlay ? _overlayCanvas.worldCamera : null;
            Vector2 screen = RectTransformUtility.WorldToScreenPoint(uiCamera, corners[0]);
            if (RectTransformUtility.ScreenPointToLocalPointInRectangle(_overlayRoot, screen, uiCamera, out Vector2 local))
            {
                float hintLeft = _overlayRoot.rect.xMin + EdgeMargin + 14f;
                width = Mathf.Clamp(local.x - hintLeft - 24f, 160f, ControlsHintWidth);
            }
        }
        _controlsHint.rectTransform.sizeDelta = new Vector2(width, ControlsHintHeight);
    }

    // ---------------- Name tooltip ----------------
    // Hovering an inventory slot or an obstacle on the table shows its Korean name next to the mouse.
    private void BuildTooltip()
    {
        if (_overlayRoot == null)
            return;
        var go = new GameObject("NameTooltip", typeof(RectTransform), typeof(Image));
        go.transform.SetParent(_overlayRoot, false);
        _tooltip = (RectTransform)go.transform;
        _tooltip.anchorMin = _tooltip.anchorMax = new Vector2(0.5f, 0.5f);
        _tooltip.pivot = new Vector2(0f, 0f);
        Image bg = go.GetComponent<Image>();
        bg.color = new Color(0.06f, 0.08f, 0.14f, 0.9f);
        bg.raycastTarget = false;
        _tooltipText = CreateBoxText(_tooltip, "", 22f, FontStyles.Bold, Vector2.zero, new Vector2(300f, 40f));
        _tooltipText.rectTransform.anchorMin = Vector2.zero;
        _tooltipText.rectTransform.anchorMax = Vector2.one;
        _tooltipText.rectTransform.offsetMin = new Vector2(12f, 4f);
        _tooltipText.rectTransform.offsetMax = new Vector2(-12f, -4f);
        _obstacleMask = LayerMask.GetMask("Obstacle");
        go.SetActive(false);
    }

    private void UpdateTooltip()
    {
        if (_tooltip == null)
            return;

        bool blocked = (resultPopupRoot != null && resultPopupRoot.activeSelf) || (_pausePanel != null && _pausePanel.activeSelf) ||
                       (_tutorialPanel != null && _tutorialPanel.activeSelf);
        string text = blocked ? null : HoveredName();
        if (string.IsNullOrEmpty(text))
        {
            if (_tooltip.gameObject.activeSelf) _tooltip.gameObject.SetActive(false);
            return;
        }

        if (_tooltipText.text != text)
        {
            _tooltipText.text = text;
            _tooltip.sizeDelta = new Vector2(_tooltipText.GetPreferredValues(text).x + 24f, 40f);
        }
        Camera uiCamera = _overlayCanvas != null && _overlayCanvas.renderMode != RenderMode.ScreenSpaceOverlay ? _overlayCanvas.worldCamera : null;
        if (RectTransformUtility.ScreenPointToLocalPointInRectangle(_overlayRoot, Input.mousePosition, uiCamera, out Vector2 local))
            _tooltip.anchoredPosition = local + new Vector2(18f, 18f);
        _tooltip.SetAsLastSibling();
        if (!_tooltip.gameObject.activeSelf) _tooltip.gameObject.SetActive(true);
    }

    private string HoveredName()
    {
        // 1) Inventory slot under the mouse (UI)
        if (EventSystem.current != null)
        {
            var pointer = new PointerEventData(EventSystem.current) { position = Input.mousePosition };
            _uiHits.Clear();
            EventSystem.current.RaycastAll(pointer, _uiHits);
            foreach (RaycastResult hit in _uiHits)
            {
                InventorySlotUI slot = hit.gameObject.GetComponentInParent<InventorySlotUI>();
                if (slot != null && slot.obstaclePrefab != null)
                    return $"{ObjectNames.Of(slot.obstaclePrefab)}  (남은 개수 {slot.currentCount})";
            }
            if (_uiHits.Count > 0)
                return null;                                    // other UI under the mouse
        }

        // 2) Obstacle on the table (not while the AI evaluation runs)
        Camera cam = Camera.main;
        if (IsLocked || cam == null || _obstacleMask == 0)
            return null;
        if (Physics.Raycast(cam.ScreenPointToRay(Input.mousePosition), out RaycastHit worldHit, 100f, _obstacleMask))
        {
            string name = ObjectNames.Of(worldHit.collider.gameObject);
            return worldHit.collider.GetComponentInParent<FixedStageObject>() != null ? $"{name}  (처음부터 놓인 물건, 옮길 수 없음)" : name;
        }
        return null;
    }

    // ---------------- UI helpers ----------------
    private RectTransform CreateOverlay(string name)
    {
        if (_overlayRoot == null)
            return null;
        var go = new GameObject(name, typeof(RectTransform), typeof(Image));
        go.transform.SetParent(_overlayRoot, false);
        RectTransform rt = (RectTransform)go.transform;
        rt.anchorMin = Vector2.zero;
        rt.anchorMax = Vector2.one;
        rt.offsetMin = rt.offsetMax = Vector2.zero;
        go.GetComponent<Image>().color = new Color(0.01f, 0.02f, 0.06f, 0.7f);    // also blocks clicks behind it
        return rt;
    }

    private static RectTransform CreateBox(RectTransform parent, Vector2 size)
    {
        var go = new GameObject("Box", typeof(RectTransform), typeof(Image));
        go.transform.SetParent(parent, false);
        RectTransform rt = (RectTransform)go.transform;
        rt.sizeDelta = size;
        go.GetComponent<Image>().color = new Color(0.12f, 0.15f, 0.25f, 0.96f);
        return rt;
    }

    private TextMeshProUGUI CreateBoxText(RectTransform parent, string text, float size, FontStyles style, Vector2 position, Vector2 rectSize)
    {
        var go = new GameObject("Text", typeof(RectTransform));
        go.transform.SetParent(parent, false);
        RectTransform rt = (RectTransform)go.transform;
        rt.anchoredPosition = position;
        rt.sizeDelta = rectSize;
        TextMeshProUGUI label = go.AddComponent<TextMeshProUGUI>();
        TextMeshProUGUI fontSource = reasoningText != null ? reasoningText : titleText;
        if (fontSource != null && fontSource.font != null)
            label.font = fontSource.font;
        label.text = text;
        label.fontSize = size;
        label.fontStyle = style;
        label.color = Color.white;
        label.alignment = TextAlignmentOptions.Center;
        label.raycastTarget = false;
        return label;
    }

    private Button CreatePanelButton(RectTransform parent, string name, string text, Vector2 anchor, Vector2 position, Vector2 size, float fontSize,
        UnityEngine.Events.UnityAction onClick)
    {
        var go = new GameObject(name, typeof(RectTransform), typeof(Image), typeof(Button));
        go.transform.SetParent(parent, false);
        RectTransform rt = (RectTransform)go.transform;
        rt.anchorMin = rt.anchorMax = rt.pivot = anchor;
        rt.anchoredPosition = position;
        rt.sizeDelta = size;
        go.GetComponent<Image>().color = new Color(0.25f, 0.45f, 0.85f, 0.95f);
        Button button = go.GetComponent<Button>();
        button.onClick.AddListener(onClick);

        TextMeshProUGUI label = CreateBoxText(rt, text, fontSize, FontStyles.Bold, Vector2.zero, size);
        label.rectTransform.anchorMin = Vector2.zero;
        label.rectTransform.anchorMax = Vector2.one;
        label.rectTransform.offsetMin = label.rectTransform.offsetMax = Vector2.zero;
        return button;
    }
}
