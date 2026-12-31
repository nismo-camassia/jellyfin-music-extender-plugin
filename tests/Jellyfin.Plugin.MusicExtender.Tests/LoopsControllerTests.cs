using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Claims;
using Jellyfin.Plugin.MusicExtender.Api;
using Jellyfin.Plugin.MusicExtender.Configuration;
using Jellyfin.Plugin.MusicExtender.Formats;
using Jellyfin.Plugin.MusicExtender.Loops;
using Jellyfin.Plugin.MusicExtender.Storage;
using MediaBrowser.Controller.Entities.Audio;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.Abstractions;
using Microsoft.AspNetCore.Mvc.Filters;
using Microsoft.AspNetCore.Routing;
using Microsoft.Extensions.Logging.Abstractions;
using Xunit;

namespace Jellyfin.Plugin.MusicExtender.Tests;

public sealed class LoopsControllerTests : IDisposable
{
    private static readonly Guid _editor = Guid.NewGuid();
    private static readonly Guid _listener = Guid.NewGuid();
    private static readonly PluginConfiguration _configuration = new() { LoopEditorUserIds = [Guid.NewGuid(), _editor] };

    private readonly TestFolder _folder = new();
    private readonly Audio _item;
    private readonly LoopsController _controller;

    public LoopsControllerTests()
    {
        // 3 s at 44.1 kHz (132300 samples), loop-1 in its tags.
        _item = new Audio { Id = Guid.NewGuid(), Path = _folder.CopyFixture("legacy.flac") };
        var library = Stubs.LibraryManager(_item);
        _controller = new LoopsController(library, new LoopIndexer(library, _folder.Store, NullLogger<LoopIndexer>.Instance))
        {
            ControllerContext = new ControllerContext { HttpContext = new DefaultHttpContext { User = User(_editor) } },
        };
    }

    public void Dispose() => _folder.Dispose();

    [Fact]
    public void WhoMayEdit()
    {
        Assert.True(LoopPermissions.CanEdit(User(_listener, "Administrator"), _configuration));
        Assert.True(LoopPermissions.CanEdit(User(_listener, "Administrator"), null));
        Assert.True(LoopPermissions.CanEdit(User(Guid.Empty, "Administrator"), _configuration)); // API key
        Assert.True(LoopPermissions.CanEdit(User(_editor), _configuration));
        Assert.False(LoopPermissions.CanEdit(User(_listener), _configuration));
        Assert.False(LoopPermissions.CanEdit(User(_editor), null));
        Assert.False(LoopPermissions.CanEdit(User(_editor), new PluginConfiguration()));
        Assert.False(LoopPermissions.CanEdit(new ClaimsPrincipal(), _configuration));

        // An empty id in the configuration must not open the door to requests without a user.
        Assert.False(LoopPermissions.CanEdit(User(Guid.Empty), new PluginConfiguration { LoopEditorUserIds = [Guid.Empty] }));
    }

    [Theory]
    [InlineData("User", true)]
    [InlineData("Administrator", false)]
    public void WritingIsForbiddenByTheFilter(string role, bool forbidden)
    {
        // The plugin is not loaded here: there is no configuration, hence no delegated user.
        var context = new AuthorizationFilterContext(
            new ActionContext(new DefaultHttpContext { User = User(_editor, role) }, new RouteData(), new ActionDescriptor()), []);

        new LoopEditorsOnlyAttribute().OnAuthorization(context);

        Assert.Equal(forbidden, context.Result is ForbidResult);
        foreach (var method in (string[])[nameof(LoopsController.PutLoop), nameof(LoopsController.DeleteLoop)])
        {
            Assert.Single(typeof(LoopsController).GetMethod(method)!.GetCustomAttributes(typeof(LoopEditorsOnlyAttribute), false));
        }
    }

    [Fact]
    public void Put_StoresAnAcceptedManualLoopByDefault()
    {
        var track = Put("mine", new LoopInput { Name = "Mine", Start = 10, End = 44100, IsDefault = true });

        Assert.Equal(["loop-1", "mine"], track.Loops.Select(l => l.Id));
        var mine = track.Loops[1];
        Assert.Equal(("accepted", "manual", "database", true), (mine.Status, mine.Source, mine.Origin, mine.IsDefault));
        Assert.False(mine.OverridesFile);
        Assert.False(track.Loops[0].IsDefault);
    }

