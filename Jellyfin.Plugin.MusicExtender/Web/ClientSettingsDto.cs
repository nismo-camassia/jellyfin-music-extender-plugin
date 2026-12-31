namespace Jellyfin.Plugin.MusicExtender.Web;

/// <summary>
/// Settings of the web player.
/// </summary>
public sealed record ClientSettingsDto
{
    /// <summary>Gets the duration offered first in the menu, in minutes.</summary>
    public int DefaultTargetMinutes { get; init; }

    /// <summary>Gets a value indicating whether the user who asks may edit loops.</summary>
    public bool CanEditLoops { get; init; }
}
