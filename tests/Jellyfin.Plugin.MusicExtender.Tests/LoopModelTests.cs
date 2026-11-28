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
        var loops = LoopDocument.Parse("""{"loops": [{"start": 1}, {"start": 1, "end": 5}]}""", 44100, warnings);
        Assert.NotNull(loops);
        var loop = Assert.Single(loops);
        Assert.Equal("loop-2", loop.Id);
        Assert.Single(warnings);
    }

    [Fact]
    public void EffectiveLoops_DatabaseOverridesFileWithSameId_AndChoosesOneDefault()
    {
        var track = new TrackLoops
        {
            ItemId = Guid.NewGuid(),
            Path = "/x.flac",
            SampleRate = 44100,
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
            Path = "/x.flac",
            FileLoops = [Loop("a", 1, 2, false, LoopOrigin.File), Loop("b", 3, 4, false, LoopOrigin.File)],
        };
        Assert.Equal("a", Assert.Single(track.GetEffectiveLoops(), l => l.IsDefault).Id);
    }

    [Fact]
    public void Dto_ConvertsSamplesToSecondsAndTicks()
    {
        var track = new TrackLoops
        {
            ItemId = Guid.NewGuid(),
            Path = "/x.flac",
            SampleRate = 44100,
            FileLoops = [Loop("main", 119248, 5117329, true, LoopOrigin.File)],
        };

        var loop = Assert.Single(TrackLoopsDto.From(track).Loops);

        Assert.Equal(2.704, loop.StartSeconds, 3);
        Assert.Equal(116.039, loop.EndSeconds, 3);
        Assert.Equal(27_040_363, loop.StartTicks);   // 119248 / 44100 s in 100 ns units
        Assert.Equal("manual", loop.Source);
        Assert.Equal("file", loop.Origin);
    }

    private static LoopPoint Loop(string id, long start, long end, bool isDefault, LoopOrigin origin)
        => new() { Id = id, Start = start, End = end, IsDefault = isDefault, Origin = origin };
}
