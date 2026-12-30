using System;
using System.Collections.Generic;
using System.Linq;

namespace Jellyfin.Plugin.MusicExtender.Loops;

/// <summary>
/// Everything the plugin stores about the loops of one track.
/// </summary>
public sealed record TrackLoops
{
    /// <summary>
    /// Gets the Jellyfin item id of the track.
    /// </summary>
    public required Guid ItemId { get; init; }

    /// <summary>
    /// Gets what tells whether the file must be read again, including its path and sample rate.
    /// </summary>
    public required FileStamp Stamp { get; init; }

    /// <summary>
    /// Gets the sample rate of the decoded file, in Hz.
    /// </summary>
    public int SampleRate => Stamp.SampleRate;

    /// <summary>
    /// Gets the approximate number of samples of the decoded file.
    /// </summary>
    public long TotalSamples { get; init; }

    /// <summary>
    /// Gets where the file loops were read from.
    /// </summary>
    public LoopFileSource FileSource { get; init; }

    /// <summary>
    /// Gets the loops read from the media file.
    /// </summary>
    public IReadOnlyList<LoopPoint> FileLoops { get; init; } = [];

    /// <summary>
    /// Gets a value indicating whether the sidecar file contains beats. They are read from it on demand.
    /// </summary>
    public bool HasBeats { get; init; }

    /// <summary>
    /// Gets the problems found while reading the file.
    /// </summary>
    public IReadOnlyList<string> Warnings { get; init; } = [];

    /// <summary>
    /// Gets the loops created in Jellyfin. They override file loops with the same id.
    /// </summary>
    public IReadOnlyList<LoopPoint> DatabaseLoops { get; init; } = [];

    /// <summary>
    /// Merges file and database loops: a database loop takes the place of the file loop with the same id.
    /// Exactly one loop is marked as default when at least one is accepted, and none otherwise:
    /// suggested and rejected loops are never played.
    /// </summary>
    /// <returns>The effective loops of the track, whatever their status.</returns>
    public IReadOnlyList<LoopPoint> GetEffectiveLoops()
    {
        var edited = DatabaseLoops.ToDictionary(l => l.Id, StringComparer.Ordinal);
        var loops = FileLoops.Select(l => edited.Remove(l.Id, out var replacement) ? replacement : l).ToList();
        loops.AddRange(DatabaseLoops.Where(l => edited.ContainsKey(l.Id)));

        // A default chosen in Jellyfin wins over a default from the file, then the first loop.
        var playable = loops.Where(l => l.Status == LoopStatus.Accepted).ToList();
        var defaultLoop = playable.FirstOrDefault(l => l.IsDefault && l.Origin == LoopOrigin.Database)
            ?? playable.FirstOrDefault(l => l.IsDefault)
            ?? playable.FirstOrDefault();
        return loops.Select(l => l with { IsDefault = ReferenceEquals(l, defaultLoop) }).ToList();
    }
}
