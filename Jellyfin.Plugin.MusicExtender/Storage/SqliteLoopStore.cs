using System;
using System.Collections.Generic;
using System.Diagnostics.CodeAnalysis;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Threading;
using Jellyfin.Plugin.MusicExtender.Loops;
using Microsoft.Data.Sqlite;
using Microsoft.Extensions.Logging;

namespace Jellyfin.Plugin.MusicExtender.Storage;

/// <summary>
/// Loop store in the plugin's own SQLite file, separate from Jellyfin's database whose schema belongs to Jellyfin.
/// The file is opened on first use. A damaged one is set aside, after which the loops created in Jellyfin that can still
/// be read are copied from it. One written by a later version is left untouched and refused.
/// </summary>
public sealed class SqliteLoopStore : ILoopStore, IDisposable
{
    /// <summary>
    /// The name of the database file.
    /// </summary>
    public const string FileName = "musicextender.db";

    /// <summary>
    /// The name of the JSON file used before the database. It is imported once, then renamed.
    /// </summary>
    public const string LegacyFileName = "loops.json";

    /// <summary>
    /// The version of the tables, kept in the user_version field of the file.
    /// </summary>
    public const int SchemaVersion = 1;

    private const int LegacyFormatVersion = 1;

    // SQLite result codes: SQLITE_CORRUPT and SQLITE_NOTADB.
    private const int CorruptError = 11;
    private const int NotADatabaseError = 26;

    // tracks: what was read from the files, rebuilt whenever they change (their loops are stored as JSON, always
    // replaced as a whole). database_loops: what people created in Jellyfin, which exists nowhere else.
    // sample_rate is the one the positions were chosen for. The dates of files are in .NET ticks, to compare them exactly.
    private const string Schema = """
        CREATE TABLE tracks (
            item_id            TEXT NOT NULL PRIMARY KEY,
            path               TEXT NOT NULL,
            file_last_write    INTEGER NOT NULL DEFAULT 0,
            sidecar_last_write INTEGER,
            reader_revision    INTEGER NOT NULL DEFAULT 0,
            sample_rate        INTEGER NOT NULL DEFAULT 0,
            total_samples      INTEGER NOT NULL DEFAULT 0,
            file_source        TEXT NOT NULL DEFAULT 'None',
            file_loops         TEXT NOT NULL DEFAULT '[]',
            has_beats          INTEGER NOT NULL DEFAULT 0,
            warnings           TEXT NOT NULL DEFAULT '[]'
        );
        CREATE INDEX tracks_path ON tracks (path);
        CREATE TABLE database_loops (
            item_id      TEXT NOT NULL REFERENCES tracks (item_id) ON UPDATE CASCADE,
            loop_id      TEXT NOT NULL,
            name         TEXT,
            start_sample INTEGER NOT NULL,
            end_sample   INTEGER NOT NULL,
            sample_rate  INTEGER NOT NULL,
            xfade_ms     INTEGER NOT NULL,
            source       TEXT NOT NULL,
            score        REAL,
            status       TEXT NOT NULL,
            is_default   INTEGER NOT NULL,
            edited_by    TEXT,
            edited_at    TEXT,
            PRIMARY KEY (item_id, loop_id)
        );
        CREATE TABLE legacy_imports (file_stamp TEXT NOT NULL PRIMARY KEY);
        PRAGMA user_version = 1;
        """;

    // The columns read by ReadLoop.
    private const string LoopColumns = "loop_id, name, start_sample, end_sample, sample_rate, xfade_ms, source, score, status, is_default";

    private static readonly JsonSerializerOptions _jsonOptions = new()
    {
        Converters = { new JsonStringEnumConverter() },
    };

    private readonly string _path;
    private readonly string _legacyPath;
    private readonly string _connectionString;
    private readonly ILogger<SqliteLoopStore> _logger;
    private readonly Lock _openLock = new();
    private readonly Lock _writeLock = new();
    private volatile bool _ready;
    private string? _refusal;
    private string? _damagedCopy; // set aside, and its loops are not copied yet

