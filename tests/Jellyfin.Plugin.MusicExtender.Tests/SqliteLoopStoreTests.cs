using System;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using Jellyfin.Plugin.MusicExtender.Formats;
using Jellyfin.Plugin.MusicExtender.Loops;
using Jellyfin.Plugin.MusicExtender.Storage;
using Microsoft.Data.Sqlite;
using Xunit;

namespace Jellyfin.Plugin.MusicExtender.Tests;

public sealed class SqliteLoopStoreTests : IDisposable
{
    private readonly TestFolder _folder = new();
    private readonly Guid _id = Guid.NewGuid();
    private readonly Guid _user = Guid.NewGuid();

    public void Dispose() => _folder.Dispose();

    [Fact]
    public void PersistsAndReloads()
    {
        var track = Track(_id, "/music/été 'x'.flac") with
        {
            TotalSamples = 480000,
            FileSource = LoopFileSource.Sidecar,
            HasBeats = true,
            Warnings = ["a warning"],
            FileLoops = [new LoopPoint { Id = "a", Start = 1, End = 2, Source = LoopSource.Auto, Score = 0.9, Status = LoopStatus.Suggested }],
        };
        var edited = new LoopPoint
        {
            Id = "mine", Name = "Réglée", Start = 100, End = 200, XfadeMs = 40, IsDefault = true, Origin = LoopOrigin.Database,
        };
        _folder.Store.SaveFileData([track]);
        _folder.Store.SaveDatabaseLoop(_id, edited, _user);

        var reloaded = _folder.Restart().Get(_id);

        Assert.NotNull(reloaded);
        Assert.Equal(track.Stamp, reloaded.Stamp);
        Assert.Equal(480000, reloaded.TotalSamples);
        Assert.Equal(LoopFileSource.Sidecar, reloaded.FileSource);
        Assert.True(reloaded.HasBeats);
        Assert.Equal(track.Warnings, reloaded.Warnings);
        Assert.Equal(track.FileLoops, reloaded.FileLoops);
        Assert.Equal([edited], reloaded.DatabaseLoops);
        Assert.Equal(track.Stamp, _folder.Store.GetFileStamps()[_id]);
        Assert.Null(_folder.Store.Get(Guid.NewGuid()));
    }

    [Fact]
    public void RecordsWhoEditedALoopAndWhen()
    {
        _folder.Store.SaveFileData([Track(_id)]);
        _folder.Store.SaveDatabaseLoop(_id, Loop("mine"), Guid.NewGuid());
        _folder.Store.SaveDatabaseLoop(_id, Loop("mine"), _user);
        _folder.Store.SaveDatabaseLoop(_id, Loop("by-api-key"), Guid.Empty);

        Assert.Equal(_user.ToString("N"), Query("SELECT edited_by FROM database_loops WHERE loop_id = 'mine'"));
        Assert.Equal(DBNull.Value, Query("SELECT edited_by FROM database_loops WHERE loop_id = 'by-api-key'"));
        var date = DateTime.Parse((string)Query("SELECT edited_at FROM database_loops WHERE loop_id = 'mine'")!, null, System.Globalization.DateTimeStyles.RoundtripKind);
        Assert.InRange(DateTime.UtcNow - date, TimeSpan.Zero, TimeSpan.FromMinutes(1));
    }

    [Fact]
    public void SavingFileDataKeepsDatabaseLoops()
    {
        _folder.Store.SaveFileData([Track(_id)]);
        _folder.Store.SaveDatabaseLoop(_id, Loop("mine"), _user);

        _folder.Store.SaveFileData([Track(_id) with { FileLoops = [Loop("file")], DatabaseLoops = [Loop("ignored")] }]);

        var track = _folder.Store.Get(_id)!;
        Assert.Equal("file", Assert.Single(track.FileLoops).Id);
        Assert.Equal("mine", Assert.Single(track.DatabaseLoops).Id);
    }

