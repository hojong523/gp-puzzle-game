using System.Collections.Generic;
using System.Globalization;
using System.IO;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

// Tools > Graduate Game > Apply Visual Model        : put one 3D model on one target (window)
// Tools > Graduate Game > Apply Built-in Models     : put the generated models (tools/make_models.py) on all obstacles,
//                                                     the table and the cup in one go
// The root collider is never changed, so distances, sizeMeters sent to the server and the overlap check keep the same size.
//   - The model is placed under a child "Visual" and fitted to the current size (centered on XZ).
//   - Fit "Inside": fits inside the whole box (keep proportions or stretch).
//     Fit "Footprint": fits only the XZ footprint, the height follows the model (e.g. an open laptop on a flat collider).
//   - Align "Bottom": model bottom on the box bottom. "Top": model top on the box top (a table whose legs hang below).
//   - The root's own cube/cylinder renderer is removed. Colliders inside the model are removed.
//   - For OBJ models, URP Lit materials are created from the .mtl file (OBJ materials would be pink in URP).
public class VisualModelSwapper : EditorWindow
{
    public enum FitMode { Inside, Footprint }
    public enum Align { Bottom, Top }

    private GameObject target;
    private GameObject model;
    private Vector3 modelRotation;
    private bool keepProportions = true;
    private FitMode fitMode = FitMode.Inside;
    private Align align = Align.Bottom;

    private const string ModelRoot = "Assets/_Project/05_Art/Models";
    private const string GameScenePath = "Assets/Scenes/SampleScene.unity";

    [MenuItem("Tools/Graduate Game/Apply Visual Model")]
    private static void Open()
    {
        GetWindow<VisualModelSwapper>("Apply Visual Model");
    }

    private void OnGUI()
    {
        EditorGUILayout.HelpBox(
            "Target: obstacle prefab (Assets/_Project/03_Prefabs/Obstacles) or a scene object (Table_01, CoffeeCup_01).\n" +
            "Model: FBX/OBJ or prefab. The collider keeps its size; only the look changes.", MessageType.Info);

        target = (GameObject)EditorGUILayout.ObjectField("Target", target, typeof(GameObject), true);
        model = (GameObject)EditorGUILayout.ObjectField("Model", model, typeof(GameObject), false);
        modelRotation = EditorGUILayout.Vector3Field("Model rotation (deg)", modelRotation);
        fitMode = (FitMode)EditorGUILayout.EnumPopup(new GUIContent("Fit",
            "Inside: fit inside the whole box. Footprint: fit the XZ footprint only; the height follows the model."), fitMode);
        align = (Align)EditorGUILayout.EnumPopup(new GUIContent("Align", "Bottom: on the box bottom. Top: model top on the box top."), align);
        using (new EditorGUI.DisabledScope(fitMode == FitMode.Footprint))
            keepProportions = EditorGUILayout.Toggle(new GUIContent("Keep proportions",
                "On: uniform scale that fits inside the collider. Off: stretch to the collider size on each axis."), keepProportions);

        using (new EditorGUI.DisabledScope(target == null || model == null))
        {
            if (GUILayout.Button("Apply"))
                Apply(target, model, modelRotation, fitMode, align, keepProportions);
        }
    }

