using System;

// Scene-level environment context (Inspector-editable). Collected by SceneContextCollector
// and sent as ScenePayload.meta. Per-region geometry and per-object semantics are collected separately.
[Serializable]
public class SpatialContext
{
    public string sceneId = "LLMDemo_Final";
    public string spatialContext = "Dining";
    public string activityContext = "Eating Meal";
}
