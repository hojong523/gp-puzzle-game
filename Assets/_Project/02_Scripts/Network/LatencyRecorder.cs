using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using UnityEngine;

/// <summary>
/// Response latency and frame rate measurement (non-functional requirements: submit -> cup descent within 3.0 s,
/// 60 FPS while dragging). PlacementWebSocketClient marks the submit, the send, the response (with the server's
/// "timing" block) and the start of the cup descent; one row per submit is written to latency_results.csv in the
/// project folder (next to Assets; next to the _Data folder in a build). Summary: python tools/summarize_latency.py
///
/// Frame rate: frames are sampled while the left mouse button is held in a scene with a PlacementWebSocketClient
/// (dragging an obstacle), and the average / 1% low since the previous submit go into the same row.
/// </summary>
public static class LatencyRecorder
{
    public const string FileName = "latency_results.csv";
    private const string Header = "time,stage,path,llmCalls,llmSeconds,serverSeconds,prepSeconds,roundTripSeconds,networkSeconds,"
        + "holdSeconds,submitToResponseSeconds,submitToDescentSeconds,dragFpsAvg,dragFps1PctLow,dragFrames";

    [System.Serializable]
    public class ServerTiming
    {
        public string path;          // llm / cache / fallback / rule
        public float serverSeconds;
        public float llmSeconds;
        public int llmCalls;
    }

    public static bool Enabled = true;

    private static float _submit = -1f, _sent = -1f, _response = -1f;
    private static ServerTiming _timing;
    private static string _stage = "";
    private static readonly List<float> DragFrameTimes = new List<float>();

    public static void MarkSubmit(string stage)
    {
        _submit = Time.realtimeSinceStartup;
        _sent = _response = -1f;
        _timing = null;
        _stage = stage ?? "";
    }

    public static void MarkSent()
    {
        if (_submit >= 0f)
            _sent = Time.realtimeSinceStartup;
    }

    public static void MarkResponse(ServerTiming timing)
    {
        if (_submit < 0f)
            return;
        _response = Time.realtimeSinceStartup;
        _timing = timing;
    }

    // Called when the cup starts to descend; writes the row and resets for the next submit.
    public static void MarkDescentStart()
    {
        if (_submit < 0f || _response < 0f)
            return;
        float descent = Time.realtimeSinceStartup;
        float prep = _sent >= 0f ? _sent - _submit : 0f;
        float roundTrip = _sent >= 0f ? _response - _sent : _response - _submit;
        float server = _timing != null ? _timing.serverSeconds : 0f;
        DragFps(out float avg, out float low, out int frames);

        string row = string.Join(",",
            System.DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture),
            Csv(_stage),
            _timing != null && !string.IsNullOrEmpty(_timing.path) ? _timing.path : "unknown",
            (_timing != null ? _timing.llmCalls : 0).ToString(CultureInfo.InvariantCulture),
            F(_timing != null ? _timing.llmSeconds : 0f),
            F(server),
            F(prep),
            F(roundTrip),
            F(Mathf.Max(0f, roundTrip - server)),
            F(descent - _response),
            F(_response - _submit),
            F(descent - _submit),
            frames > 0 ? F(avg, "0.0") : "",
            frames > 0 ? F(low, "0.0") : "",
            frames.ToString(CultureInfo.InvariantCulture));

        Debug.Log($"[Latency] stage={_stage} path={(_timing != null ? _timing.path : "unknown")} | submit→response {(_response - _submit):F2}s "
            + $"(server {server:F2}s) | submit→descent {(descent - _submit):F2}s"
            + (frames > 0 ? $" | drag FPS avg {avg:F1}, 1% low {low:F1} ({frames} frames)" : ""));
        Append(row);

        _submit = _sent = _response = -1f;
        _timing = null;
        DragFrameTimes.Clear();
    }

    // Submit ended without a result (no region, disconnected, server fail): drop the measurement.
    public static void Cancel()
    {
        _submit = _sent = _response = -1f;
        _timing = null;
    }

    public static void SampleFrame(float unscaledDeltaTime)
    {
        if (Enabled && unscaledDeltaTime > 0f && Input.GetMouseButton(0))
            DragFrameTimes.Add(unscaledDeltaTime);
    }

    private static void DragFps(out float avg, out float low, out int frames)
    {
        frames = DragFrameTimes.Count;
        avg = low = 0f;
        if (frames == 0)
            return;
        float total = 0f;
        foreach (float dt in DragFrameTimes)
            total += dt;
        avg = frames / total;
        // 1% low: frame rate of the slowest 1% of frames (at least one frame)
        var sorted = new List<float>(DragFrameTimes);
        sorted.Sort((a, b) => b.CompareTo(a));
        int n = Mathf.Max(1, frames / 100);
        float slow = 0f;
        for (int i = 0; i < n; i++)
            slow += sorted[i];
        low = n / slow;
    }

    private static void Append(string row)
    {
        if (!Enabled)
            return;
        try
        {
            // 사용자 테스트: 실행 스크립트(run_user_test.bat)가 PARTICIPANT_ID를 넘기면 참가자별 파일에 쓴다
            string participant = System.Environment.GetEnvironmentVariable("PARTICIPANT_ID");
            string file = string.IsNullOrWhiteSpace(participant)
                ? FileName
                : Path.GetFileNameWithoutExtension(FileName) + "_" + participant.Trim() + Path.GetExtension(FileName);
            string path = Path.Combine(Path.GetDirectoryName(Application.dataPath), file);
            bool exists = File.Exists(path);
            var sb = new StringBuilder();
            if (!exists)
                sb.AppendLine(Header);
            sb.AppendLine(row);
            File.AppendAllText(path, sb.ToString(), new UTF8Encoding(true));
        }
        catch (IOException e)
        {
            Debug.LogWarning($"[Latency] Could not write {FileName}: {e.Message}");
        }
    }

    private static string F(float value, string format = "0.000") => value.ToString(format, CultureInfo.InvariantCulture);

    private static string Csv(string value) => value.Contains(",") ? $"\"{value.Replace("\"", "\"\"")}\"" : value;
}
