using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using MediaBrowser.Controller.Entities;
using MediaBrowser.Controller.Entities.Audio;
using MediaBrowser.Controller.Library;
using MediaBrowser.Model.Entities;

namespace Jellyfin.Plugin.MusicExtender.Tests;

/// <summary>
/// The few parts of Jellyfin the plugin calls, without a server.
/// </summary>
internal static class Stubs
{
    /// <summary>Gives a library manager that knows these items and refuses access to everything else.</summary>
    public static ILibraryManager LibraryManager(params Audio[] items)
    {
        // Used by BaseItem.GetMediaStreams: Jellyfin knows nothing about the streams of the test files.
        BaseItem.MediaSourceManager ??= Create<IMediaSourceManager>((_, _) => new List<MediaStream>());
        return Create<ILibraryManager>((method, args) => method switch
        {
            nameof(ILibraryManager.GetItemList) => items.ToList<BaseItem>(),
            nameof(ILibraryManager.GetItemById) => items.FirstOrDefault(i => i.Id.Equals(args[0])),
            _ => throw new NotSupportedException(method),
        });
    }

    private static T Create<T>(Func<string, object?[], object?> onCall)
        where T : class
    {
        var proxy = DispatchProxy.Create<T, Proxy>();
        ((Proxy)(object)proxy).OnCall = onCall;
        return proxy;
    }

    public class Proxy : DispatchProxy
    {
        public Func<string, object?[], object?>? OnCall { get; set; }

        protected override object? Invoke(MethodInfo? targetMethod, object?[]? args) => OnCall!(targetMethod!.Name, args ?? []);
    }
}
