using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using Jellyfin.Plugin.MusicExtender.Api;
using Jellyfin.Plugin.MusicExtender.Formats;
using Jellyfin.Plugin.MusicExtender.Loops;
using Jellyfin.Plugin.MusicExtender.Storage;
using MediaBrowser.Controller.Entities.Audio;
using Microsoft.Extensions.Logging.Abstractions;
using Xunit;

namespace Jellyfin.Plugin.MusicExtender.Tests;

public sealed class LoopIndexerTests : IDisposable
{
    private readonly TestFolder _folder = new();
    private readonly Guid _user = Guid.NewGuid();

    public void Dispose() => _folder.Dispose();

    [Fact]
    public void ReadsFileOnceThenUsesStore()
    {
        var media = _folder.CopyFixture("legacy.flac");
        var indexer = _folder.NewIndexer();
        var id = Guid.NewGuid();

        var first = indexer.GetOrIndex(id, media);
        ReplaceKeepingDate(media, "no-loop.flac");
        var second = indexer.GetOrIndex(id, media);

        Assert.Single(first.FileLoops);
        Assert.Equal(first.FileLoops, second.FileLoops);
    }

    [Fact]
    public void ChangedFileReplacesFileLoopsButKeepsDatabaseLoops()
    {
        var media = _folder.CopyFixture("legacy.flac");
        var indexer = _folder.NewIndexer();
        var id = Guid.NewGuid();
        indexer.UpsertDatabaseLoop(id, media, new LoopPoint { Id = "mine", Start = 100, End = 200 }, _user);

        File.Copy(TestFolder.Fixture("json.flac"), media, overwrite: true);
        File.SetLastWriteTimeUtc(media, DateTime.UtcNow.AddMinutes(1));
        var track = indexer.GetOrIndex(id, media);

        Assert.Equal(LoopFileSource.JsonTag, track.FileSource);
        Assert.Equal(2, track.FileLoops.Count);
        var mine = Assert.Single(track.DatabaseLoops);
        Assert.Equal(LoopOrigin.Database, mine.Origin);
    }

    [Fact]
    public void NewSidecarIsDetectedEvenIfMediaFileIsUnchanged()
    {
        var media = _folder.CopyFixture("no-loop.flac");
        var indexer = _folder.NewIndexer();
        var id = Guid.NewGuid();
        Assert.Empty(indexer.GetOrIndex(id, media).FileLoops);

        File.Copy(TestFolder.Fixture("sidecar.loops.json"), LoopFileReader.GetSidecarPath(media));
        var track = indexer.GetOrIndex(id, media);

        Assert.Equal(LoopFileSource.Sidecar, track.FileSource);
        Assert.Single(track.FileLoops);
    }

    [Fact]
    public void FileReadByAnOlderRevisionIsReadAgainOnce()
    {
        var media = _folder.CopyFixture("legacy.flac");
        var indexer = _folder.NewIndexer();
        var id = Guid.NewGuid();
        indexer.UpsertDatabaseLoop(id, media, new LoopPoint { Id = "mine", Start = 1, End = 2 }, _user);
        var stored = _folder.Store.Get(id)!;
        _folder.Store.SaveFileData(
        [
            stored with { FileLoops = [], Stamp = stored.Stamp with { ReaderRevision = LoopFileReader.Revision - 1 } },
        ]);

        var track = indexer.GetOrIndex(id, media);

        Assert.Single(track.FileLoops);
        Assert.Single(track.DatabaseLoops);
        Assert.Equal(LoopFileReader.Revision, track.Stamp.ReaderRevision);
    }

    [Fact]
    public void UnreadableFileIsReadAgainUntilItWorks()
    {
        var media = Path.Combine(_folder.Path, "missing.flac");
        var indexer = _folder.NewIndexer();
        var id = Guid.NewGuid();

        var failed = indexer.GetOrIndex(id, media);
        File.Copy(TestFolder.Fixture("legacy.flac"), media);
        File.SetLastWriteTimeUtc(media, failed.Stamp.FileLastWriteUtc); // same date: only the failure tells it must be read again
        var track = indexer.GetOrIndex(id, media);

        Assert.Contains(failed.Warnings, w => w.StartsWith("Could not read file", StringComparison.Ordinal));
        Assert.Single(track.FileLoops);
        Assert.Empty(track.Warnings);
    }

