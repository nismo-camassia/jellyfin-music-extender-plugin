using System;
using System.Collections.Generic;
using Jellyfin.Plugin.MusicExtender.Loops;

namespace Jellyfin.Plugin.MusicExtender.Storage;

/// <summary>
/// Stores the loops of tracks. This is the only place where loops created in Jellyfin live:
/// the plugin never writes media files.
/// What is read from files and what is created in Jellyfin are written by separate methods,
/// so that indexing can never undo an edit made at the same time.
/// Every method throws <see cref="LoopStoreUnavailableException"/> if the storage cannot be used.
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
    /// Gets what is needed to tell which files have changed, for every track.
    /// </summary>
    /// <returns>The stamp of each stored track, by item id.</returns>
    IReadOnlyDictionary<Guid, FileStamp> GetFileStamps();

    /// <summary>
    /// Stores what was read from media files, in one transaction. The loops created in Jellyfin are left as they are.
    /// If a track is unknown but its path is known under another item id (library rebuilt), that entry
    /// and its loops created in Jellyfin are attached to the new id.
    /// </summary>
    /// <param name="tracks">The tracks read; their <see cref="TrackLoops.DatabaseLoops"/> are ignored.</param>
    void SaveFileData(IReadOnlyCollection<TrackLoops> tracks);

    /// <summary>
    /// Adds or replaces a loop created in Jellyfin, for a track already stored. If it is the default loop,
    /// the other loops created in Jellyfin for this track no longer are.
    /// </summary>
    /// <param name="itemId">The Jellyfin item id.</param>
    /// <param name="loop">The loop.</param>
    /// <param name="userId">The user who made the change.</param>
    /// <returns>The entry after the change.</returns>
    TrackLoops SaveDatabaseLoop(Guid itemId, LoopPoint loop, Guid userId);

    /// <summary>
    /// Removes a loop created in Jellyfin.
    /// </summary>
    /// <param name="itemId">The Jellyfin item id.</param>
    /// <param name="loopId">The loop id.</param>
    /// <returns><c>true</c> if there was such a loop.</returns>
    bool RemoveDatabaseLoop(Guid itemId, string loopId);
}
