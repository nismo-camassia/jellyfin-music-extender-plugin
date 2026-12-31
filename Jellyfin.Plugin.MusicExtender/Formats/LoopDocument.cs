using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text.Json;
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

        var loops = ParseLoops(doc.Loops, warnings).Select(l => l.Rescale(documentRate, fileSampleRate)).ToList();
        return new LoopDocumentContent(loops, ParseBeats(doc.Beats, documentRate, fileSampleRate, warnings));
    }

    /// <summary>
    /// Reads each loop apart from the others: a mistake in one of them must not make the rest unusable.
    /// </summary>
    private static List<LoopPoint> ParseLoops(JsonElement? element, ICollection<string> warnings)
    {
        if (element is not { ValueKind: not JsonValueKind.Null } json)
        {
            return [];
        }

        if (json.ValueKind != JsonValueKind.Array)
        {
            warnings.Add("Invalid loops: not a list.");
            return [];
        }

        var read = new List<(int Index, LoopDto Loop)>();
        var index = 0;
        foreach (var item in json.EnumerateArray())
        {
            index++;
            try
            {
                if (item.Deserialize<LoopDto>(_options) is { Start: not null, End: not null } loop)
                {
                    read.Add((index, loop));
                }
                else
                {
                    warnings.Add(string.Format(CultureInfo.InvariantCulture, "Loop #{0} has no start or end; ignored.", index));
                }
            }
            catch (JsonException ex)
            {
                warnings.Add(string.Format(CultureInfo.InvariantCulture, "Loop #{0} cannot be read; ignored: {1}", index, ex.Message));
            }
        }

        // Edits made in Jellyfin refer to these ids: a generated one must not take the id written for another loop.
        var writtenIds = read.Select(r => r.Loop.Id).Where(LoopPoint.IsValidId).ToHashSet(StringComparer.Ordinal);
        var usedIds = new HashSet<string>(StringComparer.Ordinal);
        return read.Select(r => new LoopPoint
        {
            Id = GetUniqueId(r.Loop.Id, r.Index, writtenIds, usedIds, warnings),
            Name = r.Loop.Name,
            Start = r.Loop.Start!.Value,
            End = r.Loop.End!.Value,
            XfadeMs = ParseXfade(r.Loop.XfadeMs, r.Index, warnings),
            Source = string.Equals(r.Loop.Source, "auto", StringComparison.OrdinalIgnoreCase) ? LoopSource.Auto : LoopSource.Manual,
            Score = ParseScore(r.Loop.Score, r.Index, warnings),
            Status = ParseStatus(r.Loop.Status, r.Index, warnings),
            IsDefault = r.Loop.Default ?? false,
            Origin = LoopOrigin.File,
        }).ToList();
    }

    /// <summary>
    /// Keeps the id of a loop if it can be used in the API, otherwise generates one: the loop could not be edited without it.
    /// </summary>
    private static string GetUniqueId(string? id, int index, HashSet<string?> writtenIds, HashSet<string> usedIds, ICollection<string> warnings)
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
        while (writtenIds.Contains(generated) || !usedIds.Add(generated));

        if (!string.IsNullOrWhiteSpace(id))
        {
            warnings.Add(string.Format(CultureInfo.InvariantCulture, "Loop id '{0}' is invalid or used twice; '{1}' used instead.", id, generated));
        }

        return generated;
    }

    private static int ParseXfade(long? milliseconds, int index, ICollection<string> warnings)
    {
        var value = milliseconds ?? 0;
        var usable = (int)Math.Clamp(value, 0, LoopPoint.MaxXfadeMs);
        if (usable != value)
        {
            warnings.Add(string.Format(CultureInfo.InvariantCulture, "Loop #{0} has a crossfade of {1} ms; {2} used instead.", index, value, usable));
        }

        return usable;
    }

    private static double? ParseScore(double? score, int index, ICollection<string> warnings)
    {
        // A number too big for a double, such as 1e999, is read as infinity, which cannot be written as JSON again.
        if (score is { } value && !double.IsFinite(value))
        {
            warnings.Add(string.Format(CultureInfo.InvariantCulture, "The score of loop #{0} is not usable; ignored.", index));
            return null;
        }

        return score;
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

        var tempo = dto.Tempo is { } value && double.IsFinite(value) && value > 0 ? dto.Tempo : null;
        if (tempo != dto.Tempo)
        {
            warnings.Add("The tempo of the beats is not usable; ignored.");
        }

        var rescale = documentRate > 0 && fileSampleRate > 0 && documentRate != fileSampleRate;
        return new BeatGrid
        {
            SampleRate = fileSampleRate,
            Tempo = tempo,
            Positions = rescale ? positions.Select(p => LoopPoint.RescalePosition(p, documentRate, fileSampleRate)).ToList() : positions,
            Downbeats = dto.Downbeats ?? [],
        };
    }

    private sealed class LoopDocumentDto
    {
        public int? Version { get; set; }

        public int? SampleRate { get; set; }

        public JsonElement? Loops { get; set; }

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

        public long? XfadeMs { get; set; }

        public string? Source { get; set; }

        public double? Score { get; set; }

        public string? Status { get; set; }

        public bool? Default { get; set; }
    }
}