    [Fact]
    public void UnreadableFileKeepsTheEditedLoopsVisible()
    {
        var media = _folder.CopyFixture("legacy.flac");
        var indexer = _folder.NewIndexer();
        var id = Guid.NewGuid();
        indexer.UpsertDatabaseLoop(id, media, new LoopPoint { Id = "mine", Start = 100, End = 200 }, _user);
        File.Delete(media);

        // The sample rate and the duration: those known before, then those of Jellyfin.
        var track = indexer.GetOrIndex(id, media);
        Assert.Equal((44100, 132300), (track.SampleRate, track.TotalSamples));
        Assert.Equal("mine", Assert.Single(TrackLoopsDto.From(track).Loops).Id);
        track = indexer.GetOrIndex(id, media, () => new AudioInfo(48000, 3000));
        Assert.Equal((48000, 144000), (track.SampleRate, track.TotalSamples));
        Assert.StartsWith("Could not read file", Assert.Single(track.Warnings), StringComparison.Ordinal);
    }

    [Fact]
    public void UnreadableSidecarIsReportedAndTriedAgain()
    {
        if (OperatingSystem.IsWindows() || Environment.IsPrivilegedProcess)
        {
            return; // no way to make a file unreadable
        }

        var media = _folder.CopyFixture("legacy.flac");
        var sidecar = LoopFileReader.GetSidecarPath(media);
        File.Copy(TestFolder.Fixture("sidecar.loops.json"), sidecar);
        var mode = File.GetUnixFileMode(sidecar);
        File.SetUnixFileMode(sidecar, UnixFileMode.None);
        var indexer = _folder.NewIndexer();
        var id = Guid.NewGuid();
        indexer.UpsertDatabaseLoop(id, media, new LoopPoint { Id = "mine", Start = 100, End = 200, IsDefault = true }, _user);

        var track = indexer.GetOrIndex(id, media);
        Assert.Equal((44100, 132300), (track.SampleRate, track.TotalSamples));
        Assert.Equal(LoopFileSource.LegacyTags, track.FileSource);
        Assert.Equal(["loop-1", "mine"], track.GetEffectiveLoops().Select(l => l.Id));
        Assert.StartsWith("Could not read the sidecar file", Assert.Single(track.Warnings), StringComparison.Ordinal);

        File.SetUnixFileMode(sidecar, mode); // does not change the date of the file
        track = indexer.GetOrIndex(id, media);
        Assert.Equal(LoopFileSource.Sidecar, track.FileSource);
        Assert.Empty(track.Warnings);
        Assert.Single(track.DatabaseLoops);
    }

    [Fact]
    public void ReattachesLoopsByPathWhenItemIdChanges()
    {
        var media = _folder.CopyFixture("legacy.flac");
        var indexer = _folder.NewIndexer();
        var oldId = Guid.NewGuid();
        var newId = Guid.NewGuid();
        indexer.UpsertDatabaseLoop(oldId, media, new LoopPoint { Id = "mine", Start = 100, End = 200 }, _user);

        var track = indexer.GetOrIndex(newId, media);

        Assert.Equal(newId, track.ItemId);
        Assert.Single(track.DatabaseLoops);
        Assert.Null(_folder.Store.Get(oldId));
    }

    [Fact]
    public void RepairsEntryStoredWithoutSampleRateWhenJellyfinKnowsIt()
    {
        var media = _folder.CopyFixture("legacy.flac");
        var indexer = _folder.NewIndexer();
        var id = Guid.NewGuid();
        _folder.Store.SaveFileData(
        [
            new TrackLoops
            {
                ItemId = id,
                Stamp = new FileStamp(media, File.GetLastWriteTimeUtc(media), null, LoopFileReader.Revision, 0),
            },
        ]);

        Assert.Equal(0, indexer.GetOrIndex(id, media).SampleRate);   // nothing new to learn: kept as is
        var repaired = indexer.GetOrIndex(id, media, () => new AudioInfo(44100, 3000));

        Assert.Equal(44100, repaired.SampleRate);
        Assert.Single(repaired.FileLoops);
    }

