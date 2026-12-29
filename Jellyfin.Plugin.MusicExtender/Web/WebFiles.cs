using System;
using System.Collections.Generic;
using System.Diagnostics.CodeAnalysis;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;

namespace Jellyfin.Plugin.MusicExtender.Web;

/// <summary>
/// The files of the web part, embedded in the plugin: every .js, .css and .txt file of the Web folder.
/// A request is only looked up in this fixed list, so nothing else can be served.
/// </summary>
public static class WebFiles
{
    private const string ResourcePrefix = "Web/";

    private static readonly Assembly _assembly = typeof(WebFiles).Assembly;

    // Hash of each file, by path relative to the Web folder, e.g. "client.js" or "vendor/library.js".
    private static readonly Dictionary<string, string> _hashes = _assembly.GetManifestResourceNames()
        .Where(name => name.StartsWith(ResourcePrefix, StringComparison.Ordinal))
        .ToDictionary(name => name[ResourcePrefix.Length..], HashResource, StringComparer.Ordinal);

    /// <summary>
    /// Gets a short hash of all the files, used in their URLs so that browsers fetch them again whenever one changes.
    /// </summary>
    public static string Version { get; } = Hash(Encoding.UTF8.GetBytes(
        string.Join('\n', _hashes.OrderBy(f => f.Key, StringComparer.Ordinal).Select(f => f.Key + ":" + f.Value))));

    /// <summary>
    /// Opens a file.
    /// </summary>
    /// <param name="path">The path relative to the Web folder, with '/' and case-sensitive.</param>
    /// <param name="content">The content of the file.</param>
    /// <param name="contentType">Its content type.</param>
    /// <param name="hash">A hash of its content.</param>
    /// <returns><c>false</c> if there is no such file.</returns>
    public static bool TryOpen(string? path, [NotNullWhen(true)] out Stream? content, out string contentType, out string hash)
    {
        hash = _hashes.GetValueOrDefault(path ?? string.Empty, string.Empty);
        content = hash.Length > 0 ? _assembly.GetManifestResourceStream(ResourcePrefix + path) : null;
        contentType = Path.GetExtension(path) switch
        {
            ".js" => "application/javascript; charset=utf-8",
            ".css" => "text/css; charset=utf-8",
            _ => "text/plain; charset=utf-8",
        };
        return content is not null;
    }

    private static string HashResource(string name)
    {
        using var stream = _assembly.GetManifestResourceStream(name)!;
        return Convert.ToHexStringLower(SHA256.HashData(stream).AsSpan(0, 6));
    }

    private static string Hash(byte[] data) => Convert.ToHexStringLower(SHA256.HashData(data).AsSpan(0, 6));
}
