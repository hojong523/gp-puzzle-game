using UnityEngine;

// Quiet synthesized background music (no audio files): a 16-second loop of four soft pad chords
// (Cmaj7 - Am7 - Fmaj7 - G6) with a sparse plucked arpeggio. Built once, kept across scenes, started before the
// first scene loads. Volume is kept in PlayerPrefs ("BgmVolume") and changed from the pause menu, apart from the
// sound effects (GameSfx).
public static class GameMusic
{
    private const string VolumeKey = "BgmVolume";
    private const int SampleRate = 22050;
    private const float ChordSeconds = 4f;

    private static readonly float[][] Chords =
    {
        new[] { 130.81f, 196.00f, 246.94f, 329.63f },   // C3 G3 B3 E4   (Cmaj7)
        new[] { 110.00f, 196.00f, 261.63f, 329.63f },   // A2 G3 C4 E4   (Am7)
        new[] { 87.31f, 220.00f, 261.63f, 329.63f },    // F2 A3 C4 E4   (Fmaj7)
        new[] { 98.00f, 246.94f, 293.66f, 329.63f },    // G2 B3 D4 E4   (G6)
    };

    private static AudioSource _source;

    public static float Volume
    {
        get => PlayerPrefs.GetFloat(VolumeKey, 0.35f);
        set
        {
            PlayerPrefs.SetFloat(VolumeKey, Mathf.Clamp01(value));
            PlayerPrefs.Save();
            Apply();
        }
    }

    [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
    private static void Begin()
    {
        if (_source != null)
            return;
        var go = new GameObject("GameMusic");
        Object.DontDestroyOnLoad(go);
        _source = go.AddComponent<AudioSource>();
        _source.clip = BuildLoop();
        _source.loop = true;
        _source.playOnAwake = false;
        _source.spatialBlend = 0f;
        _source.priority = 200;
        Apply();
    }

    private static void Apply()
    {
        if (_source == null)
            return;
        _source.volume = Volume * 0.5f;     // music sits well under the effects
        if (Volume <= 0f)
            _source.Stop();
        else if (!_source.isPlaying)
            _source.Play();
    }

    // Nudges a frequency (by less than 0.04 Hz) so it fits a whole number of cycles in the loop: no click at the seam.
    private static float Whole(float f, float loopSeconds)
    {
        return Mathf.Round(f * loopSeconds) / loopSeconds;
    }

    private static AudioClip BuildLoop()
    {
        float loopSeconds = ChordSeconds * Chords.Length;
        int length = Mathf.RoundToInt(loopSeconds * SampleRate);
        var data = new float[length];

        for (int i = 0; i < length; i++)
        {
            float t = (float)i / SampleRate;
            float v = 0f;
            for (int c = 0; c < Chords.Length; c++)
            {
                // Each chord sounds for its 4 s with 1 s cross-fades into the neighbours (wrapping around the loop).
                float d = Mathf.Repeat(t - c * ChordSeconds + 0.5f, loopSeconds) - 0.5f;
                float env = Mathf.Clamp01(d + 0.5f) * Mathf.Clamp01(ChordSeconds + 0.5f - d);
                if (env <= 0f)
                    continue;
                env = env * env * (3f - 2f * env);
                foreach (float f in Chords[c])
                {
                    // Two slightly detuned sines per note for a soft, moving pad; whole cycles keep the loop seamless.
                    float a = Mathf.Sin(2f * Mathf.PI * Whole(f, loopSeconds) * t) + Mathf.Sin(2f * Mathf.PI * Whole(f * 1.003f, loopSeconds) * t);
                    v += a * env * 0.06f;
                }
            }
            data[i] = v;
        }

        // Sparse arpeggio: one plucked chord tone (an octave up) every second beat, quiet with a long decay.
        float beat = 0.5f;
        int plucks = Mathf.RoundToInt(loopSeconds / beat);
        int[] pattern = { 3, 1, 2, 1, 3, 2, 1, 2 };
        for (int p = 0; p < plucks; p += 2)
        {
            float start = p * beat;
            float[] chord = Chords[Mathf.FloorToInt(start / ChordSeconds) % Chords.Length];
            float f = chord[pattern[(p / 2) % pattern.Length]] * 2f;
            int s0 = Mathf.RoundToInt(start * SampleRate);
            int n = Mathf.RoundToInt(1.6f * SampleRate);
            for (int k = 0; k < n; k++)
            {
                float u = (float)k / SampleRate;
                float env = Mathf.Min(1f, u / 0.01f) * Mathf.Exp(-u * 3.2f);
                float w = 2f * Mathf.PI * f * u;
                data[(s0 + k) % length] += (Mathf.Sin(w) + 0.3f * Mathf.Sin(2f * w)) * env * 0.07f;
            }
        }

        float peak = 0f;
        foreach (float x in data) peak = Mathf.Max(peak, Mathf.Abs(x));
        float gain = peak > 0f ? 0.5f / peak : 1f;
        for (int i = 0; i < length; i++) data[i] *= gain;

        AudioClip clip = AudioClip.Create("bgm_loop", length, 1, SampleRate, false);
        clip.SetData(data, 0);
        return clip;
    }
}