    [Fact]
    public void RemovingAnOverrideBringsTheFileLoopBack()
    {
        var media = _folder.CopyFixture("legacy.flac");
        var indexer = _folder.NewIndexer();
        var id = Guid.NewGuid();
        var rejected = indexer.UpsertDatabaseLoop(
            id, media, new LoopPoint { Id = "loop-1", Start = 44100, End = 132300, Status = LoopStatus.Rejected }, _user);
        Assert.Equal(LoopStatus.Rejected, Assert.Single(rejected.GetEffectiveLoops()).Status);

        Assert.True(indexer.RemoveDatabaseLoop(id, media, "loop-1"));

        var restored = Assert.Single(indexer.GetOrIndex(id, media).GetEffectiveLoops());
        Assert.Equal(LoopStatus.Accepted, restored.Status);
        Assert.Equal(LoopOrigin.File, restored.Origin);
        Assert.True(restored.IsDefault);
        Assert.False(indexer.RemoveDatabaseLoop(id, media, "loop-1")); // only the file loop is left: not removable
    }

    [Fact]
    public void Beats_AreReadFromTheSidecarOnDemand()
    {
        var media = _folder.CopyFixture("legacy.flac");
        var indexer = _folder.NewIndexer();
        var id = Guid.NewGuid();
        Assert.Null(indexer.GetBeats(indexer.GetOrIndex(id, media)));

        File.WriteAllText(
            LoopFileReader.GetSidecarPath(media),
            """{"sampleRate": 22050, "loops": [], "beats": {"tempo": 120, "positions": [0, 11025, 22050], "downbeats": [0]}}""");
        var track = indexer.GetOrIndex(id, media);
        var beats = indexer.GetBeats(track);

        Assert.True(track.HasBeats);
        Assert.Equal(LoopFileSource.LegacyTags, track.FileSource); // no loop in the sidecar: the tags are not hidden
        Assert.NotNull(beats);
        Assert.Equal([0, 22050, 44100], beats.Positions);
        Assert.Equal(44100, beats.SampleRate);
    }

    [Fact]
    public async Task IndexAll_ReadsOnlyNewAndChangedFiles()
    {
        var unchanged = NewItem(_folder.CopyFixture("legacy.flac"));
        var changed = NewItem(_folder.CopyFixture("no-loop.flac"));
        var withoutPath = new Audio { Id = Guid.NewGuid() };
        var indexer = new LoopIndexer(Stubs.LibraryManager(unchanged, changed, withoutPath), _folder.Store, NullLogger<LoopIndexer>.Instance);

        var first = await indexer.IndexAllAsync(new Progress<double>(), CancellationToken.None);
        File.Copy(TestFolder.Fixture("sidecar.loops.json"), LoopFileReader.GetSidecarPath(changed.Path));
        var second = await indexer.IndexAllAsync(new Progress<double>(), CancellationToken.None);
        var third = await indexer.IndexAllAsync(new Progress<double>(), CancellationToken.None);

        Assert.Equal(new IndexSummary(3, 2, 1, 0), first);
        Assert.Equal(new IndexSummary(3, 1, 1, 0), second);
        Assert.Equal(new IndexSummary(3, 0, 0, 0), third);
        Assert.Single(_folder.Store.Get(changed.Id)!.FileLoops);
    }

    [Fact]
    public async Task IndexAll_ATrackThatCannotBeStoredDoesNotStopTheOthers()
    {
        var items = Enumerable.Range(0, 3).Select(i => NewItem(CopyFixtureAs("legacy.flac", i + ".flac"))).ToArray();
        var store = Stubs.Create<ILoopStore>((method, args) =>
        {
            if (args is [IReadOnlyCollection<TrackLoops> tracks] && tracks.Any(t => t.ItemId.Equals(items[1].Id)))
            {
                throw new ArgumentException("cannot be written");
            }

            return typeof(ILoopStore).GetMethod(method)!.Invoke(_folder.Store, args);
        });
        var indexer = new LoopIndexer(Stubs.LibraryManager(items), store, NullLogger<LoopIndexer>.Instance);

        await indexer.IndexAllAsync(new Progress<double>(), CancellationToken.None);

        Assert.Equal(new[] { items[0].Id, items[2].Id }.Order(), _folder.Store.GetFileStamps().Keys.Order());
    }

