using System;
using System.IO;
using Jellyfin.Plugin.MusicExtender.Storage;
using Microsoft.Extensions.Logging.Abstractions;

namespace Jellyfin.Plugin.MusicExtender.Tests;

/// <summary>
/// A temporary folder with a store and copies of the fixtures, removed at the end of a test.
/// </summary>
public sealed class TestFolder : IDisposable
{
    private SqliteLoopStore? _store;

    public TestFolder() => Directory.CreateDirectory(Path);

    public string Path { get; } = System.IO.Path.Combine(System.IO.Path.GetTempPath(), "musicextender-tests-" + Guid.NewGuid().ToString("N"));

    public string DatabasePath => System.IO.Path.Combine(Path, SqliteLoopStore.FileName);

    public string LegacyPath => System.IO.Path.Combine(Path, SqliteLoopStore.LegacyFileName);

    public SqliteLoopStore Store => _store ??= NewStore();

    public static string Fixture(string name) => System.IO.Path.Combine(AppContext.BaseDirectory, "Fixtures", name);

    /// <summary>Closes the store and opens it again, as a restart of Jellyfin does.</summary>
    public SqliteLoopStore Restart()
    {
        _store?.Dispose();
        return _store = NewStore();
    }

    public LoopIndexer NewIndexer() => new(Stubs.LibraryManager(), Store, NullLogger<LoopIndexer>.Instance);

    public string CopyFixture(string name)
    {
        var path = System.IO.Path.Combine(Path, name);
        File.Copy(Fixture(name), path);
        return path;
    }

    public void Dispose()
    {
        _store?.Dispose();
        Directory.Delete(Path, recursive: true);
    }

    private SqliteLoopStore NewStore() => new(Path, NullLogger<SqliteLoopStore>.Instance);
}
