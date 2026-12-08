using UnityEngine;

// Korean display names of object types, shared by the stage select cards and the in-game tooltip.
public static class ObjectNames
{
    public static string Korean(ObjectType type)
    {
        switch (type)
        {
            case ObjectType.Laptop: return "노트북";
            case ObjectType.Phone: return "스마트폰";
            case ObjectType.OfficePhone: return "사무용 전화기";
            case ObjectType.Book: return "책";
            case ObjectType.Plant: return "화분";
            case ObjectType.Mouse: return "마우스";
            case ObjectType.Folder: return "서류철";
            case ObjectType.Headphones: return "헤드폰";
            case ObjectType.Plate: return "식기 트레이";
            case ObjectType.Cushion: return "쿠션";
            case ObjectType.CoffeeCup: return "커피컵";
            case ObjectType.Tablet: return "태블릿";
            case ObjectType.PowerStrip: return "멀티탭";
            case ObjectType.OpenNotebook: return "펼친 노트";
            case ObjectType.PencilCase: return "필통";
            case ObjectType.Tumbler: return "텀블러";
            default: return type.ToString();
        }
    }

    // Short Korean label of a stage's context for the stage card and the in-game stage label ("식사 중").
    // Empty when the stage does not set a context.
    public static string Context(StageData stage)
    {
        if (stage == null || string.IsNullOrWhiteSpace(stage.spatialContext))
            return "";
        switch (stage.spatialContext.Trim())
        {
            case "Dining": return "식사 중";
            case "Office": return "업무 중";
            case "Study": return "공부 중";
            default: return stage.spatialContext.Trim();
        }
    }

    // Name of an object (prefab or scene object): its ObjectSemantic type, otherwise the GameObject name without "(Clone)".
    public static string Of(GameObject go)
    {
        if (go == null)
            return "";
        ObjectSemantic semantic = go.GetComponentInParent<ObjectSemantic>();
        if (semantic == null)
            semantic = go.GetComponentInChildren<ObjectSemantic>();
        return semantic != null ? Korean(semantic.objectType) : go.name.Replace("(Clone)", "");
    }
}
