using System.Collections.Generic;
using Jellyfin.Plugin.MusicExtender.Loops;

namespace Jellyfin.Plugin.MusicExtender.Formats;

/// <summary>
/// The content of a JSON loop document, with positions converted to the sample rate of the file.
/// </summary>
/// <param name="Loops">The loops, possibly none.</param>
/// <param name="Beats">The beats, or <c>null</c> if the document has none.</param>
public sealed record LoopDocumentContent(IReadOnlyList<LoopPoint> Loops, BeatGrid? Beats);
