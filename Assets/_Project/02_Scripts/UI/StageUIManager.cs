using UnityEngine;
using UnityEngine.SceneManagement;
using UnityEngine.UI;
using TMPro;

public partial class StageUIManager : MonoBehaviour
{
    // 외부 3D 드래그 스크립트에서 참조할 전역 잠금 플래그
    public static bool IsLocked { get; private set; } = false;

    [Header("Core References")]
    [SerializeField] private PlacementWebSocketClient webSocketClient;
    [SerializeField] private CupPlacementAnimator cupAnimator;

    [Header("Input Block")]
    [Tooltip("연출 진행 중 클릭을 막는 투명 패널")]
    [SerializeField] private GameObject inputBlocker;

    [Header("In-Game Controls")]
    [SerializeField] private Button submitButton;
    [SerializeField] private Button resetPlacementsButton;
    [SerializeField] private Button undoButton;

    [Header("Controller Reference")]
    [SerializeField] private ObstaclePlacementController placementController;

    [Header("Result Popup UI")]
    [SerializeField] private GameObject resultPopupRoot;
    [SerializeField] private TextMeshProUGUI titleText;
    [SerializeField] private TextMeshProUGUI starsText;
    [SerializeField] private TextMeshProUGUI scoreText;
    [SerializeField] private TextMeshProUGUI reasoningText;
    [SerializeField] private Button retryButton;
    [SerializeField] private Button nextButton;
    [SerializeField] private Button restartButton;

    [Header("Inventory Reference")]
    [SerializeField] private InventoryManager inventoryManager;

    [Header("Required Placement (optional)")]
    [Tooltip("Optional text that shows placed/required obstacles. If empty, the count is appended to the Submit button label.")]
    [SerializeField] private TextMeshProUGUI placementCountText;

    [Header("Stage Display (optional)")]
    [Tooltip("Optional text that shows the current stage (STAGE n / N). If empty, a label is created at the top-left of the canvas.")]
    [SerializeField] private TextMeshProUGUI stageText;

    [Header("Waiting Status (optional)")]
    [Tooltip("Optional text shown while waiting for the AI evaluation. If empty, a label is created at the top-center of the canvas.")]
    [SerializeField] private TextMeshProUGUI statusText;

    [Header("Back to Title (optional)")]
    [Tooltip("Scene loaded by the title button. The button is hidden when this scene is not in Build Settings.")]
    [SerializeField] private string titleSceneName = "TitleScene";
    [Tooltip("Optional button that returns to the title. If empty, one is created at the top-left under the stage label.")]
    [SerializeField] private Button titleButton;

    // Player-facing status messages (Unicode escapes keep this file ASCII-only).
    private const string TitleButtonText = "\uD0C0\uC774\uD2C0\uB85C";
    private const string StatusThinking = "AI\uAC00 \uCEF5\uC744 \uB193\uC744 \uC704\uCE58\uB97C \uCC3E\uACE0 \uC788\uC2B5\uB2C8\uB2E4";

    private string _statusBase;
    private string _lastStatusText;

    private TextMeshProUGUI _submitLabel;
    private string _submitLabelBase;
    private string _lastCountText;
    private string _lastStageText;

    private void Awake()
    {
        SetInputLock(false);
    }

    private void Start()
    {
        if (resultPopupRoot != null)
            resultPopupRoot.SetActive(false);

        if (submitButton != null)
        {
            submitButton.onClick.AddListener(OnClickSubmit);
            _submitLabel = submitButton.GetComponentInChildren<TextMeshProUGUI>(true);
            if (_submitLabel != null)
                _submitLabelBase = _submitLabel.text.TrimEnd();
        }

        if (resetPlacementsButton != null)
            resetPlacementsButton.onClick.AddListener(OnClickResetPlacements);

        if (undoButton != null)
            undoButton.onClick.AddListener(OnClickUndo);

        if (retryButton != null)
            retryButton.onClick.AddListener(OnClickRetry);

        if (nextButton != null)
            nextButton.onClick.AddListener(OnClickNext);

        if (restartButton != null)
            restartButton.onClick.AddListener(OnClickRestart);

        // Labels created when not assigned in the Inspector (Undo sits at the top-right, inventory at the bottom).
        if (stageText == null)
            stageText = CreateLabel("StageText", new Vector2(0f, 1f), new Vector2(30f, -25f), new Vector2(520f, 60f), 36f, TextAlignmentOptions.TopLeft);

        if (statusText == null)
            statusText = CreateLabel("StatusText", new Vector2(0.5f, 1f), new Vector2(0f, -25f), new Vector2(900f, 60f), 32f, TextAlignmentOptions.Top);

        HideStatus();
        SetupTitleButton();
        SetupGameFeatures();    // StageUIManager.Game.cs
    }

