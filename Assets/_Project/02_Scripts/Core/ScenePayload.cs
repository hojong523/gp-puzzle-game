using System;
using System.Collections.Generic;

// JSON payload sent from Unity to the FastAPI backend (via PlacementWebSocketClient).
// Top-level keys stageId / targetZone / meta / regions keep the shape of StablePlacementFinder.LlmSummary,
// so older backends that only read those keys keep working. targetObject / objects are additive.
// JsonUtility cannot serialize enums by name, so enum values are exported as strings.

[Serializable]
public class ObjectSemanticPayload
{
    public string objectType;
    public float weightKg;
    public string material;
    public string temperature;
    public bool containsLiquid;
    public bool isFragile;
}

[Serializable]
public class SceneObjectPayload
{
    public string objectName;
    public StablePlacementFinder.Vector3Dto position;
    public ObjectSemanticPayload semantic;
    // Size (meters) of the object's colliders (renderers as fallback), measured in the object's own frame so rotation does not
    // change it. Gives the LLM a scale reference.
    public StablePlacementFinder.Vector3Dto sizeMeters;
    // Rotation around the vertical axis (degrees). The server uses it for the object's world footprint; the work area
    // stays on the player's side (-Z) whatever the rotation. Not sent to the LLM.
    public float yawDegrees;
    // True for objects the player placed from the inventory (PlayerPlacedObject); false for fixed stage objects.
    // The server deducts points when a player-placed object sits on (or over) the table edge.
    public bool playerPlaced;
}

[Serializable]
public class SupportSurfacePayload
{
    public string supportName;
    // World-space bounding box size (meters) of the support collider. y is the thickness.
    public StablePlacementFinder.Vector3Dto sizeMeters;
    // World-space center of the support collider's bounds (for the distance from a candidate point to the support edge).
    public StablePlacementFinder.Vector3Dto center;
}

[Serializable]
public class SceneMetaPayload
{
    public string sceneId;
    public string spatialContext;
    public string activityContext;
}

[Serializable]
public class ScenePayload
{
    public int stageId;
    public StablePlacementFinder.TargetZoneDto targetZone;
    public SceneMetaPayload meta;
    // Semantic of the object being placed (the cup). objectName is empty when it is not available.
    public SceneObjectPayload targetObject;
    // Semantics of the other objects in the scene. Joined to regions[].distancesToObjects[].objectName by name.
    public List<SceneObjectPayload> objects = new List<SceneObjectPayload>();
    // Size of each support surface (SupportSurface layer colliders), so distances can be read against the table size.
    public List<SupportSurfacePayload> supports = new List<SupportSurfacePayload>();
    public List<StablePlacementFinder.LlmRegion> regions = new List<StablePlacementFinder.LlmRegion>();
}
