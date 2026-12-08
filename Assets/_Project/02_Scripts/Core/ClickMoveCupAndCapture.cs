using System;
using System.IO;
using UnityEngine;
using UnityEngine.EventSystems;

public class ClickMoveCupAndCapture : MonoBehaviour
{
    [Header("References")]
    [SerializeField] private Transform cup;
    [SerializeField] private Camera raycastCamera;   // 鼠标射线相机（为空则用 Camera.main）
    [SerializeField] private Camera captureCamera;   // 截图相机（为空则用 Camera.main）

    [Header("Desk Filter (IMPORTANT)")]
    [Tooltip("只勾选桌面所在的 Layer（推荐把桌面设为 Desk Layer）")]
    [SerializeField] private LayerMask deskLayerMask;

    [Tooltip("true：RaycastAll 找到射线上的桌面命中（点到桌上物体也没问题）。false：只对 deskLayerMask 做 Raycast（需要桌上物体不在 Desk layer）。")]
    [SerializeField] private bool useRaycastAllToFindDesk = true;

    [Header("Move Settings")]
    [SerializeField] private float moveSpeed = 1.5f;     // 米/秒
    [SerializeField] private float stopDistance = 0.01f; // 到位阈值
    [SerializeField] private float yOffset = 0.0f;       // 杯子离桌面高度微调
    [SerializeField] private bool keepCupRotation = true;

    [Header("Capture Settings")]
    [Tooltip("true：杯子移动到位后截图；false：点击立刻截图")]
    [SerializeField] private bool captureAfterMove = true;

    [SerializeField] private int outputWidth = 1920;
    [SerializeField] private int outputHeight = 1080;

    [Header("Capture Path (Full Path)")]
    [Tooltip("手动填写完整路径(含文件名)。支持占位符：{time} {w} {h}\n例：D:/Shots/shot_{time}_{w}x{h}.png")]
    [SerializeField] private string outputFullPathTemplate = "D:/UnityShots/shot_{time}_{w}x{h}.png";

    [Header("Optional Crop (位置/大小)")]
    [SerializeField] private bool enableCrop = false;
    [Tooltip("裁剪矩形单位：像素；原点在左下角（ReadPixels 规则）")]
    [SerializeField] private Rect cropRectPixels = new Rect(0, 0, 1920, 1080);

    [Header("Optional Metadata")]
    [SerializeField] private bool saveMetaJson = true;

    private Vector3 _targetPos;
    private bool _moving = false;
    private bool _pendingCapture = false;
    private Vector3 _lastDeskHitPoint;

    private void Awake()
    {
        if (cup == null)
            Debug.LogError("[ClickMoveCupAndCapture] Cup reference is missing.");
    }

    private void Update()
    {
        HandleClick();
        HandleMove();
    }

    private void HandleClick()
    {
        if (!Input.GetMouseButtonDown(0)) return;

        // 避免点 UI 时触发
        if (EventSystem.current != null && EventSystem.current.IsPointerOverGameObject())
            return;

        Camera cam = raycastCamera != null ? raycastCamera : Camera.main;
        if (cam == null) return;

        Ray ray = cam.ScreenPointToRay(Input.mousePosition);

        bool hitDesk = false;
        RaycastHit hit;

        if (useRaycastAllToFindDesk)
        {
            hitDesk = TryGetDeskHitByRaycastAll(ray, out hit);
        }
        else
        {
            // 只检测桌面层（要求桌上物体不要在 Desk layer）
            hitDesk = Physics.Raycast(ray, out hit, 500f, deskLayerMask, QueryTriggerInteraction.Ignore);
        }

        if (!hitDesk) return;

        _lastDeskHitPoint = hit.point;
        _targetPos = hit.point + Vector3.up * yOffset;
        _moving = true;

        if (!captureAfterMove)
        {
            CaptureNow();
        }
        else
        {
            _pendingCapture = true;
        }
    }

    private void HandleMove()
    {
        if (!_moving || cup == null) return;

        Vector3 current = cup.position;
        Vector3 next = Vector3.MoveTowards(current, _targetPos, moveSpeed * Time.deltaTime);

        if (keepCupRotation)
        {
            cup.position = next;
        }
        else
        {
            cup.position = next;
        }

        if (Vector3.Distance(cup.position, _targetPos) <= stopDistance)
        {
            cup.position = _targetPos;
            _moving = false;

            if (_pendingCapture)
            {
                _pendingCapture = false;
                CaptureNow();
            }
        }
    }

