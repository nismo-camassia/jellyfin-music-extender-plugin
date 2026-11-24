using System.IO;
using Jellyfin.Plugin.MusicExtender.Storage;
using Jellyfin.Plugin.MusicExtender.Web;
using MediaBrowser.Common.Configuration;
using MediaBrowser.Controller;
using MediaBrowser.Controller.Plugins;
using Microsoft.AspNetCore.Hosting;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging;

namespace Jellyfin.Plugin.MusicExtender;

/// <summary>
/// Registers the plugin services in Jellyfin's dependency injection.
/// </summary>
public class PluginServiceRegistrator : IPluginServiceRegistrator
{
    /// <inheritdoc />
    public void RegisterServices(IServiceCollection serviceCollection, IServerApplicationHost applicationHost)
    {
        serviceCollection.AddSingleton<ILoopStore>(sp => new JsonLoopStore(
            Path.Combine(sp.GetRequiredService<IApplicationPaths>().DataPath, "musicextender", "loops.json"),
            sp.GetRequiredService<ILogger<JsonLoopStore>>()));
        serviceCollection.AddSingleton<LoopIndexer>();

        // Adds the web player script to jellyfin-web's index.html (issue #7).
        serviceCollection.AddTransient<IStartupFilter, ScriptInjectionStartupFilter>();
    }
}
