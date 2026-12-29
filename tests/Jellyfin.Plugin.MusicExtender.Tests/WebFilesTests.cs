using System;
using System.IO;
using Jellyfin.Plugin.MusicExtender.Web;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Xunit;

namespace Jellyfin.Plugin.MusicExtender.Tests;

public class WebFilesTests
{
    [Fact]
    public void ClientScriptIsEmbedded()
    {
        Assert.Matches("^[0-9a-f]{12}$", WebFiles.Version);
        Assert.True(WebFiles.TryOpen("client.js", out var content, out var contentType, out var hash));
        using var reader = new StreamReader(content);
        Assert.Contains("window.MusicExtender", reader.ReadToEnd(), StringComparison.Ordinal);
        Assert.Equal("application/javascript; charset=utf-8", contentType);
        Assert.Matches("^[0-9a-f]{12}$", hash);
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData("/")]
    [InlineData("missing.js")]
    [InlineData("Client.js")]
    [InlineData("/client.js")]
    [InlineData("./client.js")]
    [InlineData("vendor/../client.js")]
    [InlineData("../Configuration/configPage.html")]
    [InlineData("..\\client.js")]
    [InlineData("/etc/passwd")]
    [InlineData("Jellyfin.Plugin.MusicExtender.Configuration.configPage.html")]
    [InlineData("client.js\0.css")]
    public void OnlyKnownPathsAreServed(string? path)
    {
        Assert.False(WebFiles.TryOpen(path, out var content, out _, out _));
        Assert.Null(content);
        Assert.IsType<NotFoundResult>(NewController().GetFile(path, null));
    }

    [Fact]
    public void OnlyTheCurrentVersionIsCachedForLong()
    {
        var controller = NewController();
        var file = Assert.IsType<FileStreamResult>(controller.GetScript(WebFiles.Version));
        file.FileStream.Dispose();
        Assert.NotNull(file.EntityTag);
        Assert.Equal("public, max-age=604800", controller.Response.Headers.CacheControl);

        controller = NewController();
        Assert.IsType<FileStreamResult>(controller.GetScript("old")).FileStream.Dispose();
        Assert.Equal("no-cache", controller.Response.Headers.CacheControl);
    }

    private static ClientScriptController NewController()
        => new() { ControllerContext = new ControllerContext { HttpContext = new DefaultHttpContext() } };
}
