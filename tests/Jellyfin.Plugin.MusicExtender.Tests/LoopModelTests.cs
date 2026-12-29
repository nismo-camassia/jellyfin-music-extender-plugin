using System;
using System.Collections.Generic;
using System.Linq;
using Jellyfin.Plugin.MusicExtender.Api;
using Jellyfin.Plugin.MusicExtender.Formats;
using Jellyfin.Plugin.MusicExtender.Loops;
using Xunit;

namespace Jellyfin.Plugin.MusicExtender.Tests;

public class LoopModelTests
{
    [Theory]
    [InlineData("119248", 44100, 119248)]
    [InlineData(" 42 ", 44100, 42)]
    [InlineData("2.704", 44100, 119246)]
    [InlineData("1.5", 48000, 72000)]
    public void TryParsePosition_SamplesOrSeconds(string text, int rate, long expected)
    {
        Assert.True(LegacyLoopTags.TryParsePosition(text, rate, out var samples));
        Assert.Equal(expected, samples);
    }

    [Theory]
    [InlineData("")]
    [InlineData("abc")]
    [InlineData("-5")]
    [InlineData("1,5")]
    public void TryParsePosition_RejectsInvalid(string text)
    {
        Assert.False(LegacyLoopTags.TryParsePosition(text, 44100, out _));
    }

    [Fact]
    public void LoopDocument_NewerVersionIsIgnored()
    {
        var warnings = new List<string>();
        Assert.Null(LoopDocument.Parse("""{"version": 2, "loops": []}""", 44100, warnings));
        Assert.Single(warnings);
    }

    [Fact]
    public void LoopDocument_LoopWithoutEndIsSkipped()
    {
        var warnings = new List<string>();
        var document = LoopDocument.Parse("""{"loops": [{"start": 1}, {"start": 1, "end": 5}]}""", 44100, warnings);
        Assert.NotNull(document);
        var loop = Assert.Single(document.Loops);
        Assert.Equal("loop-2", loop.Id);
        Assert.Single(warnings);
    }

    [Fact]
    public void EffectiveLoops_DatabaseOverridesFileWithSameId_AndChoosesOneDefault()
    {
        var track = new TrackLoops
        {
            ItemId = Guid.NewGuid(),
            Stamp = Stamp(44100),
            FileLoops =
            [
                Loop("a", 10, 20, isDefault: true, LoopOrigin.File),
                Loop("b", 30, 40, isDefault: false, LoopOrigin.File),
            ],
            DatabaseLoops =
            [
                Loop("b", 31, 41, isDefault: true, LoopOrigin.Database),
                Loop("c", 50, 60, isDefault: false, LoopOrigin.Database),
            ],
        };

        var loops = track.GetEffectiveLoops();

        Assert.Equal(["a", "b", "c"], loops.Select(l => l.Id).ToArray());
        Assert.Equal(31, loops.Single(l => l.Id == "b").Start);
        Assert.Equal("b", Assert.Single(loops, l => l.IsDefault).Id);
    }

    [Fact]
    public void EffectiveLoops_FirstLoopIsDefaultWhenNoneIsMarked()
    {
        var track = new TrackLoops
        {
            ItemId = Guid.NewGuid(),
            Stamp = Stamp(0),
            FileLoops = [Loop("a", 1, 2, false, LoopOrigin.File), Loop("b", 3, 4, false, LoopOrigin.File)],
        };
        Assert.Equal("a", Assert.Single(track.GetEffectiveLoops(), l => l.IsDefault).Id);
    }

    [Fact]
    public void EffectiveLoops_AnEditedLoopKeepsItsPlace()
    {
        var track = Track([Loop("a", 1, 2, false, LoopOrigin.File), Loop("b", 3, 4, false, LoopOrigin.File)], [Loop("a", 1, 3, false, LoopOrigin.Database)]);

        var loops = track.GetEffectiveLoops();

        Assert.Equal(["a", "b"], loops.Select(l => l.Id));
        Assert.Equal("a", Assert.Single(loops, l => l.IsDefault).Id); // still the one played after a correction
    }

    [Theory]
    [InlineData(LoopStatus.Suggested)]
    [InlineData(LoopStatus.Rejected)]
    public void EffectiveLoops_OnlyAnAcceptedLoopCanBeDefault(LoopStatus status)
    {
        var refused = Loop("a", 1, 2, isDefault: true, LoopOrigin.File) with { Status = status };

        Assert.Equal("b", Assert.Single(Track([refused, Loop("b", 3, 4, false, LoopOrigin.File)]).GetEffectiveLoops(), l => l.IsDefault).Id);
        var alone = Assert.Single(Track([refused]).GetEffectiveLoops()); // listed, but there is nothing to play
        Assert.Equal(status, alone.Status);
        Assert.False(alone.IsDefault);
    }

