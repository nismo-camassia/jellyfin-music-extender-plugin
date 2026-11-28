using System;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;
using MediaBrowser.Model.Tasks;

namespace Jellyfin.Plugin.MusicExtender.Tasks;

/// <summary>
/// Scheduled task that reads the loops already present in media files (sidecar files and tags) into the loop store (issue #5).
/// Does no audio analysis and never writes media files.
/// </summary>
public sealed class IndexLoopsTask : IScheduledTask
{
    private readonly LoopIndexer _indexer;

    /// <summary>
    /// Initializes a new instance of the <see cref="IndexLoopsTask"/> class.
    /// </summary>
    /// <param name="indexer">The loop indexer.</param>
    public IndexLoopsTask(LoopIndexer indexer)
    {
        _indexer = indexer;
    }

    /// <inheritdoc />
    public string Name => "Index loop points";

    /// <inheritdoc />
    public string Key => "MusicExtenderIndexLoops";

    /// <inheritdoc />
    public string Description => "Reads loop points (LOOPSTART/LOOPLENGTH tags, LOOPS tag, .loops.json files) from music files. Only new or changed files are read.";

    /// <inheritdoc />
    public string Category => "Music Extender";

    /// <inheritdoc />
    public Task ExecuteAsync(IProgress<double> progress, CancellationToken cancellationToken)
        => _indexer.IndexAllAsync(progress, cancellationToken);

    /// <inheritdoc />
    public IEnumerable<TaskTriggerInfo> GetDefaultTriggers()
    {
        yield return new TaskTriggerInfo { Type = TaskTriggerInfoType.StartupTrigger };
        yield return new TaskTriggerInfo { Type = TaskTriggerInfoType.IntervalTrigger, IntervalTicks = TimeSpan.FromHours(12).Ticks };
    }
}