    [Fact]
    public async Task IndexAll_StopsWhenTheDatabaseCannotBeUsed()
    {
        var calls = 0;
        var store = Stubs.Create<ILoopStore>((method, _) =>
        {
            if (method == nameof(ILoopStore.GetFileStamps))
            {
                return new Dictionary<Guid, FileStamp>();
            }

            calls++;
            throw new LoopStoreUnavailableException("no database");
        });
        var items = Enumerable.Range(0, 3).Select(i => NewItem(CopyFixtureAs("legacy.flac", i + ".flac"))).ToArray();
        var indexer = new LoopIndexer(Stubs.LibraryManager(items), store, NullLogger<LoopIndexer>.Instance);

        await Assert.ThrowsAsync<LoopStoreUnavailableException>(() => indexer.IndexAllAsync(new Progress<double>(), CancellationToken.None));
        Assert.Equal(1, calls);
    }

    [Fact]
    public async Task IndexAll_KeepsWhatWasReadWhenCancelled()
    {
        var items = Enumerable.Range(0, 3).Select(i => NewItem(CopyFixtureAs("legacy.flac", i + ".flac"))).ToArray();
        var indexer = new LoopIndexer(Stubs.LibraryManager(items), _folder.Store, NullLogger<LoopIndexer>.Instance);
        using var cancellation = new CancellationTokenSource();

        await Assert.ThrowsAsync<OperationCanceledException>(
            () => indexer.IndexAllAsync(new CancelAtFirstReport(cancellation), cancellation.Token));

        Assert.Equal([items[0].Id], _folder.Store.GetFileStamps().Keys);
    }

    [Fact]
    public async Task EditsMadeDuringAFullIndexingAreKept()
    {
        var items = Enumerable.Range(0, 60).Select(i => NewItem(CopyFixtureAs("legacy.flac", i + ".flac"))).ToArray();
        var indexer = new LoopIndexer(Stubs.LibraryManager(items), _folder.Store, NullLogger<LoopIndexer>.Instance);

        var editing = Task.Run(() => Parallel.ForEach(
            items,
            item => indexer.UpsertDatabaseLoop(item.Id, item.Path, new LoopPoint { Id = "mine", Start = 1, End = 2 }, _user)));
        while (!editing.IsCompleted)
        {
            // New dates: every file is read and written again by each run.
            Array.ForEach(items, i => File.SetLastWriteTimeUtc(i.Path, DateTime.UtcNow));
            await indexer.IndexAllAsync(new Progress<double>(), CancellationToken.None);
        }

        await editing;
        await indexer.IndexAllAsync(new Progress<double>(), CancellationToken.None);
        Assert.All(items, item =>
        {
            var track = _folder.Store.Get(item.Id)!;
            Assert.Equal("mine", Assert.Single(track.DatabaseLoops).Id);
            Assert.Single(track.FileLoops);
        });
    }

    private static Audio NewItem(string path) => new() { Id = Guid.NewGuid(), Path = path };

    private static void ReplaceKeepingDate(string media, string fixture)
    {
        var date = File.GetLastWriteTimeUtc(media);
        File.Copy(TestFolder.Fixture(fixture), media, overwrite: true);
        File.SetLastWriteTimeUtc(media, date);
    }

    private string CopyFixtureAs(string name, string newName)
    {
        var path = Path.Combine(_folder.Path, newName);
        File.Copy(TestFolder.Fixture(name), path);
        return path;
    }

    private sealed class CancelAtFirstReport(CancellationTokenSource source) : IProgress<double>
    {
        public void Report(double value) => source.Cancel();
    }
}
