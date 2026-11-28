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
    /// Gets the path of the media file, used to find the track again if its item id changes.
    /// </summary>
    public required string Path { get; init; }

    /// <summary>
    /// Gets the last write time of the media file when it was indexed.
    /// </summary>
    public DateTime FileLastWriteUtc { get; init; }

    /// <summary>
    /// Gets the last write time of the sidecar file when it was indexed, or <c>null</c> if there was none.
    /// </summary>
    public DateTime? SidecarLastWriteUtc { get; init; }

    /// <summary>
    /// Gets the sample rate of the decoded file, in Hz.
    /// </summary>
    public int SampleRate { get; init; }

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
    /// Gets the loops created in Jellyfin. They override file loops with the same id.
    /// </summary>
    public IReadOnlyList<LoopPoint> DatabaseLoops { get; init; } = [];

    /// <summary>
    /// Gets the problems found while reading the file.
    /// </summary>
    public IReadOnlyList<string> Warnings { get; init; } = [];

    /// <summary>
    /// Merges file and database loops: database loops replace file loops with the same id,
    /// and exactly one loop is marked as default when there is at least one loop.
    /// </summary>
    /// <returns>The effective loops of the track.</returns>
    public IReadOnlyList<LoopPoint> GetEffectiveLoops()
    {
        var databaseIds = DatabaseLoops.Select(l => l.Id).ToHashSet(StringComparer.Ordinal);
        var loops = FileLoops.Where(l => !databaseIds.Contains(l.Id)).Concat(DatabaseLoops).ToList();
        if (loops.Count == 0)
        {
            return loops;
        }

        // A default chosen in Jellyfin wins over a default from the file, then the first loop.
        var defaultLoop = DatabaseLoops.FirstOrDefault(l => l.IsDefault)
            ?? loops.FirstOrDefault(l => l.IsDefault)
            ?? loops[0];
        return loops.Select(l => l with { IsDefault = ReferenceEquals(l, defaultLoop) }).ToList();
    }
}
