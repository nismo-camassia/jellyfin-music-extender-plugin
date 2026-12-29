using System;
using System.Security.Claims;

namespace Jellyfin.Plugin.MusicExtender.Api;

/// <summary>
/// Reads who makes a request.
/// </summary>
public static class LoopPermissions
{
    // Claim set by Jellyfin's authentication handler (Jellyfin.Api.Constants.InternalClaimTypes.UserId).
    private const string UserIdClaim = "Jellyfin-UserId";

    /// <summary>
    /// Gets the id of the user who makes a request.
    /// </summary>
    /// <param name="user">The user of the request.</param>
    /// <returns>The id, empty for an API key, or <c>null</c> if the user is not signed in.</returns>
    public static Guid? GetUserId(ClaimsPrincipal user)
    {
        ArgumentNullException.ThrowIfNull(user);
        return Guid.TryParse(user.FindFirst(UserIdClaim)?.Value, out var id) ? id : null;
    }
}
