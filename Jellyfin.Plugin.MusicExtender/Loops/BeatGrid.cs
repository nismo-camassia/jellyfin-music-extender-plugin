using System.Collections.Generic;

namespace Jellyfin.Plugin.MusicExtender.Loops;

/// <summary>
/// The beats of a track, read from its sidecar file and shown as a grid in the loop editor.
/// </summary>
public sealed record BeatGrid
{
    /// <summary>
    /// Gets the sample rate the positions refer to, i.e. the one of the decoded file.
    /// </summary>
    public required int SampleRate { get; init; }

    /// <summary>
    /// Gets the average tempo in beats per minute, if known.
    /// </summary>
    public double? Tempo { get; init; }

    /// <summary>
    /// Gets the position of each beat, in samples, in increasing order.
    /// </summary>
    public required IReadOnlyList<long> Positions { get; init; }

    /// <summary>
    /// Gets the indexes, in <see cref="Positions"/>, of the first beat of each bar. Empty if unknown.
    /// </summary>
    public IReadOnlyList<int> Downbeats { get; init; } = [];
}
