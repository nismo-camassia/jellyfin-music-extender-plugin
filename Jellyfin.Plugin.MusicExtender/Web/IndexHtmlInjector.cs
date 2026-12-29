using System;

namespace Jellyfin.Plugin.MusicExtender.Web;

/// <summary>
/// Adds the client script tag to jellyfin-web's index.html.
/// </summary>
public static class IndexHtmlInjector
{
    /// <summary>
    /// Path of the client script, relative to the web client folder (index.html is served at {baseUrl}/web/).
    /// </summary>
    public const string ScriptPath = "../MusicExtender/client.js";

    /// <summary>
    /// Marker used to detect a page that already contains the script.
    /// </summary>
    public const string Marker = "data-music-extender";

    /// <summary>
    /// Builds the script tag.
    /// </summary>
    /// <param name="version">The version of the web files (a hash of their content), appended to the URL so that browsers fetch it again when it changes.</param>
    /// <returns>The script tag.</returns>
    public static string ScriptTag(string version)
        => $"<script defer src=\"{ScriptPath}?v={Uri.EscapeDataString(version)}\" {Marker}></script>";

    /// <summary>
    /// Inserts the script tag before the end of the head of an HTML page.
    /// </summary>
    /// <param name="html">The page.</param>
    /// <param name="version">The script version.</param>
    /// <returns>The page with the script tag, or the page unchanged if it already has it or has no head or body end.</returns>
    public static string Inject(string html, string version)
    {
        ArgumentNullException.ThrowIfNull(html);
        if (html.Contains(Marker, StringComparison.Ordinal))
        {
            return html;
        }

        var index = html.IndexOf("</head>", StringComparison.OrdinalIgnoreCase);
        if (index < 0)
        {
            index = html.IndexOf("</body>", StringComparison.OrdinalIgnoreCase);
        }

        return index < 0 ? html : html.Insert(index, ScriptTag(version));
    }
}
