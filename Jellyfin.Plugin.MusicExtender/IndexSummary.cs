namespace Jellyfin.Plugin.MusicExtender;

/// <summary>
/// Summary of an indexing run.
/// </summary>
/// <param name="TotalItems">Audio items in the libraries.</param>
/// <param name="FilesRead">Files read because new or changed.</param>
/// <param name="FilesWithLoops">Files read that contain loops.</param>
/// <param name="FilesWithWarnings">Files read with problems.</param>
public sealed record IndexSummary(int TotalItems, int FilesRead, int FilesWithLoops, int FilesWithWarnings);
