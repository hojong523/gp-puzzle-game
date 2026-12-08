using System.Collections.Generic;
using UnityEngine;

// Single ordered list of stages, shared by the stage select screen (TitleScene) and the game (InventoryManager).
// Lives at Assets/_Project/Resources/StageCatalog.asset so both scenes load it without scene references.
// To add a stage: create a StageData asset (Create > Puzzle > Stage Data) and append it to this list.
[CreateAssetMenu(fileName = "StageCatalog", menuName = "Puzzle/Stage Catalog")]
public class StageCatalog : ScriptableObject
{
    public const string ResourcePath = "StageCatalog";

    public List<StageData> stages = new List<StageData>();

    public static StageCatalog Load()
    {
        return Resources.Load<StageCatalog>(ResourcePath);
    }
}

// Stage chosen on the stage select screen, read once by InventoryManager when the game scene starts.
public static class StageSelection
{
    public static StageData RequestedStage;

    // Set by the game scene ("stage select" buttons): the title scene opens the stage select screen directly.
    public static bool OpenStageSelect;
}

// Best stars and fewest attempts per stage, kept in PlayerPrefs (key: StageData asset name).
public static class StageProgress
{
    private const string KeyPrefix = "StageBestStars_";
    private const string AttemptsPrefix = "StageBestAttempts_";

    public static int GetBestStars(StageData stage)
    {
        return stage != null ? PlayerPrefs.GetInt(KeyPrefix + stage.name, 0) : 0;
    }

    // Fewest submits needed to clear (0 = never cleared).
    public static int GetBestAttempts(StageData stage)
    {
        return stage != null ? PlayerPrefs.GetInt(AttemptsPrefix + stage.name, 0) : 0;
    }

    public static void RecordAttempts(StageData stage, int attempts)
    {
        if (stage == null || attempts <= 0)
            return;
        int best = GetBestAttempts(stage);
        if (best > 0 && attempts >= best)
            return;
        PlayerPrefs.SetInt(AttemptsPrefix + stage.name, attempts);
        PlayerPrefs.Save();
    }

    // Stages open in order: the first one always, each next one once the previous stage is cleared (1 star or more).
    public static bool IsUnlocked(IList<StageData> stages, int index)
    {
        if (stages == null || index <= 0)
            return true;
        if (index >= stages.Count)
            return false;
        return GetBestStars(stages[index - 1]) > 0;
    }

    public static void RecordStars(StageData stage, int stars)
    {
        if (stage == null || stars <= GetBestStars(stage))
            return;
        PlayerPrefs.SetInt(KeyPrefix + stage.name, Mathf.Clamp(stars, 0, 3));
        PlayerPrefs.Save();
    }
}

// User test (run_user_test.bat sets PARTICIPANT_ID): when a new participant starts on the same PC, clear what the
// previous one left in PlayerPrefs (best stars, attempts, tutorial seen) so everyone starts from the same screen.
// The same ID again (the game restarted mid-session) keeps the progress. Without PARTICIPANT_ID nothing changes.
public static class ParticipantSession
{
    private const string ParticipantKey = "ParticipantId";
    private const string TutorialSeenKey = "TutorialSeen";    // StageUIManager.TutorialSeenKey

    [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.BeforeSceneLoad)]
    private static void ResetForNewParticipant()
    {
        string participant = System.Environment.GetEnvironmentVariable("PARTICIPANT_ID");
        if (string.IsNullOrWhiteSpace(participant) || PlayerPrefs.GetString(ParticipantKey, "") == participant)
            return;

        StageCatalog catalog = StageCatalog.Load();
        if (catalog != null)
        {
            foreach (StageData stage in catalog.stages)
            {
                if (stage == null)
                    continue;
                PlayerPrefs.DeleteKey("StageBestStars_" + stage.name);
                PlayerPrefs.DeleteKey("StageBestAttempts_" + stage.name);
            }
        }
        PlayerPrefs.DeleteKey(TutorialSeenKey);
        PlayerPrefs.SetString(ParticipantKey, participant);
        PlayerPrefs.Save();
        Debug.Log($"[ParticipantSession] New participant {participant}: stage progress and tutorial reset.");
    }
}
