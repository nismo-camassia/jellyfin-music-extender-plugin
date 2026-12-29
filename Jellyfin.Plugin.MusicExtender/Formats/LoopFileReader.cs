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
    /// The revision of what this class extracts. Increase it when it learns to read something new:
    /// every file indexed by an older revision is then read again, once.
    /// </summary>
    public const int Revision = 1;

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
    /// Reads the loops of a media file. If its sidecar file cannot be read, the rest is, and the result is marked as incomplete.
    /// </summary>
    /// <param name="mediaPath">The path of the media file.</param>
    /// <param name="knownInfo">Audio properties known from Jellyfin, preferred over the values read by ATL.</param>
    /// <returns>What was found in the file.</returns>
    /// <exception cref="IOException">The file is missing or cannot be read.</exception>
    /// <exception cref="UnauthorizedAccessException">Reading the file is not permitted.</exception>
    public static LoopFileContent Read(string mediaPath, AudioInfo? knownInfo = null)
    {
        // Dates are taken before reading: a file changed meanwhile will be read again.
        var lastWrite = File.GetLastWriteTimeUtc(mediaPath);
        var sidecarLastWrite = GetSidecarLastWriteUtc(mediaPath);

        // ATL hides a missing or unreadable file, which would look like a file without loops: open it first to fail.
        File.OpenRead(mediaPath).Dispose();

        var warnings = new List<string>();
        var track = new ATL.Track(mediaPath);
        var info = new AudioInfo(
            knownInfo is { SampleRate: > 0 } ? knownInfo.SampleRate : (int)Math.Round(track.SampleRate),
            knownInfo is { DurationMs: > 0 } ? knownInfo.DurationMs : track.DurationMs);
        var sampleRate = info.SampleRate;
        var totalSamples = info.TotalSamples;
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

        // The beats are only in the sidecar file, which may have no loop.
        LoopDocumentContent? sidecar = null;
        var sidecarFailed = false;
        try
        {
            sidecar = ReadSidecar(mediaPath, sampleRate, warnings);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            warnings.Add("Could not read the sidecar file: " + ex.Message);
            sidecarFailed = true;
        }

        var beats = ValidateBeats(sidecar?.Beats, totalSamples, warnings);

        var (source, loops) = FindLoops(sidecar, tags, sampleRate, totalSamples, warnings);
        var valid = Validate(loops, sampleRate, totalSamples, warnings);

        return new LoopFileContent
        {
            SampleRate = sampleRate,
            TotalSamples = totalSamples,
            LastWriteUtc = lastWrite,
            SidecarLastWriteUtc = sidecarLastWrite,
            Source = valid.Count > 0 ? source : LoopFileSource.None,
            Loops = valid,
            HasBeats = beats is not null,
            IsIncomplete = sidecarFailed,
            Warnings = warnings,
        };
    }

    /// <summary>
    /// Reads the beats of a media file from its sidecar file.
    /// </summary>
    /// <param name="mediaPath">The path of the media file.</param>
    /// <param name="sampleRate">The sample rate of the decoded file.</param>
    /// <param name="totalSamples">The number of samples of the file, or 0 if unknown.</param>
    /// <returns>The beats, or <c>null</c> if there are none.</returns>
    /// <exception cref="IOException">The sidecar file cannot be read.</exception>
    /// <exception cref="UnauthorizedAccessException">Reading the sidecar file is not permitted.</exception>
    public static BeatGrid? ReadBeats(string mediaPath, int sampleRate, long totalSamples)
    {
        var warnings = new List<string>();
        return ValidateBeats(ReadSidecar(mediaPath, sampleRate, warnings)?.Beats, totalSamples, warnings);
    }

    private static LoopDocumentContent? ReadSidecar(string mediaPath, int sampleRate, List<string> warnings)
    {
        var sidecar = GetSidecarPath(mediaPath);
        return File.Exists(sidecar) ? LoopDocument.Parse(File.ReadAllText(sidecar), sampleRate, warnings) : null;
    }

    /// <summary>
    /// Finds the first source that has loops. A document without any loop (e.g. a sidecar file holding only beats) hides nothing.
    /// </summary>
    private static (LoopFileSource Source, IReadOnlyList<LoopPoint> Loops) FindLoops(
        LoopDocumentContent? sidecar,
        Dictionary<string, string> tags,
        int sampleRate,
        long totalSamples,
        List<string> warnings)
    {
        // 1. Sidecar file
        if (sidecar is { Loops.Count: > 0 })
        {
            return (LoopFileSource.Sidecar, sidecar.Loops);
        }

        // 2. JSON tag
        if (tags.TryGetValue(JsonTagName, out var json) && !string.IsNullOrWhiteSpace(json)
            && LoopDocument.Parse(json, sampleRate, warnings) is { Loops.Count: > 0 } document)
        {
            return (LoopFileSource.JsonTag, document.Loops);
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

        // Keep at most one default loop, which must be playable.
        var defaultLoop = valid.FirstOrDefault(l => l.IsDefault && l.Status == LoopStatus.Accepted);
        return valid.Select(l => l with { IsDefault = ReferenceEquals(l, defaultLoop) }).ToList();
    }

    /// <summary>
    /// Drops the beats that are outside the track or out of order, and the downbeats that refer to them.
    /// </summary>
    private static BeatGrid? ValidateBeats(BeatGrid? beats, long totalSamples, List<string> warnings)
    {
        if (beats is null || beats.SampleRate <= 0)
        {
            return null;
        }

        var maxPosition = totalSamples > 0 ? totalSamples + (long)(EndToleranceSeconds * beats.SampleRate) : long.MaxValue;
        var positions = new List<long>(beats.Positions.Count);
        var newIndexes = new Dictionary<int, int>(beats.Positions.Count);
        for (var i = 0; i < beats.Positions.Count; i++)
        {
            var position = beats.Positions[i];
            if (position >= 0 && position <= maxPosition && (positions.Count == 0 || position > positions[^1]))
            {
                newIndexes[i] = positions.Count;
                positions.Add(position);
            }
        }

        var dropped = beats.Positions.Count - positions.Count;
        if (dropped > 0)
        {
            warnings.Add(string.Format(CultureInfo.InvariantCulture, "{0} beats outside the track or out of order; ignored.", dropped));
        }

        return positions.Count == 0
            ? null
            : beats with
            {
                Positions = positions,
                Downbeats = beats.Downbeats.Where(newIndexes.ContainsKey).Select(i => newIndexes[i]).Distinct().Order().ToList(),
            };
    }
}
