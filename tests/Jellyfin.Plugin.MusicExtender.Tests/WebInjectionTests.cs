using System;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using Jellyfin.Plugin.MusicExtender.Web;
using Microsoft.AspNetCore.Http;
using Microsoft.Extensions.Logging.Abstractions;
using Xunit;

namespace Jellyfin.Plugin.MusicExtender.Tests;

public class WebInjectionTests
{
    private const string Page = "<!doctype html><html><head><title>Jellyfin</title></head><body></body></html>";

    [Fact]
    public void Inject_AddsScriptBeforeHeadEnd()
    {
        var html = IndexHtmlInjector.Inject(Page, "abc");
        Assert.Contains("<script defer src=\"../MusicExtender/client.js?v=abc\" data-music-extender></script></head>", html, StringComparison.Ordinal);
    }

    [Fact]
    public void Inject_IsIdempotent()
    {
        var once = IndexHtmlInjector.Inject(Page, "abc");
        Assert.Same(once, IndexHtmlInjector.Inject(once, "abc"));
    }

    [Fact]
    public void Inject_FallsBackToBodyEnd_AndLeavesOtherPagesUnchanged()
    {
        Assert.Contains("data-music-extender></script></body>", IndexHtmlInjector.Inject("<body></body>", "1"), StringComparison.Ordinal);
        Assert.Equal("plain text", IndexHtmlInjector.Inject("plain text", "1"));
    }

    [Theory]
    [InlineData("GET", "/web/", true)]
    [InlineData("GET", "/web/index.html", true)]
    [InlineData("GET", "/jellyfin/web/index.html", true)]
    [InlineData("GET", "/WEB/", true)]
    [InlineData("HEAD", "/web/", false)]
    [InlineData("GET", "/web/main.bundle.js", false)]
    [InlineData("GET", "/Items", false)]
    public void IsIndexRequest(string method, string path, bool expected)
    {
        var context = new DefaultHttpContext();
        context.Request.Method = method;
        context.Request.Path = path;
        Assert.Equal(expected, ScriptInjectionMiddleware.IsIndexRequest(context.Request));
    }

    [Fact]
    public async Task Middleware_InjectsIntoIndex_AndDropsValidators()
    {
        var acceptEncodingSeenByNext = "unset";
        var middleware = new ScriptInjectionMiddleware(
            async ctx =>
            {
                acceptEncodingSeenByNext = ctx.Request.Headers.AcceptEncoding.ToString();
                ctx.Response.ContentType = "text/html";
                ctx.Response.Headers.ETag = "\"123\"";
                await ctx.Response.WriteAsync(Page);
            },
            NullLogger<ScriptInjectionMiddleware>.Instance);

        var (context, body) = NewContext("/web/");
        context.Request.Headers.AcceptEncoding = "gzip";
        await middleware.InvokeAsync(context);

        var html = ReadBody(body);
        Assert.Contains("data-music-extender", html, StringComparison.Ordinal);
        Assert.Equal(string.Empty, acceptEncodingSeenByNext);
        Assert.False(context.Response.Headers.ContainsKey("ETag"));
        Assert.Equal(Encoding.UTF8.GetByteCount(html), context.Response.ContentLength);
    }

    [Fact]
    public async Task Middleware_PassesOtherResponsesThrough()
    {
        var middleware = new ScriptInjectionMiddleware(
            async ctx =>
            {
                ctx.Response.StatusCode = StatusCodes.Status302Found;
                ctx.Response.ContentType = "text/html";
                await ctx.Response.WriteAsync(Page);
            },
            NullLogger<ScriptInjectionMiddleware>.Instance);

        var (context, body) = NewContext("/web/index.html");
        await middleware.InvokeAsync(context);
        Assert.Equal(Page, ReadBody(body));
    }

    [Fact]
    public async Task Middleware_IgnoresOtherPaths()
    {
        var middleware = new ScriptInjectionMiddleware(
            ctx => ctx.Response.WriteAsync(Page),
            NullLogger<ScriptInjectionMiddleware>.Instance);

        var (context, body) = NewContext("/web/other.html");
        context.Request.Headers.AcceptEncoding = "gzip";
        await middleware.InvokeAsync(context);
        Assert.Equal(Page, ReadBody(body));
        Assert.Equal("gzip", context.Request.Headers.AcceptEncoding.ToString());
    }

    [Fact]
    public void ScriptIsEmbedded()
    {
        Assert.Matches("^[0-9a-f]{12}$", ClientScriptController.ScriptHash);
    }

    private static (DefaultHttpContext Context, MemoryStream Body) NewContext(string path)
    {
        var context = new DefaultHttpContext();
        context.Request.Method = "GET";
        context.Request.Path = path;
        var body = new MemoryStream();
        context.Response.Body = body;
        return (context, body);
    }

    private static string ReadBody(MemoryStream body) => Encoding.UTF8.GetString(body.ToArray());
}
