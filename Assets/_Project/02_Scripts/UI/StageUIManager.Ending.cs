using System.Collections;
using System.Collections.Generic;
using TMPro;
using UnityEngine;
using UnityEngine.UI;

// End screen after the last stage is cleared: the result popup's button reads '마치기' and opens this panel.
// Shows the stars of every stage (StageProgress, best per stage), the total out of the maximum, and buttons to the
// stage select screen (to replay stages with missing stars) or the title. Nothing here changes the game rules.
public partial class StageUIManager
{
    private GameObject _endingPanel;
    private TextMeshProUGUI _endingTotal, _endingSummary, _endingNote;
    private readonly List<KeyValuePair<TextMeshProUGUI, TextMeshProUGUI>> _endingTiles = new List<KeyValuePair<TextMeshProUGUI, TextMeshProUGUI>>();
    private List<StageData> _endingStages;
    private Coroutine _endingCount;

    private const int EndingColumns = 6;
    private const float TileWidth = 156f, TileHeight = 96f, TileGap = 14f;
    private const string StarOnColor = "#FFD24A", StarOffColor = "#FFFFFF40";

    private GameObject BuildEnding()
    {
        StageCatalog catalog = StageCatalog.Load();
        _endingStages = catalog != null ? catalog.stages.FindAll(s => s != null) : new List<StageData>();

        RectTransform panel = CreateOverlay("Ending");
        if (panel == null)
            return null;
        int rows = Mathf.Max(1, Mathf.CeilToInt(_endingStages.Count / (float)EndingColumns));
        float gridHeight = rows * TileHeight + (rows - 1) * TileGap;
        RectTransform box = CreateBox(panel, new Vector2(1120f, 470f + gridHeight));
        float top = box.sizeDelta.y * 0.5f;

        CreateBoxText(box, "모든 스테이지 클리어!", 52f, FontStyles.Bold, new Vector2(0f, top - 70f), new Vector2(1000f, 70f));
        CreateBoxText(box, "AI와 함께 컵을 놓을 안전한 자리를 모두 찾았습니다.", 26f, FontStyles.Normal, new Vector2(0f, top - 122f),
            new Vector2(1000f, 40f)).color = new Color(0.86f, 0.9f, 1f, 1f);
        _endingTotal = CreateBoxText(box, "", 58f, FontStyles.Bold, new Vector2(0f, top - 192f), new Vector2(1000f, 76f));

        // Stage tiles: number, context and stars, in rows of six.
        float gridTop = top - 250f;
        float rowWidth = EndingColumns * TileWidth + (EndingColumns - 1) * TileGap;
        for (int i = 0; i < _endingStages.Count; i++)
        {
            int row = i / EndingColumns, col = i % EndingColumns;
            int inRow = Mathf.Min(EndingColumns, _endingStages.Count - row * EndingColumns);
            float rowStart = -(inRow * TileWidth + (inRow - 1) * TileGap) * 0.5f;    // last row centered
            if (inRow == EndingColumns) rowStart = -rowWidth * 0.5f;
            var tileGo = new GameObject($"Stage{i + 1}", typeof(RectTransform), typeof(Image));
            tileGo.transform.SetParent(box, false);
            RectTransform tile = (RectTransform)tileGo.transform;
            tile.sizeDelta = new Vector2(TileWidth, TileHeight);
            tile.anchoredPosition = new Vector2(rowStart + col * (TileWidth + TileGap) + TileWidth * 0.5f,
                gridTop - row * (TileHeight + TileGap) - TileHeight * 0.5f);
            tileGo.GetComponent<Image>().color = new Color(0.19f, 0.23f, 0.37f, 1f);

            string context = ObjectNames.Context(_endingStages[i]);
            TextMeshProUGUI head = CreateBoxText(tile, string.IsNullOrEmpty(context) ? $"STAGE {i + 1:00}" : $"STAGE {i + 1:00} <size=80%><color=#FFE3A0>{context}</color></size>",
                18f, FontStyles.Bold, new Vector2(0f, 24f), new Vector2(TileWidth - 12f, 28f));
            head.textWrappingMode = TextWrappingModes.NoWrap;
            head.enableAutoSizing = true;
            head.fontSizeMin = 12f;
            head.fontSizeMax = 18f;
            TextMeshProUGUI stars = CreateBoxText(tile, "", 30f, FontStyles.Normal, new Vector2(0f, -14f), new Vector2(TileWidth - 12f, 44f));
            _endingTiles.Add(new KeyValuePair<TextMeshProUGUI, TextMeshProUGUI>(head, stars));
        }

        float bottom = -box.sizeDelta.y * 0.5f;
        _endingSummary = CreateBoxText(box, "", 24f, FontStyles.Normal, new Vector2(0f, bottom + 150f), new Vector2(1000f, 36f));
        _endingNote = CreateBoxText(box, "", 21f, FontStyles.Normal, new Vector2(0f, bottom + 114f), new Vector2(1000f, 32f));
        _endingNote.color = new Color(0.78f, 0.83f, 0.95f, 1f);

        Vector2 center = new Vector2(0.5f, 0.5f);
        if (Application.CanStreamedLevelBeLoaded(titleSceneName))
        {
            CreatePanelButton(box, "StageSelect", "스테이지 선택", center, new Vector2(-170f, bottom + 54f), new Vector2(300f, 64f), 26f, GoToStageSelect);
            CreatePanelButton(box, "Title", "타이틀로", center, new Vector2(170f, bottom + 54f), new Vector2(300f, 64f), 26f, OnClickTitle);
        }
        else
        {
            CreatePanelButton(box, "Close", "닫기", center, new Vector2(0f, bottom + 54f), new Vector2(300f, 64f), 26f, () => ShowEnding(false));
        }
        panel.gameObject.SetActive(false);
        return panel.gameObject;
    }

