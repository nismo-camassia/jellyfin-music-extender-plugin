using System;
using System.Collections.Generic;
using System.ComponentModel.DataAnnotations;
using System.Linq;
using System.Net.Mime;
using Jellyfin.Plugin.MusicExtender.Loops;
using MediaBrowser.Common.Api;
using MediaBrowser.Controller.Entities.Audio;
using MediaBrowser.Controller.Library;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;

namespace Jellyfin.Plugin.MusicExtender.Api;

/// <summary>
/// REST API of the loops (issue #4).
/// </summary>
[ApiController]
[Authorize]
[Route("MusicExtender")]
[Produces(MediaTypeNames.Application.Json)]
[LoopStoreErrors]
[ProducesResponseType(StatusCodes.Status503ServiceUnavailable)]
public class LoopsController : ControllerBase
{
    /// <summary>
    /// Maximum number of items in one batch request.
    /// </summary>
    public const int MaxBatchSize = 500;

    private readonly ILibraryManager _libraryManager;
    private readonly LoopIndexer _indexer;

    /// <summary>
    /// Initializes a new instance of the <see cref="LoopsController"/> class.
    /// </summary>
    /// <param name="libraryManager">The library manager.</param>
    /// <param name="indexer">The loop indexer.</param>
    public LoopsController(ILibraryManager libraryManager, LoopIndexer indexer)
    {
        _libraryManager = libraryManager;
        _indexer = indexer;
    }

    /// <summary>
    /// Gets the loops of a track.
    /// </summary>
    /// <param name="itemId">The item id of the track.</param>
    /// <returns>The loops of the track, possibly empty.</returns>
    /// <response code="200">Loops returned.</response>
    /// <response code="404">Track not found, not audio, or not accessible by the user.</response>
    [HttpGet("Items/{itemId}/Loops")]
    [ProducesResponseType(StatusCodes.Status200OK)]
    [ProducesResponseType(StatusCodes.Status404NotFound)]
    public ActionResult<TrackLoopsDto> GetLoops([FromRoute, Required] Guid itemId)
    {
        var audio = GetAccessibleAudio(itemId);
        if (audio is null)
        {
            return NotFound();
        }

        return TrackLoopsDto.From(GetTrack(audio));
    }

    /// <summary>
    /// Gets the beats of a track, to show a grid in the loop editor.
    /// </summary>
    /// <param name="itemId">The item id of the track.</param>
    /// <returns>The beats.</returns>
    /// <response code="200">Beats returned.</response>
    /// <response code="204">The beats of this track are not known.</response>
    /// <response code="404">Track not found, not audio, or not accessible by the user.</response>
    [HttpGet("Items/{itemId}/Beats")]
    [ProducesResponseType(StatusCodes.Status200OK)]
    [ProducesResponseType(StatusCodes.Status204NoContent)]
    [ProducesResponseType(StatusCodes.Status404NotFound)]
    public ActionResult<BeatsDto> GetBeats([FromRoute, Required] Guid itemId)
    {
        var audio = GetAccessibleAudio(itemId);
        if (audio is null)
        {
            return NotFound();
        }

        var beats = _indexer.GetBeats(GetTrack(audio));
        return beats is null
            ? NoContent()
            : new BeatsDto
            {
                ItemId = audio.Id,
                SampleRate = beats.SampleRate,
                Tempo = beats.Tempo,
                Positions = beats.Positions,
                Downbeats = beats.Downbeats,
            };
    }

    /// <summary>
    /// Gets the loops of several tracks in one request, e.g. a whole play queue.
    /// Tracks that are not found or not accessible are left out.
    /// </summary>
    /// <param name="ids">Comma-separated item ids.</param>
    /// <returns>The loops of each found track.</returns>
    /// <response code="200">Loops returned.</response>
    /// <response code="400">Too many ids or an invalid id.</response>
    [HttpGet("Loops")]
    [ProducesResponseType(StatusCodes.Status200OK)]
    [ProducesResponseType(StatusCodes.Status400BadRequest)]
    public ActionResult<IReadOnlyList<TrackLoopsDto>> GetLoopsBatch([FromQuery, Required] string ids)
    {
        var parts = (ids ?? string.Empty).Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries);
        if (parts.Length > MaxBatchSize)
        {
            return BadRequest($"At most {MaxBatchSize} ids per request.");
        }

        var result = new List<TrackLoopsDto>();
        foreach (var part in parts)
        {
            if (!Guid.TryParse(part, out var itemId))
            {
                return BadRequest("Invalid item id: " + part);
            }

            var audio = GetAccessibleAudio(itemId);
            if (audio is not null)
            {
                result.Add(TrackLoopsDto.From(GetTrack(audio)));
            }
        }

