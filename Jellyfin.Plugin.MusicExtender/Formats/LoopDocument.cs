using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Serialization;
using Jellyfin.Plugin.MusicExtender.Loops;

namespace Jellyfin.Plugin.MusicExtender.Formats;

/// <summary>
/// The JSON loop document stored in the LOOPS tag and in sidecar files (docs/loop-format.md).
/// </summary>
public static class LoopDocument
{
    /// <summary>
    /// The highest document version this plugin understands.
    /// </summary>
    public const int CurrentVersion = 1;

    private static readonly JsonSerializerOptions _options = new()
    {
        PropertyNameCaseInsensitive = true,
        ReadCommentHandling = JsonCommentHandling.Skip,
        AllowTrailingCommas = true,
    };

    /// <summary>
    /// Parses a loop document and converts its positions to the sample rate of the file.
    /// </summary>
    /// <param name="json">The JSON text.</param>
    /// <param name="fileSampleRate">The sample rate of the decoded file.</param>
    /// <param name="warnings">Receives the problems found.</param>
    /// <returns>The content, or <c>null</c> if the document is unusable.</returns>
    public static LoopDocumentContent? Parse(string json, int fileSampleRate, ICollection<string> warnings)
    {
        ArgumentNullException.ThrowIfNull(warnings);

        LoopDocumentDto? doc;
        try
        {
            doc = JsonSerializer.Deserialize<LoopDocumentDto>(json, _options);
        }
        catch (JsonException ex)
        {
            warnings.Add("Invalid loop JSON: " + ex.Message);
            return null;
        }

        if (doc is null)
        {
            warnings.Add("Empty loop JSON document.");
            return null;
        }

        if (doc.Version > CurrentVersion)
        {
            warnings.Add(string.Format(CultureInfo.InvariantCulture, "Unsupported loop document version {0}.", doc.Version));
            return null;
        }

        // Positions computed for another sample rate (converted file): rescale them.
        var documentRate = doc.SampleRate is > 0 ? doc.SampleRate.Value : fileSampleRate;
        if (documentRate != fileSampleRate && fileSampleRate > 0)
        {
            warnings.Add(string.Format(
                CultureInfo.InvariantCulture,
                "Loop positions were written for {0} Hz but the file is {1} Hz; positions rescaled.",
                documentRate,
                fileSampleRate));
        }

        var loops = new List<LoopPoint>();
        var ids = new HashSet<string>(StringComparer.Ordinal);
        var index = 0;
        foreach (var dto in doc.Loops ?? [])
        {
            index++;
            if (dto?.Start is null || dto.End is null)
            {
                warnings.Add(string.Format(CultureInfo.InvariantCulture, "Loop #{0} has no start or end; ignored.", index));
                continue;
            }

            loops.Add(new LoopPoint
            {
                Id = GetUniqueId(dto.Id, index, ids, warnings),
                Name = dto.Name,
                Start = dto.Start.Value,
                End = dto.End.Value,
                XfadeMs = dto.XfadeMs ?? 0,
                Source = string.Equals(dto.Source, "auto", StringComparison.OrdinalIgnoreCase) ? LoopSource.Auto : LoopSource.Manual,
                Score = dto.Score,
                Status = ParseStatus(dto.Status, index, warnings),
                IsDefault = dto.Default ?? false,
                Origin = LoopOrigin.File,
            }.Rescale(documentRate, fileSampleRate));
        }

        return new LoopDocumentContent(loops, ParseBeats(doc.Beats, documentRate, fileSampleRate, warnings));
    }

    /// <summary>
    /// Keeps the id of a loop if it can be used in the API, otherwise generates one: the loop could not be edited without it.
    /// </summary>
    private static string GetUniqueId(string? id, int index, HashSet<string> usedIds, ICollection<string> warnings)
    {
        if (LoopPoint.IsValidId(id) && usedIds.Add(id!))
        {
            return id!;
        }

        string generated;
        do
        {
            generated = "loop-" + index++.ToString(CultureInfo.InvariantCulture);
        }
        while (!usedIds.Add(generated));

        if (!string.IsNullOrWhiteSpace(id))
        {
            warnings.Add(string.Format(CultureInfo.InvariantCulture, "Loop id '{0}' is invalid or used twice; '{1}' used instead.", id, generated));
        }

        return generated;
    }

    private static LoopStatus ParseStatus(string? text, int index, ICollection<string> warnings)
    {
        switch (text?.ToUpperInvariant())
        {
            case null or "ACCEPTED":
                return LoopStatus.Accepted;
            case "SUGGESTED":
                return LoopStatus.Suggested;
            case "REJECTED":
                return LoopStatus.Rejected;
            default:
                // Written by a later version: show the loop, but do not play what is not understood.
                warnings.Add(string.Format(CultureInfo.InvariantCulture, "Loop #{0} has the unknown status '{1}'; read as suggested.", index, text));
                return LoopStatus.Suggested;
        }
    }

    /// <summary>
    /// Reads the beats apart from the rest of the document: a mistake there must not make the loops unusable.
    /// </summary>
    private static BeatGrid? ParseBeats(JsonElement? element, int documentRate, int fileSampleRate, ICollection<string> warnings)
    {
        if (element is not { ValueKind: not JsonValueKind.Null } json)
        {
            return null;
        }

        BeatsDto? dto;
        try
        {
            dto = json.Deserialize<BeatsDto>(_options);
        }
        catch (JsonException ex)
        {
            warnings.Add("Invalid beats: " + ex.Message);
            return null;
        }

        if (dto?.Positions is not { Count: > 0 } positions)
        {
            return null;
        }

        var rescale = documentRate > 0 && fileSampleRate > 0 && documentRate != fileSampleRate;
        return new BeatGrid
        {
            SampleRate = fileSampleRate,
            Tempo = dto.Tempo is > 0 ? dto.Tempo : null,
            Positions = rescale ? positions.Select(p => LoopPoint.RescalePosition(p, documentRate, fileSampleRate)).ToList() : positions,
            Downbeats = dto.Downbeats ?? [],
        };
    }

    private sealed class LoopDocumentDto
    {
        public int Version { get; set; } = CurrentVersion;

        public int? SampleRate { get; set; }

        [JsonPropertyName("loops")]
        public List<LoopDto?>? Loops { get; set; }

        public JsonElement? Beats { get; set; }
    }

    private sealed class BeatsDto
    {
        public double? Tempo { get; set; }

        public List<long>? Positions { get; set; }

        public List<int>? Downbeats { get; set; }
    }

    private sealed class LoopDto
    {
        public string? Id { get; set; }

        public string? Name { get; set; }

        public long? Start { get; set; }

        public long? End { get; set; }

        public int? XfadeMs { get; set; }

        public string? Source { get; set; }

        public double? Score { get; set; }

        public string? Status { get; set; }

        public bool? Default { get; set; }
    }
}
