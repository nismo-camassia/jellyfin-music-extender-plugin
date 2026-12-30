namespace Jellyfin.Plugin.MusicExtender.Loops;

/// <summary>
/// How a loop was created.
/// </summary>
public enum LoopSource
{
    /// <summary>
    /// Chosen by a person. Never replaced by automatic detection.
    /// </summary>
    Manual,

    /// <summary>
    /// Found by automatic detection.
    /// </summary>
    Auto
}

/// <summary>
/// Whether a loop may be played.
/// </summary>
public enum LoopStatus
{
    /// <summary>
    /// Can be played and be the default loop.
    /// </summary>
    Accepted,

    /// <summary>
    /// Proposed by automatic detection, never played until a person validates it.
    /// </summary>
    Suggested,

    /// <summary>
    /// Dismissed by a person, never played.
    /// </summary>
    Rejected
}

/// <summary>
/// Where the plugin got a loop from.
/// </summary>
public enum LoopOrigin
{
    /// <summary>
    /// Read from the media file (sidecar file or tags). Replaced on each re-indexing of the file.
    /// </summary>
    File,

    /// <summary>
    /// Created in Jellyfin (API, editor). Never changed by indexing.
    /// </summary>
    Database
}

/// <summary>
/// Which representation the loops of a file were read from.
/// </summary>
public enum LoopFileSource
{
    /// <summary>
    /// No loop metadata found.
    /// </summary>
    None,

    /// <summary>
    /// The &lt;track&gt;.loops.json sidecar file.
    /// </summary>
    Sidecar,

    /// <summary>
    /// The LOOPS tag containing the JSON document.
    /// </summary>
    JsonTag,

    /// <summary>
    /// The LOOPSTART / LOOPLENGTH / LOOPEND tags and their variants.
    /// </summary>
    LegacyTags
}
