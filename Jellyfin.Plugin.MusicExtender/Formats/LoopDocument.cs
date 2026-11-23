using System;
using System.Collections.Generic;
using System.Globalization;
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
    /// <returns>The loops, or <c>null</c> if the document is unusable.</returns>
    public static IReadOnlyList<LoopPoint>? Parse(string json, int fileSampleRate, ICollection<string> warnings)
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
        var scale = 1.0;
        if (doc.SampleRate is > 0 && fileSampleRate > 0 && doc.SampleRate != fileSampleRate)
        {
            scale = (double)fileSampleRate / doc.SampleRate.Value;
            warnings.Add(string.Format(
                CultureInfo.InvariantCulture,
                "Loop positions were written for {0} Hz but the file is {1} Hz; positions rescaled.",
                doc.SampleRate,
                fileSampleRate));
        }

        var loops = new List<LoopPoint>();
        var index = 0;
        foreach (var dto in doc.Loops ?? [])
        {
            index++;
            if (dto.Start is null || dto.End is null)
            {
                warnings.Add(string.Format(CultureInfo.InvariantCulture, "Loop #{0} has no start or end; ignored.", index));
                continue;
            }

            loops.Add(new LoopPoint
            {
                Id = string.IsNullOrWhiteSpace(dto.Id) ? "loop-" + index.ToString(CultureInfo.InvariantCulture) : dto.Id,
                Name = dto.Name,
                Start = (long)Math.Round(dto.Start.Value * scale),
                End = (long)Math.Round(dto.End.Value * scale),
                XfadeMs = dto.XfadeMs ?? 0,
                Source = string.Equals(dto.Source, "auto", StringComparison.OrdinalIgnoreCase) ? LoopSource.Auto : LoopSource.Manual,
                Score = dto.Score,
                IsDefault = dto.Default ?? false,
                Origin = LoopOrigin.File,
            });
        }

        return loops;
    }

    private sealed class LoopDocumentDto
    {
        public int Version { get; set; } = CurrentVersion;

        public int? SampleRate { get; set; }

        [JsonPropertyName("loops")]
        public List<LoopDto>? Loops { get; set; }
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

        public bool? Default { get; set; }
    }
}
