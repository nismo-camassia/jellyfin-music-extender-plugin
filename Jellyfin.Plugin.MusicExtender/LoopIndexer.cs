using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using Jellyfin.Data.Enums;
using Jellyfin.Plugin.MusicExtender.Formats;
using Jellyfin.Plugin.MusicExtender.Loops;
using Jellyfin.Plugin.MusicExtender.Storage;
using MediaBrowser.Controller.Entities;
using MediaBrowser.Controller.Library;
using MediaBrowser.Model.Entities;
using Microsoft.Extensions.Logging;

namespace Jellyfin.Plugin.MusicExtender;

/// <summary>
/// Keeps the loop store in sync with the media files, and applies changes made in Jellyfin.
/// Reads media files, never writes them.
/// </summary>
public sealed class LoopIndexer
{
    private readonly ILibraryManager _libraryManager;
    private readonly ILoopStore _store;
    private readonly ILogger<LoopIndexer> _logger;

    /// <summary>
    /// Initializes a new instance of the <see cref="LoopIndexer"/> class.
    /// </summary>
    /// <param name="libraryManager">The library manager.</param>
    /// <param name="store">The loop store.</param>
    /// <param name="logger">The logger.</param>
    public LoopIndexer(ILibraryManager libraryManager, ILoopStore store, ILogger<LoopIndexer> logger)
    {
        _libraryManager = libraryManager;
        _store = store;
        _logger = logger;
    }

    /// <summary>
    /// Gets the loops of a track, reading its file first if it was never indexed or has changed.
    /// </summary>
    /// <param name="itemId">The item id.</param>
    /// <param name="path">The media file path.</param>
    /// <param name="audioInfo">Provides the audio properties known by Jellyfin; only called when the file is read.</param>
    /// <returns>The up-to-date entry.</returns>
    public TrackLoops GetOrIndex(Guid itemId, string path, Func<AudioInfo?>? audioInfo = null)
    {
        var (track, changed) = Refresh(itemId, path, audioInfo);
        if (changed)
        {
            _store.Save();
        }

        return track;
    }

    /// <summary>
    /// Indexes all audio items of all libraries. Only changed files are read again.
    /// </summary>
    /// <param name="progress">Progress, from 0 to 100.</param>
    /// <param name="cancellationToken">The cancellation token.</param>
    /// <returns>A summary of the run.</returns>
    public Task<IndexSummary> IndexAllAsync(IProgress<double> progress, CancellationToken cancellationToken)
    {
        ArgumentNullException.ThrowIfNull(progress);

        var items = _libraryManager.GetItemList(new InternalItemsQuery
        {
            IncludeItemTypes = [BaseItemKind.Audio],
            IsVirtualItem = false,
            Recursive = true,
        });

        int read = 0, withLoops = 0, withWarnings = 0;
        for (var i = 0; i < items.Count; i++)
        {
            cancellationToken.ThrowIfCancellationRequested();
            var item = items[i];
            if (string.IsNullOrEmpty(item.Path))
            {
                continue;
            }

            var (track, changed) = Refresh(item.Id, item.Path, () => GetAudioInfo(item));
            if (changed)
            {
                read++;
                if (track.FileLoops.Count > 0)
                {
                    withLoops++;
                }

                if (track.Warnings.Count > 0)
                {
                    withWarnings++;
                    _logger.LogWarning("Loop metadata problems in {Path}: {Warnings}", item.Path, string.Join(" | ", track.Warnings));
                }
            }

            // Persist regularly so a long first run is not lost if the server stops.
            if (read > 0 && read % 500 == 0)
            {
                _store.Save();
            }

            progress.Report(100.0 * (i + 1) / items.Count);
        }

        _store.Save();
        var summary = new IndexSummary(items.Count, read, withLoops, withWarnings);
        _logger.LogInformation(
            "Loop indexing done: {Total} audio items, {Read} files read, {WithLoops} with loops, {WithWarnings} with warnings",
            summary.TotalItems,
            summary.FilesRead,
            summary.FilesWithLoops,
            summary.FilesWithWarnings);
        return Task.FromResult(summary);
    }

    /// <summary>
    /// Adds or replaces a loop created in Jellyfin. Never touches the media file.
    /// </summary>
    /// <param name="itemId">The item id.</param>
    /// <param name="path">The media file path.</param>
    /// <param name="loop">The loop; its origin is forced to <see cref="LoopOrigin.Database"/>.</param>
    /// <param name="audioInfo">Provides the audio properties known by Jellyfin.</param>
    /// <returns>The updated entry.</returns>
    public TrackLoops UpsertDatabaseLoop(Guid itemId, string path, LoopPoint loop, Func<AudioInfo?>? audioInfo = null)
    {
        ArgumentNullException.ThrowIfNull(loop);
        var track = GetOrIndex(itemId, path, audioInfo);
        var loops = track.DatabaseLoops.Where(l => !string.Equals(l.Id, loop.Id, StringComparison.Ordinal));
        if (loop.IsDefault)
        {
            loops = loops.Select(l => l with { IsDefault = false });
        }

        var updated = track with { DatabaseLoops = loops.Append(loop with { Origin = LoopOrigin.Database }).ToList() };
        _store.Upsert(updated);
        _store.Save();
        return updated;
    }