    // Back-to-title button (top-left, under the stage label). Hidden when the title scene is not in Build Settings.
    private void SetupTitleButton()
    {
        if (!Application.CanStreamedLevelBeLoaded(titleSceneName))
        {
            if (titleButton != null)
                titleButton.gameObject.SetActive(false);
            return;
        }

        if (titleButton == null)
        {
            Canvas canvas = submitButton != null ? submitButton.GetComponentInParent<Canvas>() : FindFirstObjectByType<Canvas>();
            if (canvas == null)
                return;

            GameObject go = new GameObject("TitleButton", typeof(RectTransform), typeof(Image), typeof(Button));
            go.transform.SetParent(canvas.rootCanvas.transform, false);
            RectTransform rt = (RectTransform)go.transform;
            rt.anchorMin = rt.anchorMax = rt.pivot = new Vector2(0f, 1f);
            rt.anchoredPosition = new Vector2(30f, -95f);
            rt.sizeDelta = new Vector2(180f, 54f);
            go.GetComponent<Image>().color = new Color(0f, 0f, 0f, 0.45f);

            GameObject labelGo = new GameObject("Label", typeof(RectTransform));
            labelGo.transform.SetParent(go.transform, false);
            RectTransform lrt = (RectTransform)labelGo.transform;
            lrt.anchorMin = Vector2.zero;
            lrt.anchorMax = Vector2.one;
            lrt.offsetMin = lrt.offsetMax = Vector2.zero;
            TextMeshProUGUI label = labelGo.AddComponent<TextMeshProUGUI>();
            TextMeshProUGUI fontSource = reasoningText != null ? reasoningText : titleText;
            if (fontSource != null && fontSource.font != null)
                label.font = fontSource.font;
            label.text = TitleButtonText;
            label.fontSize = 26f;
            label.alignment = TextAlignmentOptions.Center;
            label.color = Color.white;
            label.raycastTarget = false;

            titleButton = go.GetComponent<Button>();
        }

        titleButton.onClick.AddListener(OnClickTitle);
    }

    private void OnClickTitle()
    {
        SetInputLock(false);
        SceneManager.LoadScene(titleSceneName);
    }

    // Creates a text label on the root canvas. anchor is also used as the pivot.
    private TextMeshProUGUI CreateLabel(string name, Vector2 anchor, Vector2 position, Vector2 size, float fontSize, TextAlignmentOptions alignment)
    {
        Canvas canvas = submitButton != null ? submitButton.GetComponentInParent<Canvas>() : FindFirstObjectByType<Canvas>();
        if (canvas == null)
            return null;

        GameObject go = new GameObject(name, typeof(RectTransform));
        go.transform.SetParent(canvas.rootCanvas.transform, false);

        RectTransform rt = (RectTransform)go.transform;
        rt.anchorMin = anchor;
        rt.anchorMax = anchor;
        rt.pivot = anchor;
        rt.anchoredPosition = position;
        rt.sizeDelta = size;

        TextMeshProUGUI label = go.AddComponent<TextMeshProUGUI>();
        // Reuse the popup font so Korean text renders (the TMP default font may not include Hangul).
        TextMeshProUGUI fontSource = reasoningText != null ? reasoningText : titleText;
        if (fontSource != null && fontSource.font != null)
            label.font = fontSource.font;
        label.fontSize = fontSize;
        label.fontStyle = FontStyles.Bold;
        label.alignment = alignment;
        label.color = Color.white;
        label.raycastTarget = false;
        return label;
    }

    // Waiting status: shown from Submit until the AI evaluation arrives, with animated dots.
    public void ShowThinkingStatus()
    {
        ShowStatus(StatusThinking);
    }

    private void ShowStatus(string message)
    {
        _statusBase = message;
        _lastStatusText = null;
        if (statusText != null)
            statusText.gameObject.SetActive(true);
        RefreshStatusText();
    }

    public void HideStatus()
    {
        _statusBase = null;
        _lastStatusText = null;
        if (statusText != null)
            statusText.gameObject.SetActive(false);
    }

    private void RefreshStatusText()
    {
        if (statusText == null || _statusBase == null)
            return;

        string dots = new string('.', 1 + (int)(Time.unscaledTime * 2f) % 3);
        // Multi-line status: the dots follow the first line (the second line lists details).
        int lineEnd = _statusBase.IndexOf('\n');
        string text = lineEnd < 0 ? $"{_statusBase}{dots,-3}" : $"{_statusBase.Substring(0, lineEnd)}{dots,-3}{_statusBase.Substring(lineEnd)}";
        if (text == _lastStatusText)
            return;
        _lastStatusText = text;
        statusText.text = text;
    }