    private bool TryGetDeskHitByRaycastAll(Ray ray, out RaycastHit deskHit)
    {
        deskHit = default;

        RaycastHit[] hits = Physics.RaycastAll(ray, 500f, ~0, QueryTriggerInteraction.Ignore);
        if (hits == null || hits.Length == 0) return false;

        Array.Sort(hits, (a, b) => a.distance.CompareTo(b.distance));

        // 找射线上的“桌面层”命中（哪怕在其它物体后面）
        for (int i = 0; i < hits.Length; i++)
        {
            var h = hits[i];
            int layer = h.collider.gameObject.layer;
            if (((1 << layer) & deskLayerMask) != 0)
            {
                deskHit = h;
                return true;
            }
        }

        return false;
    }

    private void CaptureNow()
    {
        Camera cam = captureCamera != null ? captureCamera : Camera.main;
        if (cam == null)
        {
            Debug.LogWarning("[ClickMoveCupAndCapture] No capture camera found.");
            return;
        }

        if (string.IsNullOrWhiteSpace(outputFullPathTemplate))
        {
            Debug.LogError("[ClickMoveCupAndCapture] outputFullPathTemplate is empty. Please fill a full path in Inspector.");
            return;
        }

        // 用毫秒防止同一秒内多次截图覆盖
        string time = DateTime.Now.ToString("yyyy-MM-dd_HH-mm-ss_fff");

        string fullPath = outputFullPathTemplate
            .Replace("{time}", time)
            .Replace("{w}", outputWidth.ToString())
            .Replace("{h}", outputHeight.ToString());

        // 没写扩展名则默认 .png
        if (string.IsNullOrWhiteSpace(Path.GetExtension(fullPath)))
            fullPath += ".png";

        // 确保目录存在
        string dir = Path.GetDirectoryName(fullPath);
        if (!string.IsNullOrWhiteSpace(dir))
            Directory.CreateDirectory(dir);

        // 截图写入
        SaveCameraPNG(cam, outputWidth, outputHeight, fullPath, enableCrop ? (Rect?)cropRectPixels : null);

        // 可选：保存同名 json
        if (saveMetaJson)
        {
            string baseName = Path.GetFileNameWithoutExtension(fullPath);
            string metaPath = Path.Combine(dir ?? "", baseName + ".json");

            string json = JsonUtility.ToJson(new CaptureMeta
            {
                timestamp = time,
                deskHitPoint = _lastDeskHitPoint,
                cupPosition = cup != null ? cup.position : Vector3.zero,
                outputWidth = outputWidth,
                outputHeight = outputHeight,
                cropEnabled = enableCrop,
                cropRect = cropRectPixels,
                savedPngPath = fullPath
            }, true);

            File.WriteAllText(metaPath, json);
        }

        Debug.Log($"[ClickMoveCupAndCapture] Saved PNG: {fullPath}");
    }

    private static void SaveCameraPNG(Camera cam, int width, int height, string path, Rect? cropRect)
    {
        RenderTexture rt = new RenderTexture(width, height, 24);
        RenderTexture prevActive = RenderTexture.active;
        RenderTexture prevCamRT = cam.targetTexture;

        cam.targetTexture = rt;
        cam.Render();

        RenderTexture.active = rt;

        Rect readRect = cropRect ?? new Rect(0, 0, width, height);

        // 边界保护
        readRect.x = Mathf.Clamp(readRect.x, 0, width - 1);
        readRect.y = Mathf.Clamp(readRect.y, 0, height - 1);
        readRect.width = Mathf.Clamp(readRect.width, 1, width - readRect.x);
        readRect.height = Mathf.Clamp(readRect.height, 1, height - readRect.y);

        Texture2D tex = new Texture2D((int)readRect.width, (int)readRect.height, TextureFormat.RGBA32, false);
        tex.ReadPixels(readRect, 0, 0);
        tex.Apply();

        byte[] png = tex.EncodeToPNG();
        File.WriteAllBytes(path, png);

        // 还原
        cam.targetTexture = prevCamRT;
        RenderTexture.active = prevActive;

        UnityEngine.Object.Destroy(rt);
        UnityEngine.Object.Destroy(tex);
    }

    [Serializable]
    private class CaptureMeta
    {
        public string timestamp;
        public Vector3 deskHitPoint;
        public Vector3 cupPosition;
        public int outputWidth;
        public int outputHeight;
        public bool cropEnabled;
        public Rect cropRect;
        public string savedPngPath;
    }
}