    // ---------------- Batch: generated models ----------------
    [MenuItem("Tools/Graduate Game/Apply Built-in Models")]
    private static void ApplyBuiltInModels()
    {
        if (!EditorUtility.DisplayDialog("Apply Built-in Models",
                "Put the generated models (Assets/_Project/05_Art/Models) on the obstacle prefabs, Table_01 and CoffeeCup_01 in SampleScene.\n" +
                "Colliders are not changed. Undo with git if needed.", "Apply", "Cancel"))
            return;

        var obstacles = new (string prefab, string model, FitMode fit)[]
        {
            ("Assets/_Project/03_Prefabs/Obstacles/Laptop_01.prefab", "Laptop", FitMode.Footprint),
            ("Assets/_Project/03_Prefabs/Obstacles/Phone_01.prefab", "Phone", FitMode.Inside),
            ("Assets/_Project/03_Prefabs/Obstacles/Book_01.prefab", "Book", FitMode.Inside),
            ("Assets/_Project/03_Prefabs/Obstacles/Plant_01.prefab", "Plant", FitMode.Inside),
            ("Assets/_Project/03_Prefabs/Obstacles/Tablet_01.prefab", "Tablet", FitMode.Inside),
            ("Assets/_Project/03_Prefabs/Obstacles/PowerStrip_01.prefab", "PowerStrip", FitMode.Inside),
            ("Assets/_Project/03_Prefabs/Obstacles/OpenNotebook_01.prefab", "OpenNotebook", FitMode.Inside),
            ("Assets/_Project/03_Prefabs/Obstacles/PencilCase_01.prefab", "PencilCase", FitMode.Inside),
            ("Assets/_Project/03_Prefabs/Obstacles/Tumbler_01.prefab", "Tumbler", FitMode.Inside),
            ("Assets/_Project/03_Prefabs/Obstacles/PlateTray_01.prefab", "PlateTray", FitMode.Inside),
        };
        foreach (var o in obstacles)
        {
            GameObject prefab = AssetDatabase.LoadAssetAtPath<GameObject>(o.prefab);
            GameObject m = LoadModel(o.model);
            if (prefab != null && m != null)
                Apply(prefab, m, Vector3.zero, o.fit, Align.Bottom, true);
        }

        if (!EditorSceneManager.SaveCurrentModifiedScenesIfUserWantsTo())
            return;
        var scene = EditorSceneManager.OpenScene(GameScenePath, OpenSceneMode.Single);
        GameObject table = GameObject.Find("Table_01");
        GameObject cup = GameObject.Find("CoffeeCup_01");
        if (table != null) Apply(table, LoadModel("Table"), Vector3.zero, FitMode.Footprint, Align.Top, true);
        if (cup != null) Apply(cup, LoadModel("CoffeeMug"), Vector3.zero, FitMode.Inside, Align.Bottom, true);
        PlaceRoom(table);
        EditorSceneManager.SaveScene(scene);
        Debug.Log("[VisualModelSwapper] Applied the built-in models to the obstacle prefabs, Table_01 and CoffeeCup_01.");
    }

    // ---------------- Room (background) ----------------
    // Puts the room model (Models/PolyHaven/Room, tools/make_clean_assets.py --room) around the table: floor under the
    // desk legs (0.74 m below the table top), walls behind and at the sides. No colliders and no shadows cast, so it
    // changes neither the physics nor the lighting of the table. The name "Room" is added to the distance exclusion list
    // of StablePlacementFinder so the room is never sent to the server as a nearby object.
    private const float DeskHeight = 0.74f;

    private static void PlaceRoom(GameObject table)
    {
        string path = $"{ModelRoot}/PolyHaven/Room/Room.obj";
        GameObject model = AssetDatabase.LoadAssetAtPath<GameObject>(path);
        if (model == null)
        {
            Debug.LogWarning("[VisualModelSwapper] Room model not found: " + path + " (python tools/make_clean_assets.py --room ...)");
            return;
        }

        GameObject old = GameObject.Find("Room");
        if (old != null)
            Object.DestroyImmediate(old);

        var room = new GameObject("Room");
        Vector3 origin = Vector3.zero;
        Collider tableCollider = table != null ? table.GetComponent<Collider>() : null;
        if (tableCollider != null)
            origin = new Vector3(tableCollider.bounds.center.x, tableCollider.bounds.max.y - DeskHeight, tableCollider.bounds.center.z);
        else
            origin.y = 0.05f - DeskHeight;
        room.transform.position = origin;

        GameObject instance = PrefabUtility.InstantiatePrefab(model, room.transform) as GameObject;
        if (instance == null)
            instance = Object.Instantiate(model, room.transform);
        instance.transform.localPosition = Vector3.zero;
        instance.transform.localRotation = Quaternion.identity;
        instance.transform.localScale = Vector3.one;
        foreach (Collider c in instance.GetComponentsInChildren<Collider>(true))
            Object.DestroyImmediate(c);
        ApplyMtlMaterials(instance, path);
        foreach (Transform t in instance.GetComponentsInChildren<Transform>(true))
            t.gameObject.name = "Room";
        foreach (Renderer r in instance.GetComponentsInChildren<Renderer>(true))
        {
            r.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
            r.receiveShadows = true;
        }

        // Large floor plant in the back right corner (Models/PolyHaven/FloorPlant, Poly Haven potted_plant_02).
        // It sits on the floor 1.9 m right of the desk center, in front of the back wall (make_clean_assets.ROOM_BACK_Z = 1.35).
        string plantPath = $"{ModelRoot}/PolyHaven/FloorPlant/FloorPlant.obj";
        GameObject plantModel = AssetDatabase.LoadAssetAtPath<GameObject>(plantPath);
        if (plantModel != null)
        {
            GameObject plant = PrefabUtility.InstantiatePrefab(plantModel, room.transform) as GameObject;
            if (plant == null)
                plant = Object.Instantiate(plantModel, room.transform);
            plant.transform.localPosition = new Vector3(1.9f, 0f, 0.93f);
            plant.transform.localRotation = Quaternion.Euler(0f, 20f, 0f);
            plant.transform.localScale = Vector3.one;
            foreach (Collider c in plant.GetComponentsInChildren<Collider>(true))
                Object.DestroyImmediate(c);
            ApplyMtlMaterials(plant, plantPath);
            foreach (Transform t in plant.GetComponentsInChildren<Transform>(true))
                t.gameObject.name = "Room";
            foreach (Renderer r in plant.GetComponentsInChildren<Renderer>(true))
                r.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
        }

        foreach (StablePlacementFinder finder in Object.FindObjectsByType<StablePlacementFinder>(FindObjectsSortMode.None))
        {
            string csv = finder.excludeDistanceTargetNamesCsv ?? "";
            bool listed = false;
            foreach (string n in csv.Split(','))
                listed |= n.Trim().Equals("Room", System.StringComparison.OrdinalIgnoreCase);
            if (!listed)
            {
                finder.excludeDistanceTargetNamesCsv = string.IsNullOrEmpty(csv) ? "Room" : csv + ",Room";
                EditorUtility.SetDirty(finder);
            }
        }
        EditorSceneManager.MarkSceneDirty(room.scene);
        Debug.Log("[VisualModelSwapper] Placed the room around the table at floor height " + origin.y.ToString("F3"));
    }