    /// <summary>
    /// Initializes a new instance of the <see cref="SqliteLoopStore"/> class.
    /// </summary>
    /// <param name="folder">The data folder of the plugin.</param>
    /// <param name="logger">The logger.</param>
    public SqliteLoopStore(string folder, ILogger<SqliteLoopStore> logger)
    {
        _path = Path.Combine(folder, FileName);
        _legacyPath = Path.Combine(folder, LegacyFileName);
        _connectionString = new SqliteConnectionStringBuilder { DataSource = _path, ForeignKeys = true }.ToString();
        _logger = logger;
    }

    /// <inheritdoc />
    public TrackLoops? Get(Guid itemId)
    {
        using var connection = Open();
        using var transaction = connection.BeginTransaction(deferred: true);
        return ReadTrack(connection, itemId);
    }

    /// <inheritdoc />
    public IReadOnlyDictionary<Guid, FileStamp> GetFileStamps()
    {
        using var connection = Open();
        using var command = Command(
            connection,
            "SELECT item_id, path, file_last_write, sidecar_last_write, reader_revision, sample_rate FROM tracks");
        using var reader = command.ExecuteReader();
        var stamps = new Dictionary<Guid, FileStamp>();
        while (reader.Read())
        {
            stamps[Guid.Parse(reader.GetString(0))] = ReadStamp(reader, 1);
        }

        return stamps;
    }

    /// <inheritdoc />
    public void SaveFileData(IReadOnlyCollection<TrackLoops> tracks)
    {
        ArgumentNullException.ThrowIfNull(tracks);
        using var connection = Open();
        lock (_writeLock)
        {
            using var transaction = connection.BeginTransaction();

            // The commands are reused for every track, which spares SQLite from parsing them each time.
            using var reattach = Command(
                connection,
                """
                UPDATE tracks SET item_id = @item_id
                WHERE rowid = (
                    SELECT t.rowid FROM tracks t WHERE t.path = @path
                    ORDER BY EXISTS (SELECT 1 FROM database_loops d WHERE d.item_id = t.item_id) DESC, t.rowid
                    LIMIT 1)
                AND NOT EXISTS (SELECT 1 FROM tracks WHERE item_id = @item_id)
                """);
            using var save = Command(
                connection,
                """
                INSERT INTO tracks (item_id, path, file_last_write, sidecar_last_write, reader_revision,
                                    sample_rate, total_samples, file_source, file_loops, has_beats, warnings)
                VALUES (@item_id, @path, @file_last_write, @sidecar_last_write, @reader_revision,
                        @sample_rate, @total_samples, @file_source, @file_loops, @has_beats, @warnings)
                ON CONFLICT (item_id) DO UPDATE SET
                    path = excluded.path,
                    file_last_write = excluded.file_last_write,
                    sidecar_last_write = excluded.sidecar_last_write,
                    reader_revision = excluded.reader_revision,
                    sample_rate = excluded.sample_rate,
                    total_samples = excluded.total_samples,
                    file_source = excluded.file_source,
                    file_loops = excluded.file_loops,
                    has_beats = excluded.has_beats,
                    warnings = excluded.warnings
                """);

            foreach (var track in tracks)
            {
                SetParameters(reattach, ("@item_id", ToText(track.ItemId)), ("@path", track.Stamp.Path));
                if (reattach.ExecuteNonQuery() > 0)
                {
                    _logger.LogInformation("Loops of {Path} attached to its new item id {ItemId}", track.Stamp.Path, track.ItemId);
                }

                SetParameters(
                    save,
                    ("@item_id", ToText(track.ItemId)),
                    ("@path", track.Stamp.Path),
                    ("@file_last_write", track.Stamp.FileLastWriteUtc.Ticks),
                    ("@sidecar_last_write", track.Stamp.SidecarLastWriteUtc?.Ticks),
                    ("@reader_revision", track.Stamp.ReaderRevision),
                    ("@sample_rate", track.SampleRate),
                    ("@total_samples", track.TotalSamples),
                    ("@file_source", track.FileSource.ToString()),
                    ("@file_loops", JsonSerializer.Serialize(track.FileLoops, _jsonOptions)),
                    ("@has_beats", track.HasBeats),
                    ("@warnings", JsonSerializer.Serialize(track.Warnings, _jsonOptions)));
                save.ExecuteNonQuery();
            }

            transaction.Commit();
        }
    }

