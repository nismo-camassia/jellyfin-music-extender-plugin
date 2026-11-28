namespace Jellyfin.Plugin.MusicExtender.Loops;

/// <summary>
/// A loop of a track, as described in docs/loop-format.md.
/// Positions are in samples, at the sample rate of the decoded file.
/// </summary>
public sealed record LoopPoint
{
    /// <summary>
    /// Gets the identifier of the loop, unique within its track.
    /// </summary>
    public required string Id { get; init; }

    /// <summary>
    /// Gets the display name of the loop.
    /// </summary>
    public string? Name { get; init; }

    /// <summary>
    /// Gets the first sample of the loop.
    /// </summary>
    public required long Start { get; init; }

    /// <summary>
    /// Gets the sample right after the end of the loop (exclusive).
    /// </summary>
    public required long End { get; init; }

    /// <summary>
    /// Gets the crossfade duration at the seam, in milliseconds.
    /// </summary>
    public int XfadeMs { get; init; }

    /// <summary>
    /// Gets how the loop was created.
    /// </summary>
    public LoopSource Source { get; init; } = LoopSource.Manual;

    /// <summary>
    /// Gets the confidence score of an automatically detected loop.
    /// </summary>
    public double? Score { get; init; }

    /// <summary>
    /// Gets a value indicating whether this is the default loop of the track.
    /// </summary>
    public bool IsDefault { get; init; }

    /// <summary>
    /// Gets where the plugin got this loop from.
    /// </summary>
    public LoopOrigin Origin { get; init; }
}
