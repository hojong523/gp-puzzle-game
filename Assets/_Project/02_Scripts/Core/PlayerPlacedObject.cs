using UnityEngine;

// Marks an obstacle the player placed from the inventory (added by InventorySlotUI when it spawns the object).
// SceneContextCollector sends it as playerPlaced so the server can deduct points when it sits on the table edge.
// Fixed stage objects (FixedStageObject) are not marked.
public class PlayerPlacedObject : MonoBehaviour
{
}
