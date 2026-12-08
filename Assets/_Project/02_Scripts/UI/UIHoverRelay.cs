using System;
using UnityEngine;
using UnityEngine.EventSystems;

// Forwards pointer enter/exit to callbacks (hover highlight on runtime-built UI, e.g. stage select cards).
public class UIHoverRelay : MonoBehaviour, IPointerEnterHandler, IPointerExitHandler
{
    public Action<bool> onHover;

    public void OnPointerEnter(PointerEventData eventData)
    {
        onHover?.Invoke(true);
    }

    public void OnPointerExit(PointerEventData eventData)
    {
        onHover?.Invoke(false);
    }
}
