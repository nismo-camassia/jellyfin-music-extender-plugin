using System;
using System.IO;
using System.Linq;
using Jellyfin.Plugin.MusicExtender.Loops;
using Jellyfin.Plugin.MusicExtender.Storage;
using Microsoft.Extensions.Logging.Abstractions;
using Xunit;

namespace Jellyfin.Plugin.MusicExtender.Tests;

public sealed class StoreAndIndexerTests : IDisposable
{
    private readonly string _dir = Path.Combine(Path.GetTempPath(), "musicextender-tests-" + Guid.NewGuid().ToString("N"));

    public StoreAndIndexerTests() => Directory.CreateDirectory(_dir);

    public void Dispose() => Directory.Delete(_dir, recursive: true);

    [Fact]
    public void Store_PersistsAndReloads()
    {
        var file = Path.Combine(_dir, "store", "loops.json");
        var id = Guid.NewGuid();
        var store = NewStore(file);
        store.Upsert(new TrackLoops
        {
            ItemId = id,
            Path = "/music/x.flac",
            SampleRate = 48000,
            FileLoops = [new LoopPoint { Id = "a", Start = 1, End = 2, Source = LoopSource.Auto, Score = 0.9 }],
        });
        store.Save();

        var reloaded = NewStore(file).Get(id);

        Assert.NotNull(reloaded);
        Assert.Equal(48000, reloaded.SampleRate);
        var loop = Assert.Single(reloaded.FileLoops);
        Assert.Equal(LoopSource.Auto, loop.Source);
        Assert.Equal(0.9, loop.Score);
        Assert.Equal(id, NewStore(file).FindByPath("/music/x.flac")?.ItemId);
    }

    [Fact]
    public void Store_CorruptFileIsKeptAsideAndStoreStartsEmpty()
    {
        var file = Path.Combine(_dir, "loops.json");
        File.WriteAllText(file, "{ this is not json");

        var store = NewStore(file);

        Assert.Empty(store.GetAll());
        Assert.Single(Directory.GetFiles(_dir, "loops.json.corrupt-*"));
    }

    [Fact]
    public void Indexer_ReadsFileOnceThenUsesStore()
    {
        var media = CopyFixture("legacy.flac");
        var indexer = NewIndexer(out _);
        var id = Guid.NewGuid();

        var first = indexer.GetOrIndex(id, media);
        // Change the file content without changing its date: the indexer must not read it again.
        var date = File.GetLastWriteTimeUtc(media);
        File.Copy(Fixture("no-loop.flac"), media, overwrite: true);
        File.SetLastWriteTimeUtc(media, date);
        var second = indexer.GetOrIndex(id, media);

        Assert.Single(first.FileLoops);
        Assert.Same(first, second);
    }

    [Fact]
    public void Indexer_ChangedFileReplacesFileLoopsButKeepsDatabaseLoops()
    {
        var media = CopyFixture("legacy.flac");
        var indexer = NewIndexer(out _);
        var id = Guid.NewGuid();
        indexer.UpsertDatabaseLoop(id, media, new LoopPoint { Id = "mine", Start = 100, End = 200 });

        File.Copy(Fixture("json.flac"), media, overwrite: true);
        File.SetLastWriteTimeUtc(media, DateTime.UtcNow.AddMinutes(1));
        var track = indexer.GetOrIndex(id, media);

        Assert.Equal(LoopFileSource.JsonTag, track.FileSource);
        Assert.Equal(2, track.FileLoops.Count);
        var mine = Assert.Single(track.DatabaseLoops);
        Assert.Equal(LoopOrigin.Database, mine.Origin);
    }

