using System;
using System.Collections.Generic;
using System.Linq;
using Jellyfin.Plugin.MusicExtender.Loops;

namespace Jellyfin.Plugin.MusicExtender.Api;

/// <summary>
/// The loops of a track as returned by the API.
/// </summary>
public sealed record TrackLoopsDto
{
    /// <summary>Gets the item id.</summary>
    public Guid ItemId { get; init; }

    /// <summary>Gets the sample rate of the file, which positions in samples refer to.</summary>
    public int SampleRate { get; init; }

    /// <summary>Gets the approximate number of samples of the file.</summary>
    public long TotalSamples { get; init; }

    /// <summary>Gets a value indicating whether the beats of the track are known.</summary>
    public bool HasBeats { get; init; }

    /// <summary>Gets the loops, whatever their status; empty if the track has none.</summary>
    public IReadOnlyList<LoopDto> Loops { get; init; } = [];

    /// <summary>Gets the problems found in the file's loop metadata.</summary>
    public IReadOnlyList<string> Warnings { get; init; } = [];

    /// <summary>
    /// Builds the DTO of a stored track.
    /// </summary>
    /// <param name="track">The stored track.</param>
    /// <returns>The DTO.</returns>
    public static TrackLoopsDto From(TrackLoops track)
    {
        ArgumentNullException.ThrowIfNull(track);
        var rate = track.SampleRate;
        return new TrackLoopsDto
        {
            ItemId = track.ItemId,
            SampleRate = rate,
            TotalSamples = track.TotalSamples,
            HasBeats = track.HasBeats,
            Warnings = track.Warnings,
            Loops = rate <= 0 ? [] : track.GetEffectiveLoops().Select(l => new LoopDto
            {
                Id = l.Id,
                Name = l.Name,
                Start = l.Start,
                End = l.End,
                StartSeconds = (double)l.Start / rate,
                EndSeconds = (double)l.End / rate,
                StartTicks = SamplesToTicks(l.Start, rate),
                EndTicks = SamplesToTicks(l.End, rate),
                XfadeMs = l.XfadeMs,
                Source = l.Source == LoopSource.Auto ? "auto" : "manual",
                Score = l.Score,
                Status = l.Status switch
                {
                    LoopStatus.Accepted => "accepted",
                    LoopStatus.Suggested => "suggested",
                    _ => "rejected",
                },
                IsDefault = l.IsDefault,
                Origin = l.Origin == LoopOrigin.Database ? "database" : "file",
                OverridesFile = l.Origin == LoopOrigin.Database && track.FileLoops.Any(f => string.Equals(f.Id, l.Id, StringComparison.Ordinal)),
            }).ToList(),
        };
    }

    /// <summary>
    /// Converts a position in samples to Jellyfin ticks (100 ns).
    /// </summary>
    /// <param name="samples">The position in samples.</param>
    /// <param name="sampleRate">The sample rate.</param>
    /// <returns>The position in ticks.</returns>
    public static long SamplesToTicks(long samples, int sampleRate)
        => (long)Math.Round(samples * (double)TimeSpan.TicksPerSecond / sampleRate);
}
