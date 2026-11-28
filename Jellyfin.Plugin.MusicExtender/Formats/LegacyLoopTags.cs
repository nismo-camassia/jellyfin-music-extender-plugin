using System;
using System.Collections.Generic;
using System.Globalization;
using Jellyfin.Plugin.MusicExtender.Loops;

namespace Jellyfin.Plugin.MusicExtender.Formats;

/// <summary>
/// Reads the de facto standard LOOPSTART / LOOPLENGTH / LOOPEND tags (foobar2000, RPG Maker, PyMusicLooper).
/// </summary>
public static class LegacyLoopTags
{
    private static readonly string[] _startNames = ["LOOPSTART", "LOOP_START"];
    private static readonly string[] _lengthNames = ["LOOPLENGTH", "LOOP_LENGTH"];
    private static readonly string[] _endNames = ["LOOPEND", "LOOP_END"];

    /// <summary>
    /// Reads the legacy loop tags.
    /// </summary>
    /// <param name="tags">The custom tags of the file, case-insensitive.</param>
    /// <param name="sampleRate">The sample rate of the decoded file.</param>
    /// <param name="totalSamples">The number of samples of the file, used when only a start is given.</param>
    /// <param name="warnings">Receives the problems found.</param>
    /// <returns>The loop, or <c>null</c> if there is no usable loop start tag.</returns>
    public static LoopPoint? Read(IReadOnlyDictionary<string, string> tags, int sampleRate, long totalSamples, ICollection<string> warnings)
    {
        ArgumentNullException.ThrowIfNull(tags);
        ArgumentNullException.ThrowIfNull(warnings);

        var startText = Find(tags, _startNames);
        if (startText is null)
        {
            return null;
        }

        if (!TryParsePosition(startText, sampleRate, out var start))
        {
            warnings.Add("Unreadable loop start tag: " + startText);
            return null;
        }

        long end;
        var lengthText = Find(tags, _lengthNames);
        var endText = Find(tags, _endNames);
        if (lengthText is not null && TryParsePosition(lengthText, sampleRate, out var length))
        {
            end = start + length;
        }
        else if (endText is not null && TryParsePosition(endText, sampleRate, out var absoluteEnd))
        {
            end = absoluteEnd;
        }
        else
        {
            // Same behavior as foo_loop_play_with_tags: loop until the end of the track.
            end = totalSamples;
        }

        return new LoopPoint
        {
            Id = "loop-1",
            Start = start,
            End = end,
            Source = LoopSource.Manual,
            IsDefault = true,
            Origin = LoopOrigin.File,
        };
    }

    /// <summary>
    /// Parses a position: an integer is a number of samples, a decimal number with a dot is seconds.
    /// </summary>
    /// <param name="text">The tag value.</param>
    /// <param name="sampleRate">The sample rate used to convert seconds.</param>
    /// <param name="samples">The position in samples.</param>
    /// <returns><c>true</c> if the value could be parsed.</returns>
    public static bool TryParsePosition(string text, int sampleRate, out long samples)
    {
        ArgumentNullException.ThrowIfNull(text);
        text = text.Trim();
        if (text.Contains('.', StringComparison.Ordinal))
        {
            if (double.TryParse(text, NumberStyles.Float, CultureInfo.InvariantCulture, out var seconds) && seconds >= 0)
            {
                samples = (long)Math.Round(seconds * sampleRate);
                return true;
            }
        }
        else if (long.TryParse(text, NumberStyles.Integer, CultureInfo.InvariantCulture, out samples) && samples >= 0)
        {
            return true;
        }

        samples = 0;
        return false;
    }

    private static string? Find(IReadOnlyDictionary<string, string> tags, string[] names)
    {
        foreach (var name in names)
        {
            if (tags.TryGetValue(name, out var value) && !string.IsNullOrWhiteSpace(value))
            {
                return value;
            }
        }

        return null;
    }
}