    // A Poly Haven model converted by tools/polyhaven_to_obj.py (Models/PolyHaven/<name>/<name>.obj) wins over
    // the generated one (Models/<name>/<name>.obj).
    private static GameObject LoadModel(string name)
    {
        string polyHaven = $"{ModelRoot}/PolyHaven/{name}/{name}.obj";
        GameObject ph = AssetDatabase.LoadAssetAtPath<GameObject>(polyHaven);
        if (ph != null)
            return ph;
        string path = $"{ModelRoot}/{name}/{name}.obj";
        GameObject m = AssetDatabase.LoadAssetAtPath<GameObject>(path);
        if (m == null)
            Debug.LogWarning("[VisualModelSwapper] Model not found: " + path + " (run python tools/make_models.py)");
        return m;
    }

    // ---------------- Apply ----------------
    public static void Apply(GameObject target, GameObject model, Vector3 rotation, FitMode fit, Align align, bool keepProportions)
    {
        if (target == null || model == null)
            return;

        string prefabPath = PrefabUtility.IsPartOfPrefabAsset(target) ? AssetDatabase.GetAssetPath(target) : null;
        GameObject root = prefabPath != null ? PrefabUtility.LoadPrefabContents(prefabPath) : target;
        if (prefabPath == null)
            Undo.RegisterFullObjectHierarchyUndo(root, "Apply Visual Model");

        try
        {
            if (!ApplyTo(root, model, rotation, fit, align, keepProportions))
                return;

            if (prefabPath != null)
                PrefabUtility.SaveAsPrefabAsset(root, prefabPath);
            else
                EditorSceneManager.MarkSceneDirty(root.scene);

            Debug.Log("[VisualModelSwapper] Applied " + model.name + " to " + (prefabPath ?? root.name));
        }
        finally
        {
            if (prefabPath != null)
                PrefabUtility.UnloadPrefabContents(root);
        }
    }

