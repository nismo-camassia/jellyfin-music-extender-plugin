using System;
using System.Collections.Generic;
using System.Data.Common;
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
    // Files written per transaction by a full indexing.
    private const int BatchSize = 500;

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
    /// <param name="audioInfo">Provides the audio properties known by Jellyfin; only called when needed to read the file.</param>
    /// <returns>The up-to-date entry.</returns>
    public TrackLoops GetOrIndex(Guid itemId, string path, Func<AudioInfo?>? audioInfo = null)
    {
        var stored = _store.Get(itemId);
        if (stored is not null && IsUpToDate(stored.Stamp, path, audioInfo))
        {
            return stored;
        }

        var track = ReadFile(itemId, path, audioInfo);
        _store.SaveFileData([track]);
        return _store.Get(itemId) ?? track;
    }

    /// <summary>
    /// Gets the beats of a track, from its sidecar file.
    /// </summary>
    /// <param name="track">The up-to-date entry of the track.</param>
    /// <returns>The beats, or <c>null</c> if there are none.</returns>
    public BeatGrid? GetBeats(TrackLoops track)
    {
        ArgumentNullException.ThrowIfNull(track);
        if (!track.HasBeats)
        {
            return null;
        }

        try
        {
            return LoopFileReader.ReadBeats(track.Stamp.Path, track.SampleRate, track.TotalSamples);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            _logger.LogWarning(ex, "Could not read the beats of {Path}", track.Stamp.Path);
            return null;
        }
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
        var stamps = _store.GetFileStamps();
        var pending = new List<TrackLoops>(BatchSize);
        for (var i = 0; i < items.Count; i++)
        {
            if (cancellationToken.IsCancellationRequested)
            {
                // Keep what was read so far: the next run goes on from there.
                SaveBatch(pending);
                cancellationToken.ThrowIfCancellationRequested();
            }

            var item = items[i];
            if (!string.IsNullOrEmpty(item.Path)
                && !(stamps.TryGetValue(item.Id, out var stamp) && IsUpToDate(stamp, item.Path, () => GetAudioInfo(item))))
            {
                var track = ReadFile(item.Id, item.Path, () => GetAudioInfo(item));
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

                // Files are read outside any transaction, then written many at a time.
                pending.Add(track);
                if (pending.Count == BatchSize)
                {
                    SaveBatch(pending);
                    pending.Clear();
                }
            }

            progress.Report(100.0 * (i + 1) / items.Count);
        }

        SaveBatch(pending);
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
    /// <param name="loop">The loop.</param>
    /// <param name="userId">The user who made the change.</param>
    /// <param name="audioInfo">Provides the audio properties known by Jellyfin.</param>
    /// <returns>The updated entry.</returns>
    public TrackLoops UpsertDatabaseLoop(Guid itemId, string path, LoopPoint loop, Guid userId, Func<AudioInfo?>? audioInfo = null)
    {
        ArgumentNullException.ThrowIfNull(loop);
        GetOrIndex(itemId, path, audioInfo);
        return _store.SaveDatabaseLoop(itemId, loop, userId);
    }

    /// <summary>
    /// Removes a loop created in Jellyfin. If it replaced a loop of the file, that one is visible again.
    /// </summary>
    /// <param name="itemId">The item id.</param>
    /// <param name="path">The media file path.</param>
    /// <param name="loopId">The loop id.</param>
    /// <param name="audioInfo">Provides the audio properties known by Jellyfin.</param>
    /// <returns><c>true</c> if a database loop was removed.</returns>
    public bool RemoveDatabaseLoop(Guid itemId, string path, string loopId, Func<AudioInfo?>? audioInfo = null)
    {
        GetOrIndex(itemId, path, audioInfo);
        return _store.RemoveDatabaseLoop(itemId, loopId);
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

    private static bool IsUpToDate(FileStamp stamp, string path, Func<AudioInfo?>? audioInfo)
        => stamp.ReaderRevision == LoopFileReader.Revision
            && string.Equals(stamp.Path, path, StringComparison.Ordinal)
            && stamp.FileLastWriteUtc == GetLastWriteUtc(path)
            && stamp.SidecarLastWriteUtc == LoopFileReader.GetSidecarLastWriteUtc(path)
            // An entry stored without sample rate is repaired as soon as Jellyfin can tell it.
            && (stamp.SampleRate > 0 || audioInfo?.Invoke() is not { SampleRate: > 0 });

    /// <summary>
    /// Stores what was read from many files. One that cannot be stored must not prevent the others from being so.
    /// </summary>
    private void SaveBatch(List<TrackLoops> tracks)
    {
        try
        {
            _store.SaveFileData(tracks);
        }
        catch (Exception ex) when (IsAboutOneTrack(ex))
        {
            // Nothing was stored: the batch is a single transaction.
            foreach (var track in tracks)
            {
                try
                {
                    _store.SaveFileData([track]);
                }
                catch (Exception trackError) when (IsAboutOneTrack(trackError))
                {
                    _logger.LogError(trackError, "Could not store the loops of {Path}", track.Stamp.Path);
                }
            }
        }

        // The other errors are those of the database, which would be the same for every track.
        static bool IsAboutOneTrack(Exception ex) => ex is not (DbException or LoopStoreUnavailableException);
    }

    private TrackLoops ReadFile(Guid itemId, string path, Func<AudioInfo?>? audioInfo)
    {
        AudioInfo? info = null;
        LoopFileContent content;
        try
        {
            info = audioInfo?.Invoke();
            content = LoopFileReader.Read(path, info);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or InvalidOperationException or NotSupportedException)
        {
            _logger.LogWarning(ex, "Could not read loop metadata of {Path}", path);

            // The loops created in Jellyfin can neither be shown nor checked without the sample rate and the duration.
            var stored = info is { SampleRate: > 0 } ? null : _store.Get(itemId);
            content = new LoopFileContent
            {
                SampleRate = stored?.SampleRate ?? info?.SampleRate ?? 0,
                TotalSamples = stored?.TotalSamples ?? info?.TotalSamples ?? 0,
                LastWriteUtc = GetLastWriteUtc(path),
                IsIncomplete = true,
                Warnings = ["Could not read file: " + ex.Message],
            };
        }

        // Read again next time if something is missing: a permission can be fixed without changing the date of the file.
        var revision = content.IsIncomplete ? 0 : LoopFileReader.Revision;

        return new TrackLoops
        {
            ItemId = itemId,
            Stamp = new FileStamp(path, content.LastWriteUtc, content.SidecarLastWriteUtc, revision, content.SampleRate),
            TotalSamples = content.TotalSamples,
            FileSource = content.Source,
            FileLoops = content.Loops,
            HasBeats = content.HasBeats,
            Warnings = content.Warnings,
        };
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
