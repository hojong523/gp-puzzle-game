using UnityEngine;
using UnityEngine.UI;

// Code-built slider shared by the game scene's pause menu and the title screen's settings panel.
public static class UiSlider
{
    // Plain slider: dark track, blue fill, white round-less handle (no sprites needed).
    public static Slider Create(RectTransform parent, Vector2 position, Vector2 size)
    {
        var root = new GameObject("Slider", typeof(RectTransform));
        root.transform.SetParent(parent, false);
        RectTransform rt = (RectTransform)root.transform;
        rt.anchoredPosition = position;
        rt.sizeDelta = size;

        RectTransform Child(string n, RectTransform p, Vector2 min, Vector2 max, Vector2 offMin, Vector2 offMax, Color? color)
        {
            var go = new GameObject(n, typeof(RectTransform));
            go.transform.SetParent(p, false);
            RectTransform c = (RectTransform)go.transform;
            c.anchorMin = min;
            c.anchorMax = max;
            c.offsetMin = offMin;
            c.offsetMax = offMax;
            if (color.HasValue)
                go.AddComponent<Image>().color = color.Value;
            return c;
        }

        RectTransform track = Child("Background", rt, new Vector2(0f, 0.5f), new Vector2(1f, 0.5f), new Vector2(0f, -4f), new Vector2(0f, 4f),
            new Color(1f, 1f, 1f, 0.16f));
        RectTransform fillArea = Child("Fill Area", rt, new Vector2(0f, 0.5f), new Vector2(1f, 0.5f), new Vector2(0f, -4f), new Vector2(0f, 4f), null);
        RectTransform fill = Child("Fill", fillArea, Vector2.zero, Vector2.one, Vector2.zero, Vector2.zero, new Color(0.35f, 0.58f, 1f, 1f));
        RectTransform handleArea = Child("Handle Slide Area", rt, Vector2.zero, Vector2.one, new Vector2(10f, 0f), new Vector2(-10f, 0f), null);
        RectTransform handle = Child("Handle", handleArea, new Vector2(0f, 0f), new Vector2(0f, 1f), new Vector2(-10f, 0f), new Vector2(10f, 0f), Color.white);
        track.GetComponent<Image>().raycastTarget = true;     // clicking the track jumps there

        Slider slider = root.AddComponent<Slider>();
        slider.fillRect = fill;
        slider.handleRect = handle;
        slider.targetGraphic = handle.GetComponent<Image>();
        slider.direction = Slider.Direction.LeftToRight;
        slider.minValue = 0f;
        slider.maxValue = 1f;
        ColorBlock colors = slider.colors;
        colors.highlightedColor = new Color(0.85f, 0.9f, 1f, 1f);
        colors.pressedColor = new Color(0.7f, 0.8f, 1f, 1f);
        slider.colors = colors;
        return slider;
    }
}
