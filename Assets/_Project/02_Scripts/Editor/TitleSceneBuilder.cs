using System.IO;
using System.Linq;
using TMPro;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.InputSystem.UI;

// Tools > Graduate Game > Create Title Scene
// Creates Assets/_Project/01_Scenes/TitleScene.unity (camera, EventSystem, TitleScreenController) and puts it first in
// Build Settings, followed by the game scene. Run it again to rebuild the scene.
public static class TitleSceneBuilder
{
    private const string SceneFolder = "Assets/_Project/01_Scenes";
    private const string ScenePath = SceneFolder + "/TitleScene.unity";
    private const string GameScenePath = "Assets/Scenes/SampleScene.unity";
    private const string FontPath = "Assets/MALGUN SDF.asset";

    [MenuItem("Tools/Graduate Game/Create Title Scene")]
    public static void CreateTitleScene()
    {
        if (!EditorSceneManager.SaveCurrentModifiedScenesIfUserWantsTo())
            return;

        if (AssetDatabase.LoadAssetAtPath<SceneAsset>(ScenePath) != null &&
            !EditorUtility.DisplayDialog("Create Title Scene", ScenePath + " already exists. Rebuild it?", "Rebuild", "Cancel"))
            return;

        if (!AssetDatabase.IsValidFolder(SceneFolder))
            AssetDatabase.CreateFolder("Assets/_Project", "01_Scenes");

        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);

        var cameraGo = new GameObject("Main Camera");
        cameraGo.tag = "MainCamera";
        var camera = cameraGo.AddComponent<Camera>();
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.backgroundColor = new Color(0.10f, 0.12f, 0.16f, 1f);
        cameraGo.AddComponent<AudioListener>();

        new GameObject("EventSystem", typeof(EventSystem), typeof(InputSystemUIInputModule));

        var titleGo = new GameObject("TitleScreen");
        var controller = titleGo.AddComponent<TitleScreenController>();
        controller.font = AssetDatabase.LoadAssetAtPath<TMP_FontAsset>(FontPath);
        controller.gameSceneName = Path.GetFileNameWithoutExtension(GameScenePath);
        if (controller.font == null)
            Debug.LogWarning("[TitleSceneBuilder] " + FontPath + " not found. Korean text may not render; assign a Hangul TMP font on TitleScreen.");

        EditorSceneManager.SaveScene(scene, ScenePath);

        // Build Settings: TitleScene first, then the game scene.
        var scenes = EditorBuildSettings.scenes.Where(s => s.path != ScenePath).ToList();
        if (!scenes.Any(s => s.path == GameScenePath))
            scenes.Add(new EditorBuildSettingsScene(GameScenePath, true));
        scenes.Insert(0, new EditorBuildSettingsScene(ScenePath, true));
        EditorBuildSettings.scenes = scenes.ToArray();

        Debug.Log("[TitleSceneBuilder] Created " + ScenePath + " and set Build Settings: " +
                  string.Join(", ", EditorBuildSettings.scenes.Select(s => Path.GetFileNameWithoutExtension(s.path))));
    }
}