    /// <inheritdoc />
    public TrackLoops SaveDatabaseLoop(Guid itemId, LoopPoint loop, Guid userId)
    {
        ArgumentNullException.ThrowIfNull(loop);
        using var connection = Open();
        lock (_writeLock)
        {
            using var transaction = connection.BeginTransaction();
            if (loop.IsDefault)
            {
                using var clearDefault = Command(
                    connection,
                    "UPDATE database_loops SET is_default = 0 WHERE item_id = @item_id",
                    ("@item_id", ToText(itemId)));
                clearDefault.ExecuteNonQuery();
            }

            using var save = Command(
                connection,
                """
                INSERT INTO database_loops (item_id, loop_id, name, start_sample, end_sample, sample_rate, xfade_ms,
                                            source, score, status, is_default, edited_by, edited_at)
                VALUES (@item_id, @loop_id, @name, @start_sample, @end_sample,
                        (SELECT sample_rate FROM tracks WHERE item_id = @item_id), @xfade_ms,
                        @source, @score, @status, @is_default, @edited_by, @edited_at)
                ON CONFLICT (item_id, loop_id) DO UPDATE SET
                    name = excluded.name,
                    start_sample = excluded.start_sample,
                    end_sample = excluded.end_sample,
                    sample_rate = excluded.sample_rate,
                    xfade_ms = excluded.xfade_ms,
                    source = excluded.source,
                    score = excluded.score,
                    status = excluded.status,
                    is_default = excluded.is_default,
                    edited_by = excluded.edited_by,
                    edited_at = excluded.edited_at
                """,
                ("@edited_by", userId == Guid.Empty ? null : ToText(userId)), // no user behind an API key
                ("@edited_at", DateTime.UtcNow.ToString("O", CultureInfo.InvariantCulture)));
            SetLoopParameters(save, itemId, loop);
            save.ExecuteNonQuery();

            var track = ReadTrack(connection, itemId)!;
            transaction.Commit();
            return track;
        }
    }

    /// <inheritdoc />
    public bool RemoveDatabaseLoop(Guid itemId, string loopId)
    {
        using var connection = Open();
        lock (_writeLock)
        {
            using var command = Command(
                connection,
                "DELETE FROM database_loops WHERE item_id = @item_id AND loop_id = @loop_id",
                ("@item_id", ToText(itemId)),
                ("@loop_id", loopId));
            return command.ExecuteNonQuery() > 0;
        }
    }

    /// <summary>
    /// Closes the database file.
    /// </summary>
    public void Dispose()
    {
        using var connection = new SqliteConnection(_connectionString);
        SqliteConnection.ClearPool(connection);
    }

    private SqliteConnection Open()
    {
        if (!_ready)
        {
            lock (_openLock)
            {
                if (!_ready)
                {
                    Prepare();
                    _ready = true;
                }
            }
        }

        return Connect();
    }

    private SqliteConnection Connect()
    {
        // Connections are pooled by the library: opening one is cheap.
        var connection = new SqliteConnection(_connectionString);
        try
        {
            connection.Open();
            return connection;
        }
        catch
        {
            connection.Dispose();
            throw;
        }
    }

    /// <summary>
    /// Checks the file, creates the tables if needed and imports the former JSON file.
    /// </summary>
    private void Prepare()
    {
        if (_refusal is not null)
        {
            throw new LoopStoreUnavailableException(_refusal);
        }

        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(_path)!);
            try
            {
                CheckAndCreate();
            }
            catch (SqliteException ex) when (ex.SqliteErrorCode is CorruptError or NotADatabaseError)
            {
                _damagedCopy = SetAside(ex);
                CheckAndCreate();
            }