    [Fact]
    public void OnlyOneDatabaseLoopIsDefaultPerTrack()
    {
        var other = Guid.NewGuid();
        _folder.Store.SaveFileData([Track(_id), Track(other, "/music/other.flac")]);
        _folder.Store.SaveDatabaseLoop(other, Loop("a") with { IsDefault = true }, _user);
        _folder.Store.SaveDatabaseLoop(_id, Loop("a") with { IsDefault = true }, _user);

        var track = _folder.Store.SaveDatabaseLoop(_id, Loop("b") with { IsDefault = true }, _user);

        Assert.Equal("b", Assert.Single(track.DatabaseLoops, l => l.IsDefault).Id);
        Assert.Equal("b", Assert.Single(track.GetEffectiveLoops(), l => l.IsDefault).Id);
        Assert.True(Assert.Single(_folder.Store.Get(other)!.DatabaseLoops).IsDefault);
    }

    [Fact]
    public void ReattachingPrefersTheEntryWithDatabaseLoops()
    {
        // The same path was indexed under two ids; only the second one has a loop made in Jellyfin.
        var withLoop = Guid.NewGuid();
        _folder.Store.SaveFileData([Track(Guid.NewGuid(), "/music/old name.flac"), Track(withLoop)]);
        _folder.Store.SaveFileData([Track(_folder.Store.GetFileStamps().Keys.Single(k => k != withLoop))]);
        _folder.Store.SaveDatabaseLoop(withLoop, Loop("mine"), _user);

        _folder.Store.SaveFileData([Track(_id)]);

        Assert.Equal("mine", Assert.Single(_folder.Store.Get(_id)!.DatabaseLoops).Id);
        Assert.Null(_folder.Store.Get(withLoop));
    }

    [Fact]
    public void DatabaseLoopsFollowTheSampleRateOfTheFile()
    {
        _folder.Store.SaveFileData([Track(_id)]);
        _folder.Store.SaveDatabaseLoop(_id, Loop("mine") with { Start = 4800, End = 48000 }, _user);

        // The file was replaced by one at another sample rate.
        _folder.Store.SaveFileData([Track(_id, rate: 44100)]);

        var loop = Assert.Single(_folder.Store.Get(_id)!.DatabaseLoops);
        Assert.Equal(4410, loop.Start);
        Assert.Equal(44100, loop.End);
    }

    [Fact]
    public async Task ConcurrentEditsAndIndexingLoseNothing()
    {
        const int Edits = 200;
        _folder.Store.SaveFileData([Track(_id)]);

        var indexing = Task.Run(() =>
        {
            for (var i = 0; i < 100; i++)
            {
                _folder.Store.SaveFileData([Track(_id) with { TotalSamples = i }, Track(Guid.NewGuid(), "/music/" + i)]);
            }
        });
        var editing = Task.Run(() => Parallel.For(0, Edits, i => _folder.Store.SaveDatabaseLoop(_id, Loop("loop-" + i) with { IsDefault = true }, _user)));
        var removing = Task.Run(() =>
        {
            _folder.Store.SaveDatabaseLoop(_id, Loop("removed"), _user);
            Assert.True(_folder.Store.RemoveDatabaseLoop(_id, "removed"));
        });
        await Task.WhenAll(indexing, editing, removing);

        var track = _folder.Restart().Get(_id)!;
        Assert.Equal(Edits, track.DatabaseLoops.Count);
        Assert.Single(track.DatabaseLoops, l => l.IsDefault);
        Assert.Equal(99, track.TotalSamples);
        Assert.Equal(101, _folder.Store.GetFileStamps().Count);
    }

    [Fact]
    public void FileThatIsNotADatabaseIsSetAside()
    {
        File.WriteAllText(_folder.DatabasePath, "this is not a database, but it could be precious");

        Assert.Empty(_folder.Store.GetFileStamps());
        _folder.Store.SaveFileData([Track(_id)]);

        var backup = Assert.Single(Directory.GetFiles(_folder.Path, "musicextender.db.corrupt-*"));
        Assert.Equal("this is not a database, but it could be precious", File.ReadAllText(backup));
        Assert.NotNull(_folder.Restart().Get(_id));
    }

    [Fact]
    public void DamagedDatabaseIsSetAside()
    {
        _folder.Store.SaveFileData(Enumerable.Range(0, 500).Select(i => Track(Guid.NewGuid(), "/music/" + i)).ToList());
        _folder.Store.Dispose();
        var bytes = File.ReadAllBytes(_folder.DatabasePath);
        Array.Fill(bytes, (byte)0xAA, 8192, bytes.Length - 8192); // the header is intact, not the content
        File.WriteAllBytes(_folder.DatabasePath, bytes);

        Assert.Empty(_folder.Restart().GetFileStamps());

        var backup = Assert.Single(Directory.GetFiles(_folder.Path, "musicextender.db.corrupt-*"));
        Assert.Equal(bytes, File.ReadAllBytes(backup));
    }

