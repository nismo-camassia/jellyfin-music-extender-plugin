using System;

namespace Jellyfin.Plugin.MusicExtender.Storage;

/// <summary>
/// The loop database cannot be used. It has not been modified; the reason is in the message and in the server log.
/// </summary>
public class LoopStoreUnavailableException : Exception
{
    /// <summary>
    /// Initializes a new instance of the <see cref="LoopStoreUnavailableException"/> class.
    /// </summary>
    public LoopStoreUnavailableException()
    {
    }

    /// <summary>
    /// Initializes a new instance of the <see cref="LoopStoreUnavailableException"/> class.
    /// </summary>
    /// <param name="message">The reason.</param>
    public LoopStoreUnavailableException(string message)
        : base(message)
    {
    }

    /// <summary>
    /// Initializes a new instance of the <see cref="LoopStoreUnavailableException"/> class.
    /// </summary>
    /// <param name="message">The reason.</param>
    /// <param name="innerException">The cause.</param>
    public LoopStoreUnavailableException(string message, Exception innerException)
        : base(message, innerException)
    {
    }
}
