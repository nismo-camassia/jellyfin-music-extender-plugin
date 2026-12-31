using System;

namespace Jellyfin.Plugin.MusicExtender.Formats;

/// <summary>
/// Audio properties of a file already known from elsewhere (Jellyfin's ffprobe analysis at library scan).
/// Preferred over tag-library values: ffprobe decodes files exactly like playback does, and ATL does not
/// report the sample rate of some ALAC .m4a files.
/// </summary>
/// <param name="SampleRate">The sample rate of the decoded audio, in Hz, or 0 if unknown.</param>
/// <param name="DurationMs">The duration, in milliseconds, or 0 if unknown.</param>
public sealed record AudioInfo(int SampleRate, double DurationMs)
{
    /// <summary>
    /// Gets the approximate number of samples, or 0 if unknown.
    /// </summary>
    public long TotalSamples => (long)Math.Round(DurationMs * SampleRate / 1000.0);
}