    [Fact]
    public void Put_RejectsTheLoopOfTheFile_AndDeleteRestoresIt()
    {
        var rejected = Assert.Single(Put("loop-1", new LoopInput { Start = 44100, End = 132300, Status = "rejected" }).Loops);
        Assert.Equal(("rejected", "database", false), (rejected.Status, rejected.Origin, rejected.IsDefault));
        Assert.True(rejected.OverridesFile);

        Assert.IsType<NoContentResult>(_controller.DeleteLoop(_item.Id, "loop-1"));

        var restored = Assert.Single(_controller.GetLoops(_item.Id).Value!.Loops);
        Assert.Equal(("accepted", "file", true), (restored.Status, restored.Origin, restored.IsDefault));
        Assert.False(restored.OverridesFile);
        Assert.IsType<ConflictObjectResult>(_controller.DeleteLoop(_item.Id, "loop-1"));
        Assert.IsType<NotFoundResult>(_controller.DeleteLoop(_item.Id, "unknown"));
    }

    [Theory]
    [InlineData("mine", 10, 100, false, "suggested")]
    [InlineData("mine", 10, 100, false, "whatever")]
    [InlineData("mine", 10, 100, false, "")]
    [InlineData("mine", 10, 100, true, "rejected")]
    [InlineData("mine", 100, 100, false, null)]
    [InlineData("mine", 10, 200000, false, null)]
    [InlineData("a b", 10, 100, false, null)]
    public void Put_RefusesInvalidLoops(string id, long start, long end, bool isDefault, string? status)
    {
        var result = _controller.PutLoop(_item.Id, id, new LoopInput { Start = start, End = end, IsDefault = isDefault, Status = status });

        Assert.IsType<BadRequestObjectResult>(result.Result);
        Assert.Single(_controller.GetLoops(_item.Id).Value!.Loops);
    }

    [Fact]
    public void UnknownTrack_IsNotFound()
    {
        var id = Guid.NewGuid();
        Assert.IsType<NotFoundResult>(_controller.GetLoops(id).Result);
        Assert.IsType<NotFoundResult>(_controller.GetBeats(id).Result);
        Assert.IsType<NotFoundResult>(_controller.PutLoop(id, "mine", new LoopInput { Start = 1, End = 2 }).Result);
        Assert.IsType<NotFoundResult>(_controller.DeleteLoop(id, "mine"));
        Assert.Empty(_controller.GetLoopsBatch(id.ToString()).Value!);
    }

    [Fact]
    public void Beats_NoContentWithoutAny()
    {
        Assert.IsType<NoContentResult>(_controller.GetBeats(_item.Id).Result);

        File.WriteAllText(LoopFileReader.GetSidecarPath(_item.Path), """{"loops": [], "beats": {"tempo": 90, "positions": [5, 10], "downbeats": [1]}}""");

        var beats = _controller.GetBeats(_item.Id).Value!;
        Assert.Equal((_item.Id, 44100, 90), (beats.ItemId, beats.SampleRate, beats.Tempo));
        Assert.Equal([5, 10], beats.Positions);
        Assert.Equal([1], beats.Downbeats);
        Assert.True(_controller.GetLoops(_item.Id).Value!.HasBeats);
    }

    [Fact]
    public void UnavailableDatabase_Gives503()
    {
        var context = new ExceptionContext(new ActionContext(new DefaultHttpContext(), new RouteData(), new ActionDescriptor()), new List<IFilterMetadata>())
        {
            Exception = new LoopStoreUnavailableException("the reason"),
        };

        new LoopStoreErrorsAttribute().OnException(context);

        Assert.True(context.ExceptionHandled);
        var result = Assert.IsType<ObjectResult>(context.Result);
        Assert.Equal(503, result.StatusCode);
        Assert.Equal("the reason", Assert.IsType<ProblemDetails>(result.Value).Detail);
    }

    private static ClaimsPrincipal User(Guid id, string role = "User")
        => new(new ClaimsIdentity([new Claim(ClaimTypes.Role, role), new Claim("Jellyfin-UserId", id.ToString("N"))], "test"));

    private TrackLoopsDto Put(string id, LoopInput input) => _controller.PutLoop(_item.Id, id, input).Value!;
}