    [Theory]
    [InlineData("tracks")]
    [InlineData("tracks_path")]
    [InlineData("sqlite_autoindex_database_loops_1")]
    public void DamagedDatabase_LoopsCreatedInJellyfinAreRecovered(string damagedPart)
    {
        var ids = Enumerable.Range(0, 1000).Select(_ => Guid.NewGuid()).ToList();
        _folder.Store.SaveFileData(ids.Select((id, i) => Track(id, "/music/" + i)).ToList());
        var edited = ids.Take(300).ToList();
        var mine = Loop("mine") with { Name = "Mine", XfadeMs = 5, IsDefault = true, Origin = LoopOrigin.Database };
        var rejected = Loop("rejected") with { Status = LoopStatus.Rejected, Source = LoopSource.Auto, Score = 0.9, Origin = LoopOrigin.Database };
        foreach (var id in edited)
        {
            _folder.Store.SaveDatabaseLoop(id, rejected, _user);
            _folder.Store.SaveDatabaseLoop(id, mine, _user);
        }

        var damaged = DamagePage(damagedPart);

        var store = _folder.Restart();

        Assert.All(edited, id => Assert.Equal([rejected, mine], store.Get(id)!.DatabaseLoops));
        Assert.All(store.GetFileStamps().Values, s => Assert.NotEqual(LoopFileReader.Revision, s.ReaderRevision)); // files are read again
        Assert.Equal(600L, Query($"SELECT count(*) FROM database_loops WHERE edited_by = '{_user:N}' AND edited_at IS NOT NULL"));
        var backup = Assert.Single(Directory.GetFiles(_folder.Path, "musicextender.db.corrupt-*"));
        Assert.Equal(damaged, File.ReadAllBytes(backup));

        // The paths are known unless they were in the damaged part, and come back with the next indexing.
        Assert.Equal(damagedPart == "tracks" ? string.Empty : "/music/0", store.Get(ids[0])!.Stamp.Path);
        store.SaveFileData([Track(ids[0], "/music/0")]);
        Assert.Equal("/music/0", store.Get(ids[0])!.Stamp.Path);
        Assert.Equal(2, store.Get(ids[0])!.DatabaseLoops.Count);
    }

    [Fact]
    public void DamagedDatabase_LoopsBeforeTheDamageAreRecovered()
    {
        _folder.Store.SaveFileData([Track(_id)]);
        for (var i = 0; i < 1000; i++)
        {
            _folder.Store.SaveDatabaseLoop(_id, Loop("loop-" + i) with { Name = "name-" + i }, _user);
        }

        // Unlike their ids, the names are only in the table: this is the page of the last loops.
        _folder.Store.Dispose();
        var position = File.ReadAllBytes(_folder.DatabasePath).AsSpan().LastIndexOf("name-999"u8);
        DamagePage((position / (long)Query("PRAGMA page_size")!) + 1);

        var loops = _folder.Restart().Get(_id)!.DatabaseLoops;

        Assert.InRange(loops.Count, 900, 999);
        Assert.Equal(Enumerable.Range(0, loops.Count).Select(i => "loop-" + i), loops.Select(l => l.Id));
    }

    [Fact]
    public void DamagedDatabase_LoopsNotYetMovedToTheMainFileAreRecovered()
    {
        // As after a power cut: the last change is only in the write-ahead log.
        _folder.Store.SaveFileData(Enumerable.Range(0, 1000).Select(i => Track(Guid.NewGuid(), "/music/" + i)).Append(Track(_id)).ToList());
        Query("PRAGMA wal_checkpoint(TRUNCATE)");
        _folder.Store.SaveDatabaseLoop(_id, Loop("mine"), _user);
        using var other = new TestFolder();
        foreach (var suffix in (string[])["", "-wal"])
        {
            File.Copy(_folder.DatabasePath + suffix, other.DatabasePath + suffix);
        }

        var pageSize = (long)Query("PRAGMA page_size")!;
        var page = (long)Query("SELECT rootpage FROM sqlite_schema WHERE name = 'tracks_path'")!;
        using (var file = File.OpenWrite(other.DatabasePath))
        {
            file.Position = (page - 1) * pageSize;
            file.Write(new byte[pageSize]);
        }

        Assert.Equal("mine", Assert.Single(other.Store.Get(_id)!.DatabaseLoops).Id);
        Assert.NotEmpty(Directory.GetFiles(other.Path, "musicextender.db.corrupt-*"));
    }