    /// <summary>
    /// Removes a loop created in Jellyfin.
    /// </summary>
    /// <param name="itemId">The item id.</param>
    /// <param name="path">The media file path.</param>
    /// <param name="loopId">The loop id.</param>
    /// <param name="audioInfo">Provides the audio properties known by Jellyfin.</param>
    /// <returns><c>true</c> if a database loop was removed.</returns>
    public bool RemoveDatabaseLoop(Guid itemId, string path, string loopId, Func<AudioInfo?>? audioInfo = null)
    {
        var track = GetOrIndex(itemId, path, audioInfo);
        var remaining = track.DatabaseLoops.Where(l => !string.Equals(l.Id, loopId, StringComparison.Ordinal)).ToList();
        if (remaining.Count == track.DatabaseLoops.Count)
        {
            return false;
        }

        _store.Upsert(track with { DatabaseLoops = remaining });
        _store.Save();
        return true;
    }

    /// <summary>
    /// Gets the audio properties of an item from Jellyfin's own analysis (ffprobe at library scan).
    /// </summary>
    /// <param name="item">The library item.</param>
    /// <returns>The audio properties, or <c>null</c> if Jellyfin has none.</returns>
    public static AudioInfo? GetAudioInfo(BaseItem item)
    {
        ArgumentNullException.ThrowIfNull(item);
        var sampleRate = item.GetMediaStreams().FirstOrDefault(s => s.Type == MediaStreamType.Audio)?.SampleRate ?? 0;
        var durationMs = (item.RunTimeTicks ?? 0) / (double)TimeSpan.TicksPerMillisecond;
        return sampleRate > 0 || durationMs > 0 ? new AudioInfo(sampleRate, durationMs) : null;
    }

    private (TrackLoops Track, bool Changed) Refresh(Guid itemId, string path, Func<AudioInfo?>? audioInfoProvider)
    {
        var existing = _store.Get(itemId);

        // Same item id lost (library rebuilt): re-attach the entry found by path, keeping its database loops.
        if (existing is null)
        {
            var byPath = _store.FindByPath(path);
            if (byPath is not null && byPath.ItemId != itemId)
            {
                _logger.LogInformation("Re-attaching loops of {Path} from item {OldId} to {NewId}", path, byPath.ItemId, itemId);
                _store.Remove(byPath.ItemId);
                existing = byPath with { ItemId = itemId };
            }
        }

        var lastWrite = GetLastWriteUtc(path);
        var audioInfo = new Lazy<AudioInfo?>(() => audioInfoProvider?.Invoke());
        if (existing is not null
            && string.Equals(existing.Path, path, StringComparison.Ordinal)
            && existing.FileLastWriteUtc == lastWrite
            && existing.SidecarLastWriteUtc == LoopFileReader.GetSidecarLastWriteUtc(path)
            // An entry stored without sample rate is repaired as soon as Jellyfin can tell it.
            && (existing.SampleRate > 0 || audioInfo.Value is not { SampleRate: > 0 }))
        {
            return (existing, false);
        }

        LoopFileContent content;
        try
        {
            content = LoopFileReader.Read(path, audioInfo.Value);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or InvalidOperationException or NotSupportedException)
        {
            _logger.LogWarning(ex, "Could not read loop metadata of {Path}", path);
            content = new LoopFileContent { LastWriteUtc = lastWrite, Warnings = ["Could not read file: " + ex.Message] };
        }

        var track = new TrackLoops
        {
            ItemId = itemId,
            Path = path,
            FileLastWriteUtc = content.LastWriteUtc,
            SidecarLastWriteUtc = content.SidecarLastWriteUtc,
            SampleRate = content.SampleRate,
            TotalSamples = content.TotalSamples,
            FileSource = content.Source,
            FileLoops = content.Loops,
            DatabaseLoops = existing?.DatabaseLoops ?? [],
            Warnings = content.Warnings,
        };
        _store.Upsert(track);
        return (track, true);
    }

    private static DateTime GetLastWriteUtc(string path)
    {
        try
        {
            return File.GetLastWriteTimeUtc(path);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            return DateTime.MinValue;
        }
    }
}
