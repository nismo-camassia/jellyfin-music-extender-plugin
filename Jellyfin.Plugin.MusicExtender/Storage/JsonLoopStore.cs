using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Threading;
using Jellyfin.Plugin.MusicExtender.Loops;
using Microsoft.Extensions.Logging;

namespace Jellyfin.Plugin.MusicExtender.Storage;

/// <summary>
/// Loop store kept in memory and persisted as one JSON file in the plugin data folder.
/// Simple and dependency-free; good enough for libraries of tens of thousands of tracks.
/// Can be replaced by a SQLite implementation of <see cref="ILoopStore"/> later.
/// </summary>
public sealed class JsonLoopStore : ILoopStore
{
    private const int FormatVersion = 1;

    private static readonly JsonSerializerOptions _jsonOptions = new()
    {
        WriteIndented = false,
        Converters = { new JsonStringEnumConverter() },
    };

    private readonly string _filePath;
    private readonly ILogger<JsonLoopStore> _logger;
    private readonly Lock _lock = new();
    private readonly Dictionary<Guid, TrackLoops> _tracks;
    private bool _dirty;

    /// <summary>
    /// Initializes a new instance of the <see cref="JsonLoopStore"/> class.
    /// </summary>
    /// <param name="filePath">The path of the JSON file.</param>
    /// <param name="logger">The logger.</param>
    public JsonLoopStore(string filePath, ILogger<JsonLoopStore> logger)
    {
        _filePath = filePath;
        _logger = logger;
        _tracks = Load();
    }

    /// <inheritdoc />
    public TrackLoops? Get(Guid itemId)
    {
        lock (_lock)
        {
            return _tracks.GetValueOrDefault(itemId);
        }
    }

    /// <inheritdoc />
    public TrackLoops? FindByPath(string path)
    {
        lock (_lock)
        {
            return _tracks.Values.FirstOrDefault(t => string.Equals(t.Path, path, StringComparison.Ordinal));
        }
    }

    /// <inheritdoc />
    public void Upsert(TrackLoops track)
    {
        ArgumentNullException.ThrowIfNull(track);
        lock (_lock)
        {
            _tracks[track.ItemId] = track;
            _dirty = true;
        }
    }

    /// <inheritdoc />
    public void Remove(Guid itemId)
    {
        lock (_lock)
        {
            _dirty |= _tracks.Remove(itemId);
        }
    }

    /// <inheritdoc />
    public IReadOnlyList<TrackLoops> GetAll()
    {
        lock (_lock)
        {
            return _tracks.Values.ToList();
        }
    }

    /// <inheritdoc />
    public void Save()
    {
        lock (_lock)
        {
            if (!_dirty)
            {
                return;
            }

            var directory = Path.GetDirectoryName(_filePath);
            if (!string.IsNullOrEmpty(directory))
            {
                Directory.CreateDirectory(directory);
            }

            // Write to a temporary file then replace, so a crash never leaves a half-written store.
            var tempPath = _filePath + ".tmp";
            var document = new StoreDocument { Version = FormatVersion, Tracks = _tracks.Values.ToList() };
            File.WriteAllText(tempPath, JsonSerializer.Serialize(document, _jsonOptions));
            File.Move(tempPath, _filePath, overwrite: true);
            _dirty = false;
        }
    }

    private Dictionary<Guid, TrackLoops> Load()
    {
        if (!File.Exists(_filePath))
        {
            return [];
        }

        try
        {
            var document = JsonSerializer.Deserialize<StoreDocument>(File.ReadAllText(_filePath), _jsonOptions);
            return document?.Tracks?.ToDictionary(t => t.ItemId) ?? [];
        }
        catch (JsonException ex)
        {
            // Keep the unreadable file for investigation instead of overwriting it.
            var backup = _filePath + ".corrupt-" + DateTime.UtcNow.Ticks;
            File.Copy(_filePath, backup, overwrite: true);
            _logger.LogError(ex, "Unreadable loop store {Path}; copied to {Backup} and starting empty", _filePath, backup);
            return [];
        }
    }

    private sealed class StoreDocument
    {
        public int Version { get; set; }

        public List<TrackLoops>? Tracks { get; set; }
    }
}
