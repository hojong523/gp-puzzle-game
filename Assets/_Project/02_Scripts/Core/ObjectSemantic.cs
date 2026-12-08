using UnityEngine;

// NOTE: Do not reorder existing values. ObjectType is serialized as an int in scenes/prefabs.
// Electronic devices are expressed by their concrete type (Laptop, Phone, OfficePhone, Headphones, Mouse, Tablet, PowerStrip).
public enum ObjectType
{
    Table,
    Laptop,
    CoffeeCup,
    Book,
    Mouse,
    Plant,
    Folder,
    Headphones,
    Phone,
    OfficePhone,
    Plate,
    Cushion,
    Unknown,
    // Added for stages 6+ (appended so existing serialized ints stay valid)
    Tablet,
    PowerStrip,
    OpenNotebook,
    PencilCase,
    Tumbler
}

public enum ObjectMaterial
{
    Unknown,
    Ceramic,
    Plastic,
    Metal,
    Glass,
    Paper,
    Wood,
    Fabric,
    Organic
}

public enum ObjectTemperature
{
    Normal,
    Hot,
    Cold
}

public class ObjectSemantic : MonoBehaviour
{
    [Header("Basic")]
    public ObjectType objectType;
    public float weightKg;

    [Header("Extended Semantic (collected by SceneContextCollector)")]
    public ObjectMaterial material = ObjectMaterial.Unknown;
    public ObjectTemperature temperature = ObjectTemperature.Normal;
    public bool containsLiquid;
    public bool isFragile;

    // Converts the Inspector values into the JSON-friendly payload form (enums as strings).
    public ObjectSemanticPayload ToPayload()
    {
        return new ObjectSemanticPayload
        {
            objectType = objectType.ToString(),
            weightKg = weightKg,
            material = material.ToString(),
            temperature = temperature.ToString(),
            containsLiquid = containsLiquid,
            isFragile = isFragile
        };
    }
}
