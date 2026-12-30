using System;
using System.Net.Mime;
using Jellyfin.Plugin.MusicExtender.Api;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Microsoft.Net.Http.Headers;

namespace Jellyfin.Plugin.MusicExtender.Web;

/// <summary>
/// Serves the files of the web part (issue #7) and its settings.
/// </summary>
[ApiController]
[Route("MusicExtender")]
public class ClientScriptController : ControllerBase
{
    /// <summary>
    /// Gets the web player script. It is loaded by index.html before the user signs in, hence anonymous.
    /// </summary>
    /// <param name="v">The version in the URL.</param>
    /// <returns>The script.</returns>
    /// <response code="200">Script returned.</response>
    [HttpGet("client.js")]
    [AllowAnonymous]
    [ProducesResponseType(StatusCodes.Status200OK)]
    public ActionResult GetScript([FromQuery] string? v) => GetFile("client.js", v);

    /// <summary>
    /// Gets any file of the web part, such as a script loaded later by the web player.
    /// Anonymous because a script tag cannot send a token; these files are the same for everybody.
    /// </summary>
    /// <param name="path">The path relative to the Web folder of the plugin.</param>
    /// <param name="v">The version in the URL.</param>
    /// <returns>The file.</returns>
    /// <response code="200">File returned.</response>
    /// <response code="404">There is no such file.</response>
    [HttpGet("Assets/{**path}")]
    [AllowAnonymous]
    [ProducesResponseType(StatusCodes.Status200OK)]
    [ProducesResponseType(StatusCodes.Status404NotFound)]
    public ActionResult GetFile([FromRoute] string? path, [FromQuery] string? v)
    {
        if (!WebFiles.TryOpen(path, out var content, out var contentType, out var hash))
        {
            return NotFound();
        }

        // A URL with the current version (?v=) never changes content, so it can be cached for long.
        Response.Headers.CacheControl = string.Equals(v, WebFiles.Version, StringComparison.Ordinal)
            ? "public, max-age=604800"
            : "no-cache";
        return File(content, contentType, lastModified: null, entityTag: new EntityTagHeaderValue($"\"{hash}\""));
    }

    /// <summary>
    /// Gets the settings of the web player.
    /// </summary>
    /// <returns>The settings.</returns>
    /// <response code="200">Settings returned.</response>
    [HttpGet("ClientSettings")]
    [Authorize]
    [Produces(MediaTypeNames.Application.Json)]
    [ProducesResponseType(StatusCodes.Status200OK)]
    public ActionResult<ClientSettingsDto> GetSettings()
    {
        var configuration = Plugin.Instance?.Configuration;
        return new ClientSettingsDto
        {
            DefaultTargetMinutes = configuration?.DefaultTargetMinutes ?? 10,
            CanEditLoops = LoopPermissions.CanEdit(User, configuration),
        };
    }
}
