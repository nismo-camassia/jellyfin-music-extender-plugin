using System;
using System.Diagnostics.CodeAnalysis;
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

    /// <summary>
    /// Gets or sets the ids of the users allowed to edit loops. Administrators always are.
    /// </summary>
    [SuppressMessage("Performance", "CA1819:Properties should not return arrays", Justification = "Read and written by the XML and JSON serializers.")]
    public Guid[] LoopEditorUserIds { get; set; } = [];
}