    [Fact]
    public void DatabaseOfALaterVersionIsRefusedAndLeftUntouched()
    {
        _folder.Store.SaveFileData([Track(_id)]);
        _folder.Store.Dispose();
        Query("PRAGMA user_version = " + (SqliteLoopStore.SchemaVersion + 1));
        var bytes = File.ReadAllBytes(_folder.DatabasePath);
        File.WriteAllText(_folder.LegacyPath, LegacyJson());

        var store = _folder.Restart();

        var error = Assert.Throws<LoopStoreUnavailableException>(() => store.Get(_id));
        Assert.Contains("later version", error.Message, StringComparison.Ordinal);
        Assert.Throws<LoopStoreUnavailableException>(() => store.SaveDatabaseLoop(_id, Loop("mine"), _user));
        Assert.Throws<LoopStoreUnavailableException>(() => store.SaveFileData([Track(_id)]));
        store.Dispose();
        Assert.Equal(bytes, File.ReadAllBytes(_folder.DatabasePath));
        Assert.True(File.Exists(_folder.LegacyPath));
    }

    [Fact]
    public void FolderThatCannotBeUsedIsReportedThenTriedAgain()
    {
        var blocked = Path.Combine(_folder.Path, "blocked");
        File.WriteAllText(blocked, "a file where the folder should be");
        using var store = new SqliteLoopStore(blocked, Microsoft.Extensions.Logging.Abstractions.NullLogger<SqliteLoopStore>.Instance);
        Assert.Throws<LoopStoreUnavailableException>(store.GetFileStamps);

        File.Delete(blocked);

        Assert.Empty(store.GetFileStamps());
    }

    [Fact]
    public void LegacyFile_ItsDatabaseLoopsAreImportedAndTheFileRenamed()
    {
        File.WriteAllText(_folder.LegacyPath, LegacyJson());

        var track = _folder.Store.Get(_id)!;

        Assert.Equal("/music/x.flac", track.Stamp.Path);
        Assert.NotEqual(LoopFileReader.Revision, track.Stamp.ReaderRevision); // the file is read again
        Assert.Equal(2, track.DatabaseLoops.Count);
        Assert.Equal(
            new LoopPoint { Id = "mine", Name = "Mine", Start = 100, End = 200, XfadeMs = 5, IsDefault = true, Origin = LoopOrigin.Database },
            track.DatabaseLoops[0]);
        Assert.False(File.Exists(_folder.LegacyPath));
        Assert.Equal(LegacyJson(), File.ReadAllText(Assert.Single(Directory.GetFiles(_folder.Path, "loops.json.imported-*"))));
        Assert.Equal(2, _folder.Restart().Get(_id)!.DatabaseLoops.Count);
    }

    [Fact]
    public void LegacyFile_StoredLoopsAreKeptAndEntriesAreFoundByPath()
    {
        // The older plugin was installed again for a while, then the library got new item ids.
        var newId = Guid.NewGuid();
        _folder.Store.SaveFileData([Track(newId)]);
        _folder.Store.SaveDatabaseLoop(newId, Loop("mine") with { Start = 7, IsDefault = false }, _user);
        _folder.Store.SaveDatabaseLoop(newId, Loop("chosen") with { IsDefault = true }, _user);
        File.WriteAllText(_folder.LegacyPath, LegacyJson());

        var track = _folder.Restart().Get(newId)!;

        Assert.Equal(["mine", "chosen", "other"], track.DatabaseLoops.Select(l => l.Id));
        Assert.Equal(7, track.DatabaseLoops[0].Start);
        Assert.Equal("chosen", Assert.Single(track.DatabaseLoops, l => l.IsDefault).Id);
        Assert.Null(_folder.Store.Get(_id));
    }

