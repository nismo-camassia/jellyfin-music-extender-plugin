namespace Jellyfin.Plugin.MusicExtender.Api;

/// <summary>
/// A loop as returned by the API, with positions in samples, seconds and Jellyfin ticks.
/// </summary>
public sealed record LoopDto
{
    /// <summary>Gets the loop id.</summary>
    public required string Id { get; init; }

    /// <summary>Gets the display name.</summary>
    public string? Name { get; init; }

    /// <summary>Gets the start, in samples.</summary>
    public long Start { get; init; }

    /// <summary>Gets the end (exclusive), in samples.</summary>
    public long End { get; init; }

    /// <summary>Gets the start, in seconds.</summary>
    public double StartSeconds { get; init; }

    /// <summary>Gets the end, in seconds.</summary>
    public double EndSeconds { get; init; }

    /// <summary>Gets the start, in ticks (100 ns), the unit of Jellyfin playback positions.</summary>
    public long StartTicks { get; init; }

    /// <summary>Gets the end, in ticks.</summary>
    public long EndTicks { get; init; }

    /// <summary>Gets the crossfade at the seam, in milliseconds.</summary>
    public int XfadeMs { get; init; }

    /// <summary>Gets how the loop was created: "manual" or "auto".</summary>
    public required string Source { get; init; }

    /// <summary>Gets the confidence score of an automatic loop.</summary>
    public double? Score { get; init; }

    /// <summary>Gets whether the loop may be played: "accepted", "suggested" (waiting for a validation) or "rejected".</summary>
    public required string Status { get; init; }

    /// <summary>Gets a value indicating whether this is the default loop. Only an accepted loop can be.</summary>
    public bool IsDefault { get; init; }

    /// <summary>Gets where the loop comes from: "file" or "database".</summary>
    public required string Origin { get; init; }

    /// <summary>
    /// Gets a value indicating whether this loop, saved in Jellyfin, takes the place of a loop of the file with the same id.
    /// Deleting it then brings that one back; otherwise it is lost.
    /// </summary>
    public bool OverridesFile { get; init; }
}