    // "STAGE n / N" while a stage is loaded; empty when the stage is unknown (no InventoryManager or no stages).
    private string CurrentStageLabel()
    {
        int stage = inventoryManager != null ? inventoryManager.CurrentStageNumber : 0;
        int count = inventoryManager != null ? inventoryManager.StageCount : 0;
        if (stage <= 0)
            return "";
        string context = ObjectNames.Context(inventoryManager.CurrentStageData);
        return string.IsNullOrEmpty(context) ? $"STAGE {stage} / {count}" : $"STAGE {stage} / {count}  <size=72%><color=#FFE3A0>{context}</color></size>";
    }

    private void RefreshStageText()
    {
        if (stageText == null)
            return;

        string text = CurrentStageLabel();
        if (text == _lastStageText)
            return;
        _lastStageText = text;
        stageText.text = text;
    }

    // Prefix for the result popup title, e.g. "STAGE 2 " (empty when the stage is unknown).
    private string StageTitlePrefix()
    {
        int stage = inventoryManager != null ? inventoryManager.CurrentStageNumber : 0;
        return stage > 0 ? $"STAGE {stage} " : "STAGE ";
    }

    private void OnClickUndo()
    {
        Debug.Log($"[Undo Button Clicked] PlacementController 연결 상태: {(placementController != null ? "정상" : "NULL(미할당)")}");

        if (placementController != null)
            placementController.UndoLastPlacement();
    }

    private void Update()
    {
        RefreshSubmitState();
        RefreshStageText();
        RefreshStatusText();

        // Title button: usable during play and on the result popup, not while the AI evaluation / cup placement runs.
        if (titleButton != null)
            titleButton.interactable = !IsLocked || (resultPopupRoot != null && resultPopupRoot.activeSelf);

        UpdateGameFeatures();   // StageUIManager.Game.cs
    }

    // Required-placement rule: Submit is enabled only when enough obstacles are placed (and input is not locked).
    private bool IsPlacementRequirementMet()
    {
        return inventoryManager == null || inventoryManager.IsPlacementRequirementMet;
    }

    private void RefreshSubmitState()
    {
        if (submitButton != null)
            submitButton.interactable = !IsLocked && IsPlacementRequirementMet();

        int required = inventoryManager != null ? inventoryManager.RequiredObstacleCount : 0;
        int placed = inventoryManager != null ? inventoryManager.PlacedObstacleCount : 0;
        string count = required > 0 ? $"{Mathf.Min(placed, required)}/{required}" : "";
        if (count == _lastCountText)
            return;
        _lastCountText = count;

        if (placementCountText != null)
            placementCountText.text = count;
        else if (_submitLabel != null)
            _submitLabel.text = required > 0 ? $"{_submitLabelBase} ({count})" : _submitLabelBase;
    }

    private void OnClickSubmit()
    {
        if (!IsPlacementRequirementMet())
        {
            Debug.LogWarning($"[StageUIManager] Submit blocked: {inventoryManager.PlacedObstacleCount}/{inventoryManager.RequiredObstacleCount} obstacles placed.");
            return;
        }

        // 1. 전송 시작과 동시에 모든 입력 잠금
        SetInputLock(true);

        // 2. 백엔드로 현재 씬 데이터 전송
        ShowThinkingStatus();
        webSocketClient.SendCurrentScene();
    }

    public void ShowResultPopup(bool isClear, int stars, float totalScore, bool isPhysicallyStable, string reasoning = "")
    {
        HideStatus();
        bool finalClear = isClear && isPhysicallyStable;
        if (finalClear && inventoryManager != null)
            StageProgress.RecordStars(inventoryManager.CurrentStageData, stars);
        bool isAllClear = finalClear && inventoryManager != null && !inventoryManager.HasNextStage;

        if (titleText != null)
        {
            if (isAllClear)
            {
                titleText.text = "ALL STAGES CLEAR!";
                titleText.color = Color.yellow;
            }
            else
            {
                titleText.text = StageTitlePrefix() + (finalClear ? "CLEAR!" : "FAILED");
                titleText.color = finalClear ? Color.green : Color.red;
            }
        }

        if (starsText != null)
        {
            string starStr = "";
            for (int i = 0; i < 3; i++)
                starStr += (i < stars && finalClear) ? "★" : "☆";
            starsText.text = starStr;
        }

        if (scoreText != null)
            scoreText.text = $"Score: {totalScore:F1} / 100";

        // AI 추론 근거(피드백) 텍스트 갱신
        if (reasoningText != null)
        {
            reasoningText.text = string.IsNullOrEmpty(reasoning)
                ? "평가 데이터가 없습니다."
                : reasoning;
        }

        // 버튼 분기 처리
        if (isAllClear)
        {
            if (nextButton != null) nextButton.gameObject.SetActive(false);
            if (restartButton != null) restartButton.gameObject.SetActive(true);
        }
        else
        {
            if (nextButton != null) nextButton.gameObject.SetActive(finalClear);
            if (restartButton != null) restartButton.gameObject.SetActive(false);
        }

        // Retry is always available. Retry/Next/Restart share one anchored position in the scene, so Retry used to be
        // hidden behind Next/Restart on clear. When Next or Restart is shown, the two buttons are placed side by side.
        if (retryButton != null) retryButton.gameObject.SetActive(true);
        ArrangeResultButtons(isAllClear ? restartButton : (finalClear ? nextButton : null));
        OnResultShown(finalClear, stars, totalScore);   // StageUIManager.Game.cs

        if (resultPopupRoot != null)
            resultPopupRoot.SetActive(true);
    }

