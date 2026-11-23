using System;
using System.Collections.Generic;
using Jellyfin.Plugin.MusicExtender.Loops;

namespace Jellyfin.Plugin.MusicExtender.Storage;

/// <summary>
/// Stores the loops of tracks. By default this is the only place where loops created in Jellyfin live:
/// the plugin never writes media files unless explicitly allowed (see issue #6).
/// </summary>
public interface ILoopStore
{
    /// <summary>
    /// Gets the stored loops of a track.
    /// </summary>
    /// <param name="itemId">The Jellyfin item id.</param>
    /// <returns>The stored entry, or <c>null</c>.</returns>
    TrackLoops? Get(Guid itemId);

    /// <summary>
    /// Finds an entry by media path, to re-attach loops when an item id changed (library rebuilt, file moved back).
    /// </summary>
    /// <param name="path">The media file path.</param>
    /// <returns>The stored entry, or <c>null</c>.</returns>
    TrackLoops? FindByPath(string path);

    /// <summary>
    /// Adds or replaces the entry of a track.
    /// </summary>
    /// <param name="track">The entry.</param>
    void Upsert(TrackLoops track);

    /// <summary>
    /// Removes the entry of a track.
    /// </summary>
    /// <param name="itemId">The Jellyfin item id.</param>
    void Remove(Guid itemId);

    /// <summary>
    /// Gets all stored entries.
    /// </summary>
    /// <returns>A snapshot of the entries.</returns>
    IReadOnlyList<TrackLoops> GetAll();

    /// <summary>
    /// Writes pending changes to persistent storage.
    /// </summary>
    void Save();
}
