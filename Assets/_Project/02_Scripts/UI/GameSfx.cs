using System.Collections.Generic;
using UnityEngine;

// Small synthesized sound effects (no audio files): short sine/harmonic tones with a fast attack and decay.
// Volume is kept in PlayerPrefs ("SfxVolume") and changed from the pause menu.
public static class GameSfx
{
    public enum Sound { Place, Remove, Submit, Success, Fail, Star, Click }

    private const string VolumeKey = "SfxVolume";
    private const int SampleRate = 44100;

    private static AudioSource _source;
    private static readonly Dictionary<Sound, AudioClip> Clips = new Dictionary<Sound, AudioClip>();

    public static float Volume
    {
        get => PlayerPrefs.GetFloat(VolumeKey, 0.7f);
        set
        {
            PlayerPrefs.SetFloat(VolumeKey, Mathf.Clamp01(value));
            PlayerPrefs.Save();
        }
    }

    public static void Play(Sound sound)
    {
        if (Volume <= 0f)
            return;
        if (_source == null)
        {
            var go = new GameObject("GameSfx");
            Object.DontDestroyOnLoad(go);
            _source = go.AddComponent<AudioSource>();
            _source.playOnAwake = false;
            _source.spatialBlend = 0f;
        }
        _source.PlayOneShot(Clip(sound), Volume);
    }

    private static AudioClip Clip(Sound sound)
    {
        if (Clips.TryGetValue(sound, out AudioClip clip) && clip != null)
            return clip;

        switch (sound)
        {
            case Sound.Place: clip = Notes("sfx_place", new[] { 660f }, 0.07f, 0.35f); break;
            case Sound.Remove: clip = Notes("sfx_remove", new[] { 440f, 330f }, 0.06f, 0.3f); break;
            case Sound.Submit: clip = Notes("sfx_submit", new[] { 523f, 659f, 784f }, 0.07f, 0.3f); break;
            case Sound.Success: clip = Notes("sfx_success", new[] { 523f, 659f, 784f, 1047f }, 0.11f, 0.35f); break;
            case Sound.Fail: clip = Notes("sfx_fail", new[] { 392f, 330f, 262f }, 0.16f, 0.35f); break;
            case Sound.Star: clip = Notes("sfx_star", new[] { 1319f }, 0.16f, 0.3f, sparkle: true); break;
            default: clip = Notes("sfx_click", new[] { 880f }, 0.035f, 0.25f); break;
        }
        Clips[sound] = clip;
        return clip;
    }

    // Plays the notes one after another; each note has a 5 ms attack and an exponential decay.
    private static AudioClip Notes(string name, float[] freqs, float noteSeconds, float gain, bool sparkle = false)
    {
        int perNote = Mathf.CeilToInt(noteSeconds * SampleRate);
        int tail = Mathf.CeilToInt(0.08f * SampleRate);
        var data = new float[perNote * freqs.Length + tail];

        for (int n = 0; n < freqs.Length; n++)
        {
            int length = perNote + (n == freqs.Length - 1 ? tail : 0);
            for (int i = 0; i < length; i++)
            {
                float t = (float)i / SampleRate;
                float env = Mathf.Min(1f, t / 0.005f) * Mathf.Exp(-t * 18f / Mathf.Max(0.05f, noteSeconds * 4f));
                float w = 2f * Mathf.PI * freqs[n] * t;
                float v = Mathf.Sin(w) + 0.25f * Mathf.Sin(2f * w) + (sparkle ? 0.2f * Mathf.Sin(3.01f * w) : 0f);
                data[n * perNote + i] += v * env * gain;
            }
        }

        AudioClip clip = AudioClip.Create(name, data.Length, 1, SampleRate, false);
        clip.SetData(data, 0);
        return clip;
    }
}