    private static bool ApplyTo(GameObject root, GameObject model, Vector3 rotation, FitMode fit, Align align, bool keepProportions)
    {
        // Size to fill: the root renderer (current primitive look) or, after a previous swap, the root collider.
        Bounds targetBounds;
        MeshRenderer rootRenderer = root.GetComponent<MeshRenderer>();
        Collider rootCollider = root.GetComponent<Collider>();
        if (rootRenderer != null)
            targetBounds = rootRenderer.bounds;
        else if (rootCollider is BoxCollider box)
            targetBounds = new Bounds(root.transform.TransformPoint(box.center), Vector3.Scale(box.size, root.transform.lossyScale));
        else if (rootCollider is CapsuleCollider capsule)
            targetBounds = new Bounds(root.transform.TransformPoint(capsule.center),
                Vector3.Scale(new Vector3(capsule.radius * 2f, capsule.height, capsule.radius * 2f), root.transform.lossyScale));
        else
        {
            EditorUtility.DisplayDialog("Apply Visual Model", root.name + " needs its own MeshRenderer, BoxCollider or CapsuleCollider to know the size.", "OK");
            return false;
        }

        Transform old = root.transform.Find("Visual");
        if (old != null)
            Object.DestroyImmediate(old.gameObject);

        // Holder cancels the root's (non-uniform) scale so the model is not distorted.
        var holder = new GameObject("Visual");
        holder.transform.SetParent(root.transform, false);
        Vector3 s = root.transform.lossyScale;
        holder.transform.localScale = new Vector3(1f / s.x, 1f / s.y, 1f / s.z);

        GameObject instance = PrefabUtility.InstantiatePrefab(model, holder.transform) as GameObject;
        if (instance == null)
            instance = Object.Instantiate(model, holder.transform);
        instance.transform.localPosition = Vector3.zero;
        instance.transform.localRotation = Quaternion.Euler(rotation);
        instance.transform.localScale = Vector3.one;

        foreach (Collider c in instance.GetComponentsInChildren<Collider>(true))
            Object.DestroyImmediate(c);
        foreach (Transform t in holder.GetComponentsInChildren<Transform>(true))
            t.gameObject.layer = root.layer;
        ApplyMtlMaterials(instance, AssetDatabase.GetAssetPath(model));

        if (!TryGetBounds(instance, out Bounds modelBounds))
        {
            Object.DestroyImmediate(holder);
            EditorUtility.DisplayDialog("Apply Visual Model", "The model has no renderers.", "OK");
            return false;
        }

        // Fit
        Vector3 ratio = new Vector3(SafeRatio(targetBounds.size.x, modelBounds.size.x),
                                    SafeRatio(targetBounds.size.y, modelBounds.size.y),
                                    SafeRatio(targetBounds.size.z, modelBounds.size.z));
        if (fit == FitMode.Footprint)
            instance.transform.localScale = Vector3.one * Mathf.Min(ratio.x, ratio.z);
        else
            instance.transform.localScale = keepProportions ? Vector3.one * Mathf.Min(ratio.x, Mathf.Min(ratio.y, ratio.z)) : ratio;

        // Align: centered on XZ, bottom (or top) on the box
        TryGetBounds(instance, out modelBounds);
        float dy = align == Align.Top ? targetBounds.max.y - modelBounds.max.y : targetBounds.min.y - modelBounds.min.y;
        instance.transform.position += new Vector3(targetBounds.center.x - modelBounds.center.x, dy, targetBounds.center.z - modelBounds.center.z);

        // The primitive look is replaced by the model. The collider stays as it is.
        if (rootRenderer != null)
        {
            Object.DestroyImmediate(rootRenderer);
            MeshFilter filter = root.GetComponent<MeshFilter>();
            if (filter != null)
                Object.DestroyImmediate(filter);
        }
        return true;
    }

    // ---------------- Materials for OBJ (.mtl -> URP Lit) ----------------
    private static void ApplyMtlMaterials(GameObject instance, string modelPath)
    {
        if (string.IsNullOrEmpty(modelPath) || !modelPath.EndsWith(".obj", System.StringComparison.OrdinalIgnoreCase))
            return;
        string mtlPath = Path.ChangeExtension(modelPath, ".mtl");
        if (!File.Exists(mtlPath))
            return;

        var ordered = new List<Material>();
        Dictionary<string, Material> materials = LoadMtl(mtlPath, ordered);
        foreach (Renderer r in instance.GetComponentsInChildren<Renderer>(true))
        {
            Material[] shared = r.sharedMaterials;
            for (int i = 0; i < shared.Length; i++)
            {
                // By name (the importer names materials after 'usemtl'); otherwise by order (submeshes follow the .mtl order).
                string key = shared[i] != null ? shared[i].name : "";
                if (materials.TryGetValue(key, out Material m))
                    shared[i] = m;
                else if (i < ordered.Count)
                    shared[i] = ordered[i];
            }
            r.sharedMaterials = shared;
        }
    }