            if (_damagedCopy is not null)
            {
                RecoverLoops(_damagedCopy);
                _damagedCopy = null;
            }
        }
        catch (Exception ex) when (ex is SqliteException or IOException or UnauthorizedAccessException)
        {
            // Maybe temporary (full disk, permissions…): tried again at the next call.
            _logger.LogError(ex, "Cannot open the loop database {Path}", _path);
            throw new LoopStoreUnavailableException("The loop database cannot be opened: " + ex.Message, ex);
        }

        ImportLegacyFile();
    }

    private void CheckAndCreate()
    {
        using var connection = Connect();
        using var getVersion = Command(connection, "PRAGMA user_version");
        var version = Convert.ToInt32(getVersion.ExecuteScalar(), CultureInfo.InvariantCulture);
        if (version > SchemaVersion)
        {
            _refusal = string.Format(
                CultureInfo.InvariantCulture,
                "The loop database was written by a later version of Music Extender (schema {0}, this version supports {1}). Update the plugin.",
                version,
                SchemaVersion);
            _logger.LogError("{Reason} Nothing was changed in {Path}", _refusal, _path);
            throw new LoopStoreUnavailableException(_refusal);
        }

        using var check = Command(connection, "PRAGMA quick_check(1)");
        var result = check.ExecuteScalar() as string;
        if (!string.Equals(result, "ok", StringComparison.OrdinalIgnoreCase))
        {
            throw new SqliteException(result, CorruptError);
        }

        // Reading stays possible while the indexing task writes.
        using var setJournalMode = Command(connection, "PRAGMA journal_mode = WAL");
        setJournalMode.ExecuteNonQuery();

        if (version == 0)
        {
            using var transaction = connection.BeginTransaction();
            using var create = Command(connection, Schema);
            create.ExecuteNonQuery();
            transaction.Commit();
        }
    }

    private string SetAside(SqliteException error)
    {
        using (var connection = new SqliteConnection(_connectionString))
        {
            SqliteConnection.ClearPool(connection);
        }

        var backup = _path + ".corrupt-" + Timestamp();
        foreach (var suffix in (string[])["-wal", "-shm", string.Empty])
        {
            if (File.Exists(_path + suffix))
            {
                File.Move(_path + suffix, backup + suffix);
            }
        }

        _logger.LogError(
            error,
            "The loop database {Path} is damaged. It was kept as {Backup} and a new one is started",
            _path,
            backup);
        return backup;
    }

    /// <summary>
    /// Copies the loops created in Jellyfin from a damaged database, up to the first one that cannot be read.
    /// The rest of it came from the media files, which are read again.
    /// </summary>
    private void RecoverLoops(string damagedPath)
    {
        var loops = new List<StoredLoop>();
        Exception? damage = null;

        // SQLite creates these files even to read, and leaves them there.
        var temporaryFiles = new[] { damagedPath + "-wal", damagedPath + "-shm" }.Where(f => !File.Exists(f)).ToList();
        var connectionString = new SqliteConnectionStringBuilder { DataSource = damagedPath, Mode = SqliteOpenMode.ReadOnly, Pooling = false };
        using (var damaged = new SqliteConnection(connectionString.ToString()))
        {
            try
            {
                damaged.Open();

                // The damage may be in an index: only the tables are read.
                using var command = Command(
                    damaged,
                    $"SELECT {LoopColumns}, item_id, edited_by, edited_at FROM database_loops NOT INDEXED ORDER BY rowid");
                using var reader = command.ExecuteReader();
                while (reader.Read())
                {
                    try
                    {
                        loops.Add(new StoredLoop(
                            Guid.Parse(reader.GetString(10)),
                            string.Empty,
                            reader.GetInt32(4),
                            ReadLoop(reader),
                            reader.IsDBNull(11) ? null : reader.GetString(11),
                            reader.IsDBNull(12) ? null : reader.GetString(12)));
                    }
                    catch (Exception ex) when (ex is FormatException or ArgumentException or InvalidCastException or InvalidOperationException)
                    {
                        damage = ex; // this row makes no sense, the next ones may
                    }
                }
            }
            catch (SqliteException ex)
            {
                damage = ex;
            }

            var paths = ReadPaths(damaged);
            loops = loops.ConvertAll(l => l with { Path = paths.GetValueOrDefault(l.ItemId, string.Empty) });
        }

        temporaryFiles.ForEach(File.Delete);

        using (var connection = Connect())
        {
            lock (_writeLock)
            {
                using var transaction = connection.BeginTransaction();
                AddLoops(connection, loops);
                transaction.Commit();
            }
        }

        if (damage is null)
        {
            _logger.LogWarning("All the loops created in Jellyfin were recovered from {Backup}: {Count}", damagedPath, loops.Count);
        }
        else
        {
            _logger.LogError(damage, "Only {Count} loops created in Jellyfin could be recovered from {Backup}", loops.Count, damagedPath);
        }
    }

    /// <summary>
    /// Reads the paths of the tracks of a damaged database, up to the first one that cannot be read. They are only needed
    /// to find a track again if its item id changes; otherwise its path is stored again when its file is read.
    /// </summary>
    private static Dictionary<Guid, string> ReadPaths(SqliteConnection damaged)
    {
        var paths = new Dictionary<Guid, string>();
        try
        {
            using var command = Command(damaged, "SELECT item_id, path FROM tracks NOT INDEXED");
            using var reader = command.ExecuteReader();
            while (reader.Read())
            {
                if (!reader.IsDBNull(0) && !reader.IsDBNull(1) && Guid.TryParse(reader.GetString(0), out var itemId))
                {
                    paths[itemId] = reader.GetString(1);
                }
            }
        }
        catch (Exception ex) when (ex is SqliteException or InvalidOperationException)
        {
            // Not opened, or damaged there.
        }

        return paths;
    }

    /// <summary>
    /// Imports the loops created in Jellyfin from the JSON file used before the database, then renames it.
    /// The rest of that file came from the media files, which are read again.
    /// </summary>
    private void ImportLegacyFile()
    {
        try
        {
            var file = new FileInfo(_legacyPath);
            if (!file.Exists)
            {
                return;
            }

            LegacyDocument? document;
            try
            {
                document = JsonSerializer.Deserialize<LegacyDocument>(File.ReadAllText(_legacyPath), _jsonOptions);
            }
            catch (JsonException ex)
            {
                var backup = _legacyPath + ".corrupt-" + Timestamp();
                File.Move(_legacyPath, backup);
                _logger.LogError(ex, "Unreadable loop file {Path}: nothing was imported, it was kept as {Backup}", _legacyPath, backup);
                return;
            }

            if (document?.Version > LegacyFormatVersion)
            {
                _logger.LogError("The loop file {Path} has the unknown version {Version}: it was not imported", _legacyPath, document.Version);
                return;
            }

            // If the file could not be renamed last time, do not bring back loops deleted since.
            var stamp = string.Format(CultureInfo.InvariantCulture, "{0}:{1}", file.LastWriteTimeUtc.Ticks, file.Length);
            var loops = document?.Tracks?
                .SelectMany(t => (t.DatabaseLoops ?? []).Select(l => new StoredLoop(t.ItemId, t.Path, t.SampleRate, l, null, null)))
                .ToList() ?? [];
            if (Import(loops, stamp) is { } imported)
            {
                _logger.LogInformation(
                    "Imported {Imported} of the {Total} loops created in Jellyfin found in {Path}",
                    imported,
                    loops.Count,
                    _legacyPath);
            }

            File.Move(_legacyPath, _legacyPath + ".imported-" + Timestamp());
        }
        catch (Exception ex) when (ex is SqliteException or IOException or UnauthorizedAccessException)
        {
            _logger.LogError(ex, "Could not finish importing the loop file {Path}; tried again at the next start", _legacyPath);
        }
    }

    /// <summary>
    /// Imports the loops of the former JSON file.
    /// </summary>
    /// <returns>The number of loops added, or <c>null</c> if this file was already imported.</returns>
    private int? Import(List<StoredLoop> loops, string stamp)
    {
        using var connection = Connect();
        lock (_writeLock)
        {
            using var transaction = connection.BeginTransaction();
            using var remember = Command(
                connection,
                "INSERT INTO legacy_imports (file_stamp) VALUES (@stamp) ON CONFLICT DO NOTHING",
                ("@stamp", stamp));
            if (remember.ExecuteNonQuery() == 0)
            {
                return null;
            }

            var added = AddLoops(connection, loops);
            transaction.Commit();
            return added;
        }
    }

    /// <summary>
    /// Adds loops to those already stored, which are kept if they have the same id. A track that is not known yet
    /// is added without what its file contains, so that the file is read again.
    /// </summary>
    /// <returns>The number of loops added.</returns>
    private static int AddLoops(SqliteConnection connection, List<StoredLoop> loops)
    {
        using var findTrack = Command(
            connection,
            """
            SELECT item_id FROM tracks WHERE item_id = @item_id OR (path = @path AND path <> '')
            ORDER BY item_id = @item_id DESC LIMIT 1
            """);
        using var addTrack = Command(
            connection,
            "INSERT INTO tracks (item_id, path, sample_rate) VALUES (@item_id, @path, @sample_rate)");
        using var addLoop = Command(
            connection,
            """
            INSERT INTO database_loops (item_id, loop_id, name, start_sample, end_sample, sample_rate, xfade_ms,
                                        source, score, status, is_default, edited_by, edited_at)
            VALUES (@item_id, @loop_id, @name, @start_sample, @end_sample, @sample_rate, @xfade_ms,
                    @source, @score, @status,
                    @is_default AND NOT EXISTS (SELECT 1 FROM database_loops WHERE item_id = @item_id AND is_default),
                    @edited_by, @edited_at)
            ON CONFLICT DO NOTHING
            """);

        var added = 0;
        foreach (var stored in loops)
        {
            SetParameters(findTrack, ("@item_id", ToText(stored.ItemId)), ("@path", stored.Path));
            var itemId = stored.ItemId;
            if (findTrack.ExecuteScalar() is string known)
            {
                itemId = Guid.Parse(known);
            }
            else
            {
                SetParameters(addTrack, ("@item_id", ToText(itemId)), ("@path", stored.Path), ("@sample_rate", stored.SampleRate));
                addTrack.ExecuteNonQuery();
            }

            SetLoopParameters(addLoop, itemId, stored.Loop);
            SetParameters(addLoop, ("@sample_rate", stored.SampleRate), ("@edited_by", stored.EditedBy), ("@edited_at", stored.EditedAt));
            added += addLoop.ExecuteNonQuery();
        }

        return added;
    }

    private static TrackLoops? ReadTrack(SqliteConnection connection, Guid itemId)
    {
        TrackLoops track;
        using (var command = Command(
            connection,
            """
            SELECT path, file_last_write, sidecar_last_write, reader_revision, sample_rate,
                   total_samples, file_source, file_loops, has_beats, warnings
            FROM tracks WHERE item_id = @item_id
            """,
            ("@item_id", ToText(itemId))))
        using (var reader = command.ExecuteReader())
        {
            if (!reader.Read())
            {
                return null;
            }

            track = new TrackLoops
            {
                ItemId = itemId,
                Stamp = ReadStamp(reader, 0),
                TotalSamples = reader.GetInt64(5),
                FileSource = Enum.Parse<LoopFileSource>(reader.GetString(6)),
                FileLoops = JsonSerializer.Deserialize<List<LoopPoint>>(reader.GetString(7), _jsonOptions) ?? [],
                HasBeats = reader.GetBoolean(8),
                Warnings = JsonSerializer.Deserialize<List<string>>(reader.GetString(9), _jsonOptions) ?? [],
            };
        }

        using var loopCommand = Command(
            connection,
            $"SELECT {LoopColumns} FROM database_loops WHERE item_id = @item_id ORDER BY rowid",
            ("@item_id", ToText(itemId)));
        using var loopReader = loopCommand.ExecuteReader();
        var loops = new List<LoopPoint>();
        while (loopReader.Read())
        {
            loops.Add(ReadLoop(loopReader).Rescale(loopReader.GetInt32(4), track.SampleRate));
        }

        return track with { DatabaseLoops = loops };
    }

    private static LoopPoint ReadLoop(SqliteDataReader reader)
        => new()
        {
            Id = reader.GetString(0),
            Name = reader.IsDBNull(1) ? null : reader.GetString(1),
            Start = reader.GetInt64(2),
            End = reader.GetInt64(3),
            XfadeMs = reader.GetInt32(5),
            Source = Enum.Parse<LoopSource>(reader.GetString(6)),
            Score = reader.IsDBNull(7) ? null : reader.GetDouble(7),
            Status = Enum.Parse<LoopStatus>(reader.GetString(8)),
            IsDefault = reader.GetBoolean(9),
            Origin = LoopOrigin.Database,
        };

    private static FileStamp ReadStamp(SqliteDataReader reader, int firstColumn)
        => new(
            reader.GetString(firstColumn),
            new DateTime(reader.GetInt64(firstColumn + 1), DateTimeKind.Utc),
            reader.IsDBNull(firstColumn + 2) ? null : new DateTime(reader.GetInt64(firstColumn + 2), DateTimeKind.Utc),
            reader.GetInt32(firstColumn + 3),
            reader.GetInt32(firstColumn + 4));

    [SuppressMessage("Security", "CA2100:Review SQL queries for security vulnerabilities", Justification = "Every caller passes a constant.")]
    private static SqliteCommand Command(
        SqliteConnection connection,
        [ConstantExpected] string sql,
        params ReadOnlySpan<(string Name, object? Value)> parameters)
    {
        var command = connection.CreateCommand();
        command.CommandText = sql;
        SetParameters(command, parameters);
        return command;
    }

    private static void SetParameters(SqliteCommand command, params ReadOnlySpan<(string Name, object? Value)> parameters)
    {
        foreach (var (name, value) in parameters)
        {
            if (command.Parameters.Contains(name))
            {
                command.Parameters[name].Value = value ?? DBNull.Value;
            }
            else
            {
                command.Parameters.AddWithValue(name, value ?? DBNull.Value);
            }
        }
    }

    private static void SetLoopParameters(SqliteCommand command, Guid itemId, LoopPoint loop)
        => SetParameters(
            command,
            ("@item_id", ToText(itemId)),
            ("@loop_id", loop.Id),
            ("@name", loop.Name),
            ("@start_sample", loop.Start),
            ("@end_sample", loop.End),
            ("@xfade_ms", loop.XfadeMs),
            ("@source", loop.Source.ToString()),
            ("@score", loop.Score),
            ("@status", loop.Status.ToString()),
            ("@is_default", loop.IsDefault));

    private static string ToText(Guid id) => id.ToString("N", CultureInfo.InvariantCulture);

    private static string Timestamp() => DateTime.UtcNow.ToString("yyyyMMdd-HHmmssfff", CultureInfo.InvariantCulture);

    /// <summary>
    /// A loop created in Jellyfin that comes from elsewhere than the database in use.
    /// </summary>
    private sealed record StoredLoop(Guid ItemId, string Path, int SampleRate, LoopPoint Loop, string? EditedBy, string? EditedAt);

    private sealed class LegacyDocument
    {
        public int Version { get; set; }

        public List<LegacyTrack>? Tracks { get; set; }
    }

    private sealed class LegacyTrack
    {
        public Guid ItemId { get; set; }

        public string Path { get; set; } = string.Empty;

        public int SampleRate { get; set; }

        public List<LoopPoint>? DatabaseLoops { get; set; }
    }
}
