using System;
using System.Text.RegularExpressions;

namespace Jellyfin.Plugin.MusicExtender.Loops;

/// <summary>
/// A loop of a track, as described in docs/loop-format.md.
/// Positions are in samples, at the sample rate of the decoded file.
/// </summary>
public sealed partial record LoopPoint
{
    /// <summary>
    /// The longest crossfade, in milliseconds.
    /// </summary>
    public const int MaxXfadeMs = 10000;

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
    /// Gets whether the loop may be played.
    /// </summary>
    public LoopStatus Status { get; init; } = LoopStatus.Accepted;

    /// <summary>
    /// Gets a value indicating whether this is the default loop of the track.
    /// </summary>
    public bool IsDefault { get; init; }

    /// <summary>
    /// Gets where the plugin got this loop from.
    /// </summary>
    public LoopOrigin Origin { get; init; }

    /// <summary>
    /// Tells whether a loop id is valid: letters, digits, '-' and '_', up to 64 characters.
    /// </summary>
    /// <param name="id">The id.</param>
    /// <returns><c>true</c> if the id is valid.</returns>
    public static bool IsValidId(string? id) => id is not null && IdRegex().IsMatch(id);

    /// <summary>
    /// Converts the positions of the loop from one sample rate to another.
    /// </summary>
    /// <param name="fromRate">The sample rate the positions were computed for.</param>
    /// <param name="toRate">The sample rate of the file.</param>
    /// <returns>The converted loop, or the same one if a rate is unknown or both are equal.</returns>
    public LoopPoint Rescale(int fromRate, int toRate)
        => fromRate == toRate || fromRate <= 0 || toRate <= 0
            ? this
            : this with { Start = RescalePosition(Start, fromRate, toRate), End = RescalePosition(End, fromRate, toRate) };

    /// <summary>
    /// Converts a position in samples from one sample rate to another.
    /// </summary>
    /// <param name="position">The position.</param>
    /// <param name="fromRate">The sample rate the position was computed for.</param>
    /// <param name="toRate">The new sample rate.</param>
    /// <returns>The converted position.</returns>
    public static long RescalePosition(long position, int fromRate, int toRate)
        => (long)Math.Round(position * (double)toRate / fromRate);

    // \z and not $, which also accepts a trailing line feed.
    [GeneratedRegex(@"^[A-Za-z0-9_-]{1,64}\z")]
    private static partial Regex IdRegex();
}