        return result;
    }

    /// <summary>
    /// Creates or replaces a loop of a track. The loop is stored in Jellyfin only: media files are never modified.
    /// A loop with the same id as a loop read from the file overrides it.
    /// </summary>
    /// <param name="itemId">The item id of the track.</param>
    /// <param name="loopId">The loop id: letters, digits, '-' and '_', up to 64 characters.</param>
    /// <param name="input">The loop.</param>
    /// <returns>The loops of the track after the change.</returns>
    /// <response code="200">Loop saved.</response>
    /// <response code="400">Invalid loop.</response>
    /// <response code="403">The user may not edit loops.</response>
    /// <response code="404">Track not found.</response>
    [HttpPut("Items/{itemId}/Loops/{loopId}")]
    [Authorize(Policy = Policies.RequiresElevation)]
    [Consumes(MediaTypeNames.Application.Json)]
    [ProducesResponseType(StatusCodes.Status200OK)]
    [ProducesResponseType(StatusCodes.Status400BadRequest)]
    [ProducesResponseType(StatusCodes.Status403Forbidden)]
    [ProducesResponseType(StatusCodes.Status404NotFound)]
    public ActionResult<TrackLoopsDto> PutLoop(
        [FromRoute, Required] Guid itemId,
        [FromRoute, Required] string loopId,
        [FromBody, Required] LoopInput input)
    {
        ArgumentNullException.ThrowIfNull(input);
        if (!LoopPoint.IsValidId(loopId))
        {
            return BadRequest("Invalid loop id.");
        }

        LoopStatus status;
        switch (input.Status?.ToUpperInvariant())
        {
            case null or "ACCEPTED":
                status = LoopStatus.Accepted;
                break;
            case "REJECTED" when input.IsDefault:
                return BadRequest("A rejected loop cannot be the default one.");
            case "REJECTED":
                status = LoopStatus.Rejected;
                break;
            default:
                return BadRequest("The status must be \"accepted\" or \"rejected\".");
        }

        var audio = GetAccessibleAudio(itemId);
        if (audio is null)
        {
            return NotFound();
        }

        var track = GetTrack(audio);
        if (input.End <= input.Start)
        {
            return BadRequest("The loop end must be after its start.");
        }

        if (track.TotalSamples > 0 && input.End > track.TotalSamples + (track.SampleRate / 10))
        {
            return BadRequest($"The loop end is past the end of the track ({track.TotalSamples} samples).");
        }

        var loop = new LoopPoint
        {
            Id = loopId,
            Name = input.Name,
            Start = input.Start,
            End = input.End,
            XfadeMs = input.XfadeMs,
            Source = LoopSource.Manual,
            Status = status,
            IsDefault = input.IsDefault,
            Origin = LoopOrigin.Database,
        };
        var userId = LoopPermissions.GetUserId(User) ?? Guid.Empty;
        return TrackLoopsDto.From(_indexer.UpsertDatabaseLoop(audio.Id, audio.Path, loop, userId, () => LoopIndexer.GetAudioInfo(audio)));
    }

    /// <summary>
    /// Deletes a loop created in Jellyfin. If it overrode a loop read from the file, that one is visible again.
    /// Loops read from media files cannot be deleted, since files are never modified; they can be rejected instead.
    /// </summary>
    /// <param name="itemId">The item id of the track.</param>
    /// <param name="loopId">The loop id.</param>
    /// <returns>No content.</returns>
    /// <response code="204">Loop deleted.</response>
    /// <response code="403">The user may not edit loops.</response>
    /// <response code="404">Track or loop not found.</response>
    /// <response code="409">The loop comes from the media file.</response>
    [HttpDelete("Items/{itemId}/Loops/{loopId}")]
    [Authorize(Policy = Policies.RequiresElevation)]
    [ProducesResponseType(StatusCodes.Status204NoContent)]
    [ProducesResponseType(StatusCodes.Status403Forbidden)]
    [ProducesResponseType(StatusCodes.Status404NotFound)]
    [ProducesResponseType(StatusCodes.Status409Conflict)]
    public ActionResult DeleteLoop([FromRoute, Required] Guid itemId, [FromRoute, Required] string loopId)
    {
        var audio = GetAccessibleAudio(itemId);
        if (audio is null)
        {
            return NotFound();
        }

        if (_indexer.RemoveDatabaseLoop(audio.Id, audio.Path, loopId, () => LoopIndexer.GetAudioInfo(audio)))
        {
            return NoContent();
        }

        return GetTrack(audio).FileLoops.Any(l => string.Equals(l.Id, loopId, StringComparison.Ordinal))
            ? Conflict("This loop is stored in the media file, which the plugin does not modify.")
            : NotFound();
    }

    private TrackLoops GetTrack(Audio audio)
        => _indexer.GetOrIndex(audio.Id, audio.Path, () => LoopIndexer.GetAudioInfo(audio));

    private Audio? GetAccessibleAudio(Guid itemId)
    {
        if (LoopPermissions.GetUserId(User) is not { } userId)
        {
            return null;
        }

        // Validates that the user can access the item (libraries, parental control).
        var audio = _libraryManager.GetItemById<Audio>(itemId, userId);
        return audio is null || string.IsNullOrEmpty(audio.Path) ? null : audio;
    }
}
