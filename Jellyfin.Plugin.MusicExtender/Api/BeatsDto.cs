using System;
using System.Collections.Generic;

namespace Jellyfin.Plugin.MusicExtender.Api;

/// <summary>
/// The beats of a track as returned by the API.
/// </summary>
public sealed record BeatsDto
{
    /// <summary>Gets the item id.</summary>
    public Guid ItemId { get; init; }

    /// <summary>Gets the sample rate of the file, which the positions refer to.</summary>
    public int SampleRate { get; init; }

    /// <summary>Gets the average tempo in beats per minute, if known.</summary>
    public double? Tempo { get; init; }

    /// <summary>Gets the position of each beat, in samples.</summary>
    public required IReadOnlyList<long> Positions { get; init; }

    /// <summary>Gets the indexes, in the positions, of the first beat of each bar; empty if unknown.</summary>
    public required IReadOnlyList<int> Downbeats { get; init; }
}