    [Fact]
    public void LegacyFile_IsNotImportedTwiceIfItCouldNotBeRenamed()
    {
        File.WriteAllText(_folder.LegacyPath, LegacyJson());
        Assert.True(_folder.Store.RemoveDatabaseLoop(_id, "mine"));
        File.Move(Assert.Single(Directory.GetFiles(_folder.Path, "loops.json.imported-*")), _folder.LegacyPath);

        var track = _folder.Restart().Get(_id)!;

        Assert.Equal("other", Assert.Single(track.DatabaseLoops).Id);
        Assert.False(File.Exists(_folder.LegacyPath));
    }

    [Fact]
    public void LegacyFile_UnreadableOneIsSetAside()
    {
        File.WriteAllText(_folder.LegacyPath, "{ this is not json");

        Assert.Empty(_folder.Store.GetFileStamps());

        Assert.Equal("{ this is not json", File.ReadAllText(Assert.Single(Directory.GetFiles(_folder.Path, "loops.json.corrupt-*"))));
    }

    [Fact]
    public void LegacyFile_OfAnUnknownVersionIsLeftInPlace()
    {
        File.WriteAllText(_folder.LegacyPath, LegacyJson().Replace("\"Version\":1", "\"Version\":2", StringComparison.Ordinal));

        Assert.Empty(_folder.Store.GetFileStamps());

        Assert.True(File.Exists(_folder.LegacyPath));
    }

    private static LoopPoint Loop(string id) => new() { Id = id, Start = 100, End = 200 };

    private static TrackLoops Track(Guid id, string path = "/music/x.flac", int rate = 48000) => new()
    {
        ItemId = id,
        Stamp = new FileStamp(path, new DateTime(638_000_000_000_000_001, DateTimeKind.Utc), null, LoopFileReader.Revision, rate),
    };

    /// <summary>As written by the JSON store of the first versions.</summary>
    private string LegacyJson() => $$"""
        {"Version":1,"Tracks":[
        {"ItemId":"{{Guid.Empty}}","Path":"/music/file-loops-only.flac","FileLastWriteUtc":"2026-11-01T10:00:00.1234567Z","SidecarLastWriteUtc":null,"SampleRate":44100,"TotalSamples":132300,"FileSource":"LegacyTags","FileLoops":[{"Id":"loop-1","Name":null,"Start":1,"End":2,"XfadeMs":0,"Source":"Manual","Score":null,"IsDefault":true,"Origin":"File"}],"DatabaseLoops":[],"Warnings":[]},
        {"ItemId":"{{_id}}","Path":"/music/x.flac","FileLastWriteUtc":"2026-11-01T10:00:00Z","SidecarLastWriteUtc":"2026-11-01T10:00:00Z","SampleRate":48000,"TotalSamples":132300,"FileSource":"None","FileLoops":[],"DatabaseLoops":[{"Id":"mine","Name":"Mine","Start":100,"End":200,"XfadeMs":5,"Source":"Manual","Score":null,"IsDefault":true,"Origin":"Database"},{"Id":"other","Name":null,"Start":300,"End":400,"XfadeMs":0,"Source":"Manual","Score":null,"IsDefault":false,"Origin":"Database"}],"Warnings":["w"]}]}
        """;

    /// <summary>Closes the database and erases the first page of a table or an index.</summary>
    private byte[] DamagePage(string name)
    {
        _folder.Store.Dispose();
        return DamagePage((long)Query($"SELECT rootpage FROM sqlite_schema WHERE name = '{name}'")!);
    }

    private byte[] DamagePage(long page)
    {
        var pageSize = (int)(long)Query("PRAGMA page_size")!;
        var bytes = File.ReadAllBytes(_folder.DatabasePath);
        Array.Clear(bytes, (int)(page - 1) * pageSize, pageSize);
        File.WriteAllBytes(_folder.DatabasePath, bytes);
        return bytes;
    }

    private object? Query(string sql)
    {
        using var connection = new SqliteConnection($"Data Source={_folder.DatabasePath};Pooling=False");
        connection.Open();
        using var command = connection.CreateCommand();
        command.CommandText = sql;
        return command.ExecuteScalar();
    }
}
