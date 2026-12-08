using UnityEditor;

// Models under Assets/_Project/05_Art/Models are imported with Read/Write on.
// HeldOutline reads the mesh of the held obstacle to build its outline, and a non-readable mesh gets no outline.
public class ModelReadablePostprocessor : AssetPostprocessor
{
    private const string ModelRoot = "Assets/_Project/05_Art/Models/";

    private void OnPreprocessModel()
    {
        if (!assetPath.StartsWith(ModelRoot))
            return;
        var importer = (ModelImporter)assetImporter;
        if (!importer.isReadable)
            importer.isReadable = true;
    }
}