    // Submit could not be evaluated (no valid region, server disconnected, server fail response).
    // Shows the result popup with only the Retry button so the player can adjust and resubmit.
    public void ShowSubmitFailedPopup(string message)
    {
        HideStatus();
        if (titleText != null)
        {
            titleText.text = "SUBMIT FAILED";
            titleText.color = Color.red;
        }

        if (starsText != null)
            starsText.text = "";

        if (scoreText != null)
            scoreText.text = "";

        if (reasoningText != null)
            reasoningText.text = message;

        if (nextButton != null) nextButton.gameObject.SetActive(false);
        if (restartButton != null) restartButton.gameObject.SetActive(false);
        if (retryButton != null) retryButton.gameObject.SetActive(true);
        ArrangeResultButtons(null);
        OnSubmitFailedShown();   // StageUIManager.Game.cs

        if (resultPopupRoot != null)
            resultPopupRoot.SetActive(true);
        else
            SetInputLock(false);
    }

    private const float ResultButtonPairOffsetX = 100f;

    // Retry alone is centered. With a second button (Next / Restart) the pair is placed side by side.
    private void ArrangeResultButtons(Button secondary)
    {
        SetButtonAnchoredX(retryButton, secondary != null ? -ResultButtonPairOffsetX : 0f);
        SetButtonAnchoredX(secondary, ResultButtonPairOffsetX);
    }

    private static void SetButtonAnchoredX(Button button, float x)
    {
        if (button == null) return;

        RectTransform rt = button.transform as RectTransform;
        if (rt == null) return;

        Vector2 pos = rt.anchoredPosition;
        pos.x = x;
        rt.anchoredPosition = pos;
    }

    private void OnClickRetry()
    {
        if (resultPopupRoot != null)
            resultPopupRoot.SetActive(false);

        if (cupAnimator != null)
            cupAnimator.ResetCup();

        // 시각화 마커 및 추천 캐시 초기화
        if (webSocketClient != null)
            webSocketClient.ClearRecommendationView();

        SetInputLock(false);
    }

    private void OnClickResetPlacements()
    {
        if (cupAnimator != null)
            cupAnimator.ResetCup();

        if (inventoryManager != null)
            inventoryManager.ResetCurrentStagePlacements();
    }

    public void SetInputLock(bool locked)
    {
        IsLocked = locked;

        if (inputBlocker != null)
            inputBlocker.SetActive(locked);

        if (submitButton != null)
            submitButton.interactable = !locked && IsPlacementRequirementMet();

        if (resetPlacementsButton != null)
            resetPlacementsButton.interactable = !locked;

        if (undoButton != null)
            undoButton.interactable = !locked;
    }

    private void OnClickNext()
    {
        if (resultPopupRoot != null)
            resultPopupRoot.SetActive(false);

        if (cupAnimator != null)
            cupAnimator.ResetCup();

        // 시각화 마커 및 추천 캐시 초기화
        if (webSocketClient != null)
            webSocketClient.ClearRecommendationView();

        SetInputLock(false);

        // 다음 스테이지 로드 호출
        if (inventoryManager != null)
            inventoryManager.LoadNextStage();
    }

    private void OnClickRestart()
    {
        if (resultPopupRoot != null)
            resultPopupRoot.SetActive(false);

        if (cupAnimator != null)
            cupAnimator.ResetCup();

        if (webSocketClient != null)
            webSocketClient.ClearRecommendationView();

        SetInputLock(false);

        if (inventoryManager != null)
            inventoryManager.RestartFromBeginning();
    }

}