    [Fact]
    public void EffectiveLoops_RejectingTheDefaultMovesItToTheNextAcceptedLoop()
    {
        var track = Track(
            [Loop("a", 1, 2, true, LoopOrigin.File), Loop("s", 1, 9, false, LoopOrigin.File) with { Status = LoopStatus.Suggested }, Loop("b", 3, 4, false, LoopOrigin.File)],
            [Loop("a", 1, 2, false, LoopOrigin.Database) with { Status = LoopStatus.Rejected }]);

        Assert.Equal("b", Assert.Single(track.GetEffectiveLoops(), l => l.IsDefault).Id);
    }

    [Fact]
    public void EffectiveLoops_ValidatingASuggestionMakesItPlayable()
    {
        var track = Track(
            [Loop("s", 1, 9, false, LoopOrigin.File) with { Status = LoopStatus.Suggested, Source = LoopSource.Auto }],
            [Loop("s", 1, 9, false, LoopOrigin.Database)]);

        var loop = Assert.Single(track.GetEffectiveLoops());
        Assert.Equal(LoopStatus.Accepted, loop.Status);
        Assert.True(loop.IsDefault);
    }

    [Fact]
    public void LoopDocument_ReadsStatuses()
    {
        var warnings = new List<string>();
        var document = LoopDocument.Parse(
            """
            {"generator": {"name": "x", "version": "1"}, "loops": [
              {"start": 1, "end": 5}, {"start": 1, "end": 5, "status": "accepted"}, {"start": 1, "end": 5, "status": "suggested"},
              {"start": 1, "end": 5, "status": "Rejected"}, {"start": 1, "end": 5, "status": "from-the-future"}]}
            """,
            44100,
            warnings);

        Assert.Equal(
            [LoopStatus.Accepted, LoopStatus.Accepted, LoopStatus.Suggested, LoopStatus.Rejected, LoopStatus.Suggested],
            document!.Loops.Select(l => l.Status));
        Assert.Contains("from-the-future", Assert.Single(warnings), StringComparison.Ordinal);
    }

    [Fact]
    public void LoopDocument_InvalidAndRepeatedIdsAreReplaced()
    {
        var warnings = new List<string>();
        var document = LoopDocument.Parse(
            """{"loops": [{"id": "auto-1-5", "start": 1, "end": 5}, {"id": "a/b", "start": 1, "end": 5}, {"id": "auto-1-5", "start": 2, "end": 5}, {"id": "loop-2", "start": 3, "end": 5}]}""",
            44100,
            warnings);

        Assert.Equal(["auto-1-5", "loop-3", "loop-4", "loop-2"], document!.Loops.Select(l => l.Id));
        Assert.Equal(2, warnings.Count);
    }

    [Fact]
    public void LoopDocument_ALoopWithoutIdDoesNotTakeTheIdOfAnother()
    {
        // The edits made in Jellyfin for "loop-1" must stay on the same loop when another is added above it.
        var warnings = new List<string>();
        var document = LoopDocument.Parse("""{"loops": [{"start": 1, "end": 2}, {"id": "loop-1", "start": 3, "end": 4}]}""", 44100, warnings);

        Assert.Equal([("loop-2", 1), ("loop-1", 3)], document!.Loops.Select(l => (l.Id, l.Start)));
        Assert.Empty(warnings);
    }

    [Theory]
    [InlineData("""{"id": "auto", "start": 3, "end": 4, "score": "0.9"}""")]
    [InlineData("""{"id": "auto", "start": 3, "end": 4, "status": 1}""")]
    [InlineData("""{"id": "auto", "start": 1.5, "end": 4}""")]
    [InlineData("""{"id": "auto", "start": 3}""")]
    [InlineData("3")]
    [InlineData("null")]
    public void LoopDocument_AWrongLoopDoesNotHideTheRest(string wrongLoop)
    {
        var warnings = new List<string>();
        var document = LoopDocument.Parse(
            $$"""{"version": null, "beats": {"positions": [1, 2]}, "loops": [{{wrongLoop}}, {"id": "hand", "start": 1, "end": 2, "source": "manual"}]}""",
            44100,
            warnings);

        Assert.Equal("hand", Assert.Single(document!.Loops).Id);
        Assert.Equal([1, 2], document.Beats!.Positions);
        Assert.Contains("Loop #1", Assert.Single(warnings), StringComparison.Ordinal);
    }

