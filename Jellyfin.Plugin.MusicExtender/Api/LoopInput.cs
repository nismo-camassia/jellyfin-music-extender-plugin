using System.ComponentModel.DataAnnotations;
using Jellyfin.Plugin.MusicExtender.Loops;

namespace Jellyfin.Plugin.MusicExtender.Api;

/// <summary>
/// A loop sent to the API to create or replace a loop.
/// </summary>
public sealed record LoopInput
{
    /// <summary>Gets the display name.</summary>
    [MaxLength(100)]
    public string? Name { get; init; }

    /// <summary>Gets the start, in samples.</summary>
    [Range(0, long.MaxValue)]
    public long Start { get; init; }

    /// <summary>Gets the end (exclusive), in samples.</summary>
    [Range(1, long.MaxValue)]
    public long End { get; init; }

    /// <summary>Gets the crossfade at the seam, in milliseconds.</summary>
    [Range(0, LoopPoint.MaxXfadeMs)]
    public int XfadeMs { get; init; }

    /// <summary>Gets a value indicating whether this loop becomes the default loop.</summary>
    public bool IsDefault { get; init; }

    /// <summary>Gets the status, "accepted" (default) or "rejected". A rejected loop cannot be the default one.</summary>
    public string? Status { get; init; }
}
