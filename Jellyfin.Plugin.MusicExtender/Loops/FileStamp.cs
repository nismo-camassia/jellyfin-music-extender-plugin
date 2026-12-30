using System;

namespace Jellyfin.Plugin.MusicExtender.Loops;

/// <summary>
/// What tells whether a file must be read again.
/// </summary>
/// <param name="Path">The path of the media file.</param>
/// <param name="FileLastWriteUtc">The last write time of the media file when it was read.</param>
/// <param name="SidecarLastWriteUtc">The last write time of its sidecar file, or <c>null</c> if there was none.</param>
/// <param name="ReaderRevision">The revision of the code that read it, or 0 if the file or its sidecar file could not be read.</param>
/// <param name="SampleRate">The sample rate found, in Hz, or 0 if unknown.</param>
public sealed record FileStamp(
    string Path,
    DateTime FileLastWriteUtc,
    DateTime? SidecarLastWriteUtc,
    int ReaderRevision,
    int SampleRate);
