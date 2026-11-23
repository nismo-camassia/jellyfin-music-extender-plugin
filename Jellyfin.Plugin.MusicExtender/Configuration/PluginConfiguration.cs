using MediaBrowser.Model.Plugins;

namespace Jellyfin.Plugin.MusicExtender.Configuration;

/// <summary>
/// Plugin configuration.
/// </summary>
public class PluginConfiguration : BasePluginConfiguration
{
    /// <summary>
    /// Gets or sets the default target duration of an extended track, in minutes.
    /// </summary>
    public int DefaultTargetMinutes { get; set; } = 10;
}
