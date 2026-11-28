using System;
using System.Collections.Generic;
using System.ComponentModel.DataAnnotations;
using System.Linq;
using System.Net.Mime;
using System.Text.RegularExpressions;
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
public partial class LoopsController : ControllerBase
{
    /// <summary>
    /// Maximum number of items in one batch request.
    /// </summary>
    public const int MaxBatchSize = 500;

    // Claim set by Jellyfin's authentication handler (Jellyfin.Api.Constants.InternalClaimTypes.UserId).
    private const string UserIdClaim = "Jellyfin-UserId";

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

        return TrackLoopsDto.From(_indexer.GetOrIndex(audio.Id, audio.Path, () => LoopIndexer.GetAudioInfo(audio)));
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
                result.Add(TrackLoopsDto.From(_indexer.GetOrIndex(audio.Id, audio.Path, () => LoopIndexer.GetAudioInfo(audio))));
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
    /// <response code="404">Track not found.</response>
    [HttpPut("Items/{itemId}/Loops/{loopId}")]
    [Authorize(Policy = Policies.RequiresElevation)]
    [Consumes(MediaTypeNames.Application.Json)]
    [ProducesResponseType(StatusCodes.Status200OK)]
    [ProducesResponseType(StatusCodes.Status400BadRequest)]
    [ProducesResponseType(StatusCodes.Status404NotFound)]
    public ActionResult<TrackLoopsDto> PutLoop(
        [FromRoute, Required] Guid itemId,
        [FromRoute, Required] string loopId,
        [FromBody, Required] LoopInput input)
    {
        ArgumentNullException.ThrowIfNull(input);
        if (!LoopIdRegex().IsMatch(loopId))
        {
            return BadRequest("Invalid loop id.");
        }

        var audio = GetAccessibleAudio(itemId);
        if (audio is null)
        {
            return NotFound();
        }

        var track = _indexer.GetOrIndex(audio.Id, audio.Path, () => LoopIndexer.GetAudioInfo(audio));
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
            IsDefault = input.IsDefault,
            Origin = LoopOrigin.Database,
        };
        return TrackLoopsDto.From(_indexer.UpsertDatabaseLoop(audio.Id, audio.Path, loop, () => LoopIndexer.GetAudioInfo(audio)));
    }

    /// <summary>
    /// Deletes a loop created in Jellyfin. Loops read from media files cannot be deleted, since files are never modified.
    /// </summary>
    /// <param name="itemId">The item id of the track.</param>
    /// <param name="loopId">The loop id.</param>
    /// <returns>No content.</returns>
    /// <response code="204">Loop deleted.</response>
    /// <response code="404">Track or loop not found.</response>
    /// <response code="409">The loop comes from the media file.</response>
    [HttpDelete("Items/{itemId}/Loops/{loopId}")]
    [Authorize(Policy = Policies.RequiresElevation)]
    [ProducesResponseType(StatusCodes.Status204NoContent)]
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

        var track = _indexer.GetOrIndex(audio.Id, audio.Path, () => LoopIndexer.GetAudioInfo(audio));
        return track.FileLoops.Any(l => string.Equals(l.Id, loopId, StringComparison.Ordinal))
            ? Conflict("This loop is stored in the media file, which the plugin does not modify.")
            : NotFound();
    }

    [GeneratedRegex("^[A-Za-z0-9_-]{1,64}$")]
    private static partial Regex LoopIdRegex();

    private Audio? GetAccessibleAudio(Guid itemId)
    {
        var claim = User.FindFirst(UserIdClaim)?.Value;
        if (!Guid.TryParse(claim, out var userId))
        {
            return null;
        }

        // Validates that the user can access the item (libraries, parental control).
        var audio = _libraryManager.GetItemById<Audio>(itemId, userId);
        return audio is null || string.IsNullOrEmpty(audio.Path) ? null : audio;
    }
}
