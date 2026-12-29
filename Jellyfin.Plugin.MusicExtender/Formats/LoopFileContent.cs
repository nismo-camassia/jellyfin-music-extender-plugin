using System;
using System.Collections.Generic;
using Jellyfin.Plugin.MusicExtender.Loops;

namespace Jellyfin.Plugin.MusicExtender.Formats;

/// <summary>
/// The loop information read from a media file.
/// </summary>
public sealed record LoopFileContent
{
    /// <summary>
    /// Gets the sample rate of the decoded file, in Hz.
    /// </summary>
    public int SampleRate { get; init; }

    /// <summary>
    /// Gets the approximate number of samples of the file.
    /// </summary>
    public long TotalSamples { get; init; }

    /// <summary>
    /// Gets the last write time of the media file.
    /// </summary>
    public DateTime LastWriteUtc { get; init; }

    /// <summary>
    /// Gets the last write time of the sidecar file, or <c>null</c> if there is none.
    /// </summary>
    public DateTime? SidecarLastWriteUtc { get; init; }

    /// <summary>
    /// Gets which representation the loops were read from.
    /// </summary>
    public LoopFileSource Source { get; init; }

    /// <summary>
    /// Gets the valid loops found in the file.
    /// </summary>
    public IReadOnlyList<LoopPoint> Loops { get; init; } = [];

    /// <summary>
    /// Gets a value indicating whether the sidecar file contains usable beats.
    /// </summary>
    public bool HasBeats { get; init; }

    /// <summary>
    /// Gets a value indicating whether a part could not be read, e.g. for lack of permission: it must be tried again.
    /// </summary>
    public bool IsIncomplete { get; init; }

    /// <summary>
    /// Gets the problems found while reading.
    /// </summary>
    public IReadOnlyList<string> Warnings { get; init; } = [];
}
