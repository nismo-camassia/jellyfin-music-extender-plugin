using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using Jellyfin.Plugin.MusicExtender.Loops;

namespace Jellyfin.Plugin.MusicExtender.Formats;

/// <summary>
/// Reads the loops of a media file from its sidecar file or its tags, in the priority order of docs/loop-format.md.
/// Never writes anything.
/// </summary>
public static class LoopFileReader
{
    /// <summary>
    /// The name of the tag holding the JSON loop document.
    /// </summary>
    public const string JsonTagName = "LOOPS";

    /// <summary>
    /// The suffix of sidecar files, replacing the extension of the media file.
    /// </summary>
    public const string SidecarSuffix = ".loops.json";

    /// <summary>
    /// How far, in seconds, a loop end may go past the end of the file (decoders disagree slightly on durations).
    /// </summary>
    private const double EndToleranceSeconds = 0.1;

    /// <summary>
    /// Gets the sidecar path of a media file: "track.flac" gives "track.loops.json".
    /// </summary>
    /// <param name="mediaPath">The path of the media file.</param>
    /// <returns>The sidecar path.</returns>
    public static string GetSidecarPath(string mediaPath)
    {
        ArgumentNullException.ThrowIfNull(mediaPath);
        var directory = Path.GetDirectoryName(mediaPath) ?? string.Empty;
        return Path.Combine(directory, Path.GetFileNameWithoutExtension(mediaPath) + SidecarSuffix);
    }

    /// <summary>
    /// Gets the last write time of the sidecar file of a media file.
    /// </summary>
    /// <param name="mediaPath">The path of the media file.</param>
    /// <returns>The last write time, or <c>null</c> if there is no sidecar file.</returns>
    public static DateTime? GetSidecarLastWriteUtc(string mediaPath)
    {
        var sidecar = GetSidecarPath(mediaPath);
        return File.Exists(sidecar) ? File.GetLastWriteTimeUtc(sidecar) : null;
    }

    /// <summary>
    /// Reads the loops of a media file.
    /// </summary>
    /// <param name="mediaPath">The path of the media file.</param>
    /// <param name="knownInfo">Audio properties known from Jellyfin, preferred over the values read by ATL.</param>
    /// <returns>What was found in the file.</returns>
    public static LoopFileContent Read(string mediaPath, AudioInfo? knownInfo = null)
    {
        var warnings = new List<string>();
        var track = new ATL.Track(mediaPath);
        var sampleRate = knownInfo is { SampleRate: > 0 } ? knownInfo.SampleRate : (int)Math.Round(track.SampleRate);
        var durationMs = knownInfo is { DurationMs: > 0 } ? knownInfo.DurationMs : track.DurationMs;
        var totalSamples = (long)Math.Round(durationMs * sampleRate / 1000.0);
        if (sampleRate <= 0)
        {
            warnings.Add("Unknown sample rate: loop positions cannot be converted to time.");
        }

        // Custom tag names differ only by case between formats; ATL already strips the container specifics
        // (TXXX frames, ----:com.apple.iTunes: atoms, Vorbis comments).
        var tags = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        foreach (var field in track.AdditionalFields)
        {
            tags.TryAdd(field.Key, field.Value);
        }

        var (source, loops) = ReadLoops(mediaPath, tags, sampleRate, totalSamples, warnings);
        var valid = Validate(loops, sampleRate, totalSamples, warnings);

        return new LoopFileContent
        {
            SampleRate = sampleRate,
            TotalSamples = totalSamples,
            LastWriteUtc = File.GetLastWriteTimeUtc(mediaPath),
            SidecarLastWriteUtc = GetSidecarLastWriteUtc(mediaPath),
            Source = valid.Count > 0 ? source : LoopFileSource.None,
            Loops = valid,
            Warnings = warnings,
        };
    }

    private static (LoopFileSource Source, IReadOnlyList<LoopPoint> Loops) ReadLoops(
        string mediaPath,
        Dictionary<string, string> tags,
        int sampleRate,
        long totalSamples,
        List<string> warnings)
    {
        // 1. Sidecar file
        var sidecar = GetSidecarPath(mediaPath);
        if (File.Exists(sidecar))
        {
            var loops = LoopDocument.Parse(File.ReadAllText(sidecar), sampleRate, warnings);
            if (loops is not null)
            {
                return (LoopFileSource.Sidecar, loops);
            }
        }

        // 2. JSON tag
        if (tags.TryGetValue(JsonTagName, out var json) && !string.IsNullOrWhiteSpace(json))
        {
            var loops = LoopDocument.Parse(json, sampleRate, warnings);
            if (loops is not null)
            {
                return (LoopFileSource.JsonTag, loops);
            }
        }

        // 3. Legacy tags
        var legacy = LegacyLoopTags.Read(tags, sampleRate, totalSamples, warnings);
        return legacy is null ? (LoopFileSource.None, []) : (LoopFileSource.LegacyTags, [legacy]);
    }

    private static List<LoopPoint> Validate(IReadOnlyList<LoopPoint> loops, int sampleRate, long totalSamples, List<string> warnings)
    {
        var maxEnd = totalSamples + (long)(EndToleranceSeconds * sampleRate);
        var valid = new List<LoopPoint>();
        foreach (var loop in loops)
        {
            if (loop.Start < 0 || loop.End <= loop.Start || (totalSamples > 0 && loop.End > maxEnd))
            {
                warnings.Add(string.Format(
                    CultureInfo.InvariantCulture,
                    "Loop '{0}' ({1}-{2}) is outside the track (0-{3} samples); ignored. Tags left from a converted file?",
                    loop.Id,
                    loop.Start,
                    loop.End,
                    totalSamples));
                continue;
            }

            valid.Add(loop);
        }

        // Keep at most one default loop.
        var defaultLoop = valid.FirstOrDefault(l => l.IsDefault);
        return valid.Select(l => l with { IsDefault = ReferenceEquals(l, defaultLoop) }).ToList();
    }
}