    [Fact]
    public void LoopDocument_LoopsThatAreNotAListDoNotHideTheBeats()
    {
        var warnings = new List<string>();
        var document = LoopDocument.Parse("""{"loops": {"start": 1, "end": 2}, "beats": {"positions": [1, 2]}}""", 44100, warnings);

        Assert.Empty(document!.Loops);
        Assert.NotNull(document.Beats);
        Assert.Single(warnings);
    }

    [Theory]
    [InlineData("1e999")]
    [InlineData("-1e999")]
    public void LoopDocument_NumbersTooBigAreIgnored(string number)
    {
        // Read as infinity by .NET, which cannot be written as JSON, neither in the database nor by the API.
        var warnings = new List<string>();
        var document = LoopDocument.Parse(
            $$"""{"loops": [{"score": {{number}}, "start": 1, "end": 2}], "beats": {"tempo": {{number}}, "positions": [1, 2]} }""", 44100, warnings);

        Assert.Null(Assert.Single(document!.Loops).Score);
        Assert.Null(document.Beats!.Tempo);
        Assert.Equal([1, 2], document.Beats.Positions);
        Assert.Equal(2, warnings.Count);
    }

    [Theory]
    [InlineData("-5", 0)]
    [InlineData("10001", 10000)]
    [InlineData("99999999999", 10000)]
    public void LoopDocument_TheCrossfadeIsKeptWithinWhatTheApiAccepts(string xfadeMs, int expected)
    {
        var warnings = new List<string>();
        var document = LoopDocument.Parse($$"""{"loops": [{"xfadeMs": {{xfadeMs}}, "start": 1, "end": 2}]}""", 44100, warnings);

        Assert.Equal(expected, Assert.Single(document!.Loops).XfadeMs);
        Assert.Single(warnings);
    }

    [Theory]
    [InlineData("auto-119248-5117329", true)]
    [InlineData("A_b-9", true)]
    [InlineData("", false)]
    [InlineData("a b", false)]
    [InlineData("../x", false)]
    [InlineData("a\n", false)]
    [InlineData("é", false)]
    [InlineData(null, false)]
    public void LoopIds(string? id, bool valid)
    {
        Assert.Equal(valid, LoopPoint.IsValidId(id));
        Assert.True(LoopPoint.IsValidId(new string('a', 64)));
        Assert.False(LoopPoint.IsValidId(new string('a', 65)));
    }

    [Fact]
    public void Dto_GivesStatusAndBeats()
    {
        var dto = TrackLoopsDto.From(Track(
            [
                Loop("a", 1, 2, false, LoopOrigin.File),
                Loop("s", 1, 9, false, LoopOrigin.File) with { Status = LoopStatus.Suggested },
                Loop("r", 1, 9, false, LoopOrigin.File) with { Status = LoopStatus.Rejected },
            ]) with { HasBeats = true });

        Assert.True(dto.HasBeats);
        Assert.Equal(["accepted", "suggested", "rejected"], dto.Loops.Select(l => l.Status));
    }

    [Fact]
    public void Dto_ConvertsSamplesToSecondsAndTicks()
    {
        var track = new TrackLoops
        {
            ItemId = Guid.NewGuid(),
            Stamp = Stamp(44100),
            FileLoops = [Loop("main", 119248, 5117329, true, LoopOrigin.File)],
        };

        var loop = Assert.Single(TrackLoopsDto.From(track).Loops);

        Assert.Equal(2.704, loop.StartSeconds, 3);
        Assert.Equal(116.039, loop.EndSeconds, 3);
        Assert.Equal(27_040_363, loop.StartTicks);   // 119248 / 44100 s in 100 ns units
        Assert.Equal("manual", loop.Source);
        Assert.Equal("file", loop.Origin);
    }

    private static FileStamp Stamp(int sampleRate) => new("/x.flac", default, null, 0, sampleRate);

    private static TrackLoops Track(LoopPoint[] fileLoops, LoopPoint[]? databaseLoops = null) => new()
    {
        ItemId = Guid.NewGuid(),
        Stamp = Stamp(44100),
        FileLoops = fileLoops,
        DatabaseLoops = databaseLoops ?? [],
    };

    private static LoopPoint Loop(string id, long start, long end, bool isDefault, LoopOrigin origin)
        => new() { Id = id, Start = start, End = end, IsDefault = isDefault, Origin = origin };
}