    [Fact]
    public void Indexer_NewSidecarIsDetectedEvenIfMediaFileIsUnchanged()
    {
        var media = CopyFixture("no-loop.flac");
        var indexer = NewIndexer(out _);
        var id = Guid.NewGuid();
        Assert.Empty(indexer.GetOrIndex(id, media).FileLoops);

        File.Copy(Fixture("sidecar.loops.json"), Path.Combine(_dir, "no-loop.loops.json"));
        var track = indexer.GetOrIndex(id, media);

        Assert.Equal(LoopFileSource.Sidecar, track.FileSource);
        Assert.Single(track.FileLoops);
    }

    [Fact]
    public void Indexer_ReattachesLoopsByPathWhenItemIdChanges()
    {
        var media = CopyFixture("legacy.flac");
        var indexer = NewIndexer(out var store);
        var oldId = Guid.NewGuid();
        var newId = Guid.NewGuid();
        indexer.UpsertDatabaseLoop(oldId, media, new LoopPoint { Id = "mine", Start = 100, End = 200 });

        var track = indexer.GetOrIndex(newId, media);

        Assert.Equal(newId, track.ItemId);
        Assert.Single(track.DatabaseLoops);
        Assert.Null(store.Get(oldId));
    }

    [Fact]
    public void Indexer_DefaultFromDatabaseClearsOtherDatabaseDefaults()
    {
        var media = CopyFixture("legacy.flac");
        var indexer = NewIndexer(out _);
        var id = Guid.NewGuid();
        indexer.UpsertDatabaseLoop(id, media, new LoopPoint { Id = "a", Start = 1, End = 2, IsDefault = true });
        var track = indexer.UpsertDatabaseLoop(id, media, new LoopPoint { Id = "b", Start = 3, End = 4, IsDefault = true });

        Assert.Equal("b", Assert.Single(track.DatabaseLoops, l => l.IsDefault).Id);
        Assert.Equal("b", Assert.Single(track.GetEffectiveLoops(), l => l.IsDefault).Id);
    }

    [Fact]
    public void Indexer_RepairsEntryStoredWithoutSampleRateWhenJellyfinKnowsIt()
    {
        var media = CopyFixture("legacy.flac");
        var indexer = NewIndexer(out var store);
        var id = Guid.NewGuid();
        store.Upsert(new TrackLoops
        {
            ItemId = id,
            Path = media,
            FileLastWriteUtc = File.GetLastWriteTimeUtc(media),
            SampleRate = 0,
        });

        Assert.Equal(0, indexer.GetOrIndex(id, media).SampleRate);   // nothing new to learn: kept as is
        var repaired = indexer.GetOrIndex(id, media, () => new Formats.AudioInfo(44100, 3000));

        Assert.Equal(44100, repaired.SampleRate);
        Assert.Single(repaired.FileLoops);
    }

    [Fact]
    public void Indexer_RemoveDatabaseLoop()
    {
        var media = CopyFixture("legacy.flac");
        var indexer = NewIndexer(out _);
        var id = Guid.NewGuid();
        indexer.UpsertDatabaseLoop(id, media, new LoopPoint { Id = "mine", Start = 1, End = 2 });

        Assert.True(indexer.RemoveDatabaseLoop(id, media, "mine"));
        Assert.False(indexer.RemoveDatabaseLoop(id, media, "mine"));
        Assert.False(indexer.RemoveDatabaseLoop(id, media, "loop-1")); // file loop: not removable
        Assert.Single(indexer.GetOrIndex(id, media).FileLoops);
    }

    private static string Fixture(string name) => Path.Combine(AppContext.BaseDirectory, "Fixtures", name);

    private static JsonLoopStore NewStore(string file) => new(file, NullLogger<JsonLoopStore>.Instance);

    private string CopyFixture(string name)
    {
        var path = Path.Combine(_dir, name);
        File.Copy(Fixture(name), path);
        return path;
    }

    private LoopIndexer NewIndexer(out JsonLoopStore store)
    {
        store = NewStore(Path.Combine(_dir, "store.json"));
        // The library manager is only used by IndexAllAsync, not by the per-file methods tested here.
        return new LoopIndexer(null!, store, NullLogger<LoopIndexer>.Instance);
    }
}
