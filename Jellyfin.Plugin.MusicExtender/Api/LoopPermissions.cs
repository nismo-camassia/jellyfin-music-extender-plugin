using System;
using System.Linq;
using System.Security.Claims;
using Jellyfin.Plugin.MusicExtender.Configuration;

namespace Jellyfin.Plugin.MusicExtender.Api;

/// <summary>
/// Decides who may edit loops: administrators, and the users they chose in the plugin configuration.
/// </summary>
public static class LoopPermissions
{
    // Role and claim set by Jellyfin's authentication handler (Jellyfin.Api.Constants.UserRoles and InternalClaimTypes).
    private const string AdministratorRole = "Administrator";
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

    /// <summary>
    /// Tells whether a user may create, change and delete loops. Access to the track itself is checked separately.
    /// </summary>
    /// <param name="user">The user of the request.</param>
    /// <param name="configuration">The plugin configuration.</param>
    /// <returns><c>true</c> if the user may edit loops.</returns>
    public static bool CanEdit(ClaimsPrincipal user, PluginConfiguration? configuration)
    {
        ArgumentNullException.ThrowIfNull(user);
        return user.IsInRole(AdministratorRole)
            || (GetUserId(user) is { } id && id != Guid.Empty && configuration?.LoopEditorUserIds.Contains(id) == true);
    }
}