    private void ShowEnding(bool show)
    {
        if (_endingPanel == null)
            _endingPanel = BuildEnding();
        if (_endingPanel == null)
            return;
        _endingPanel.transform.SetAsLastSibling();
        _endingPanel.SetActive(show);
        SetInputLock(show);
        if (!show)
            return;

        if (resultPopupRoot != null)
            resultPopupRoot.SetActive(false);
        AiJudgmentOverlay.Hide();

        int total = 0, cleared = 0, perfect = 0;
        for (int i = 0; i < _endingStages.Count && i < _endingTiles.Count; i++)
        {
            int stars = StageProgress.GetBestStars(_endingStages[i]);
            total += stars;
            if (stars > 0) cleared++;
            if (stars >= 3) perfect++;
            string on = new string('★', stars), off = new string('★', 3 - stars);
            _endingTiles[i].Value.text = (stars > 0 ? $"<color={StarOnColor}>{on}</color>" : "") + (stars < 3 ? $"<color={StarOffColor}>{off}</color>" : "");
        }
        int max = _endingStages.Count * 3;
        _endingSummary.text = $"클리어 {cleared} / {_endingStages.Count}  ·  별 3개 스테이지 {perfect}개";
        _endingNote.text = total >= max
            ? "모든 스테이지에서 별 3개를 모았습니다. 완벽해요!"
            : "별이 부족한 스테이지는 스테이지 선택에서 다시 도전할 수 있어요.";

        if (_endingCount != null) StopCoroutine(_endingCount);
        _endingCount = StartCoroutine(CountStars(total, max));
        GameSfx.Play(GameSfx.Sound.Success);
    }

    // Total stars count up from zero, with a soft star sound every few stars.
    private IEnumerator CountStars(int total, int max)
    {
        float duration = Mathf.Clamp(total * 0.05f, 0.4f, 1.4f);
        int shown = -1;
        for (float t = 0f; t < duration; t += Time.unscaledDeltaTime)
        {
            int value = Mathf.RoundToInt(Mathf.Lerp(0f, total, t / duration));
            if (value != shown)
            {
                if (value > 0 && value % 4 == 0) GameSfx.Play(GameSfx.Sound.Star);
                shown = value;
                _endingTotal.text = $"<color={StarOnColor}>★</color> {value} / {max}";
            }
            yield return null;
        }
        _endingTotal.text = $"<color={StarOnColor}>★</color> {total} / {max}";
        _endingCount = null;
    }
}
