using System.Collections.Generic;
using UnityEngine;
using System.IO;

public class GeometryCollector : MonoBehaviour
{
    void Start()
    {
        CollectAndSave();
    }

    public void CollectAndSave()
    {
        ObjectSemantic[] objects = FindObjectsOfType<ObjectSemantic>();

        // 🔹 테이블 Transform 가져오기
        GameObject tableObj = GameObject.Find("Table_01");
        if (tableObj == null)
        {
            Debug.LogError("Table_01 not found in scene.");
            return;
        }
        Transform tableTransform = tableObj.transform;

        // 🔹 저장 경로
        string filePath = Path.Combine(Application.dataPath, "SceneGeometry.txt");

        using (StreamWriter writer = new StreamWriter(filePath))
        {
            writer.WriteLine("Scene Geometry Data");
            writer.WriteLine("====================");

            foreach (ObjectSemantic obj in objects)
            {
                Vector3 worldPos = obj.transform.position;

                // 🔹 Table-relative position (좌표 변환 핵심)
                Vector3 tableRelPos = tableTransform.InverseTransformPoint(worldPos);

                Collider col = obj.GetComponent<Collider>();
                Vector3 size = col != null
                    ? col.bounds.size
                    : obj.GetComponent<Renderer>().bounds.size;

                string line =
                    $"{obj.name} | " +
                    $"Type: {obj.objectType} | " +
                    $"WorldPos: ({worldPos.x:F2}, {worldPos.y:F2}, {worldPos.z:F2}) | " +
                    $"TableRelPos: ({tableRelPos.x:F2}, {tableRelPos.y:F2}, {tableRelPos.z:F2}) | " +
                    $"Size: ({size.x:F2}, {size.y:F2}, {size.z:F2}) | " +
                    $"Weight: {obj.weightKg}";

                writer.WriteLine(line);
            }
        }

        Debug.Log($"Geometry data saved to: {filePath}");
    }
}
