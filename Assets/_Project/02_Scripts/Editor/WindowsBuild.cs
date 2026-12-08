using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEngine;

// Tools > Graduate Game > Build Windows (User Test)
// Builds the scenes in Build Settings (TitleScene, SampleScene) as a release Windows player into Builds/Windows/,
// next to which run_user_test.bat is copied. The server is not part of the build: run_user_test.bat starts it.
public static class WindowsBuild
{
    private const string OutputDir = "Builds/Windows";
    private const string ExeName = "CupPlacementGame.exe";

    [MenuItem("Tools/Graduate Game/Build Windows (User Test)")]
    private static void Build()
    {
        string[] scenes = EditorBuildSettings.scenes.Where(s => s.enabled).Select(s => s.path).ToArray();
        if (scenes.Length == 0)
        {
            EditorUtility.DisplayDialog("Build Windows", "No scenes are enabled in Build Settings.", "OK");
            return;
        }

        Directory.CreateDirectory(OutputDir);
        var options = new BuildPlayerOptions
        {
            scenes = scenes,
            locationPathName = Path.Combine(OutputDir, ExeName),
            target = BuildTarget.StandaloneWindows64,
            options = BuildOptions.None,
        };
        PlayerSettings.runInBackground = true;      // the result must arrive even when the window loses focus
        BuildReport report = BuildPipeline.BuildPlayer(options);
        if (report.summary.result != BuildResult.Succeeded)
        {
            EditorUtility.DisplayDialog("Build Windows", "Build failed: " + report.summary.result + " (see the Console).", "OK");
            return;
        }

        string projectRoot = Path.GetDirectoryName(Application.dataPath);
        string script = Path.Combine(projectRoot, "run_user_test.bat");
        if (File.Exists(script))
            File.Copy(script, Path.Combine(OutputDir, "run_user_test.bat"), true);
        Debug.Log($"[WindowsBuild] Built {scenes.Length} scenes to {Path.GetFullPath(OutputDir)} " +
                  $"({report.summary.totalSize / (1024 * 1024)} MB, {report.summary.totalTime.TotalSeconds:F0} s)");
        EditorUtility.RevealInFinder(Path.Combine(OutputDir, ExeName));
    }
}
