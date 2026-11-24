using System;
using System.Net.Mime;
using System.Security.Cryptography;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;

namespace Jellyfin.Plugin.MusicExtender.Web;

/// <summary>
/// Serves the web player script (issue #7) and its settings.
/// </summary>
[ApiController]
[Route("MusicExtender")]
public class ClientScriptController : ControllerBase
{
    private const string ResourceName = "Jellyfin.Plugin.MusicExtender.Web.client.js";

    private static readonly Lazy<string> _scriptHash = new(ComputeScriptHash);

    /// <summary>
    /// Gets a short hash of the script, used in its URL so that browsers fetch it again whenever it changes.
    /// </summary>
    public static string ScriptHash => _scriptHash.Value;

    /// <summary>
    /// Gets the web player script. It is loaded by index.html before the user signs in, hence anonymous.
    /// </summary>
    /// <returns>The script.</returns>
    /// <response code="200">Script returned.</response>
    [HttpGet("client.js")]
    [AllowAnonymous]
    [Produces("application/javascript")]
    [ProducesResponseType(StatusCodes.Status200OK)]
    public ActionResult GetScript()
    {
        var stream = typeof(ClientScriptController).Assembly.GetManifestResourceStream(ResourceName);
        if (stream is null)
        {
            return NotFound();
        }

        // The URL carries a hash of the script (?v=), so the script can be cached for long.
        Response.Headers.CacheControl = "public, max-age=604800";
        return File(stream, "application/javascript; charset=utf-8");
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
        return new ClientSettingsDto
        {
            DefaultTargetMinutes = Plugin.Instance?.Configuration.DefaultTargetMinutes ?? 10,
        };
    }

    private static string ComputeScriptHash()
    {
        using var stream = typeof(ClientScriptController).Assembly.GetManifestResourceStream(ResourceName);
        return stream is null ? "0" : Convert.ToHexStringLower(SHA256.HashData(stream).AsSpan(0, 6));
    }
}