    // Creates (or updates) one material asset per newmtl entry next to the model: Materials/<name>.mat
    private static Dictionary<string, Material> LoadMtl(string mtlPath, List<Material> ordered)
    {
        var result = new Dictionary<string, Material>();
        string folder = Path.GetDirectoryName(mtlPath).Replace('\\', '/');
        string matFolder = folder + "/Materials";
        if (!AssetDatabase.IsValidFolder(matFolder))
            AssetDatabase.CreateFolder(folder, "Materials");

        Shader shader = Shader.Find("Universal Render Pipeline/Lit") ?? Shader.Find("Standard");

        // Parse: newmtl <name> / Kd r g b / map_Kd <file> / map_Bump <file> (normal map, OpenGL convention)
        var entries = new List<(string name, Color color, string texture, string normal)>();
        var doubleSided = new HashSet<string>();
        foreach (string raw in File.ReadAllLines(mtlPath))
        {
            string line = raw.Trim();
            if (line.StartsWith("newmtl "))
            {
                entries.Add((line.Substring(7).Trim(), Color.white, null, null));
            }
            else if (entries.Count > 0 && line == "# unity: double_sided")
            {
                doubleSided.Add(entries[entries.Count - 1].name);
            }
            else if (entries.Count > 0 && line.StartsWith("map_Bump "))
            {
                var e = entries[entries.Count - 1];
                e.normal = line.Substring(9).Trim();
                entries[entries.Count - 1] = e;
            }
            else if (entries.Count > 0 && line.StartsWith("Kd "))
            {
                string[] p = line.Split(' ');
                var e = entries[entries.Count - 1];
                e.color = new Color(float.Parse(p[1], CultureInfo.InvariantCulture), float.Parse(p[2], CultureInfo.InvariantCulture),
                                    float.Parse(p[3], CultureInfo.InvariantCulture));
                entries[entries.Count - 1] = e;
            }
            else if (entries.Count > 0 && line.StartsWith("map_Kd "))
            {
                var e = entries[entries.Count - 1];
                e.texture = line.Substring(7).Trim();
                entries[entries.Count - 1] = e;
            }
        }

        foreach (var e in entries)
        {
            Material m = CreateOrUpdateMaterial($"{matFolder}/{e.name}.mat", shader, e.color,
                e.texture != null ? AssetDatabase.LoadAssetAtPath<Texture2D>($"{folder}/{e.texture}") : null);
            if (e.normal != null)
                SetNormalMap(m, $"{folder}/{e.normal}");
            m.SetFloat("_Cull", doubleSided.Contains(e.name) ? 0f : 2f);     // 0 = Off (양면), 2 = Back
            m.doubleSidedGI = doubleSided.Contains(e.name);
            result[e.name] = m;
            ordered.Add(m);
        }
        AssetDatabase.SaveAssets();
        return result;
    }

    private static Material CreateOrUpdateMaterial(string path, Shader shader, Color color, Texture2D texture)
    {
        Material m = AssetDatabase.LoadAssetAtPath<Material>(path);
        if (m == null)
        {
            m = new Material(shader);
            AssetDatabase.CreateAsset(m, path);
        }
        m.shader = shader;
        m.SetColor("_BaseColor", color);
        m.color = color;
        m.SetFloat("_Smoothness", 0.25f);
        if (texture != null)
        {
            m.SetTexture("_BaseMap", texture);
            m.mainTexture = texture;
        }
        EditorUtility.SetDirty(m);
        return m;
    }

    // Marks the texture as a normal map and puts it on the URP Lit material.
    private static void SetNormalMap(Material m, string texturePath)
    {
        if (AssetImporter.GetAtPath(texturePath) is TextureImporter importer && importer.textureType != TextureImporterType.NormalMap)
        {
            importer.textureType = TextureImporterType.NormalMap;
            importer.SaveAndReimport();
        }
        Texture2D normal = AssetDatabase.LoadAssetAtPath<Texture2D>(texturePath);
        if (normal == null)
            return;
        m.SetTexture("_BumpMap", normal);
        m.SetFloat("_BumpScale", 1f);
        m.EnableKeyword("_NORMALMAP");
        EditorUtility.SetDirty(m);
    }

    private static float SafeRatio(float wanted, float actual)
    {
        return actual > 1e-5f ? wanted / actual : 1f;
    }

    private static bool TryGetBounds(GameObject go, out Bounds bounds)
    {
        bounds = new Bounds();
        bool found = false;
        foreach (Renderer r in go.GetComponentsInChildren<Renderer>(true))
        {
            if (!found) { bounds = r.bounds; found = true; }
            else bounds.Encapsulate(r.bounds);
        }
        return found;
    }
}
