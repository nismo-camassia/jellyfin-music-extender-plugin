// Run with: node --test tests/web/*.test.js
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const core = require('../../Jellyfin.Plugin.MusicExtender/Web/editor-core.js');

const RATE = 44100;

test('parseTime reads the formats of the time fields', () => {
    assert.equal(core.parseTime('1:23.456'), 83.456);
    assert.equal(core.parseTime('1:23,456'), 83.456);
    assert.equal(core.parseTime('1:02:03.5'), 3723.5);
    assert.equal(core.parseTime('83.456'), 83.456);
    assert.equal(core.parseTime(' 83,456 '), 83.456);
    assert.equal(core.parseTime('0'), 0);
    assert.equal(core.parseTime('.5'), 0.5);
    assert.equal(core.parseTime('75'), 75);
    assert.equal(core.parseTime('90:00'), 5400);
});

test('parseTime refuses what is not a time', () => {
    for (const text of ['', '  ', 'abc', '1:75', '1:60:00', '1:2:3:4', '-5', '1e3', '1.2.3', '1:', ':', '1,2,3', null, undefined]) {
        assert.equal(core.parseTime(text), null, String(text));
    }
});

test('formatTime rounds before splitting, and keeps the precision asked for', () => {
    assert.equal(core.formatTime(83.4564), '1:23.456');
    assert.equal(core.formatTime(59.9996), '1:00.000');
    assert.equal(core.formatTime(3599.9999), '1:00:00.000');
    assert.equal(core.formatTime(3723.5), '1:02:03.500');
    assert.equal(core.formatTime(8, 0), '0:08');
    assert.equal(core.formatTime(8.25, 2), '0:08.25');
    assert.equal(core.formatTime(-1), '0:00.000');
});

test('a displayed time read again is at most half a millisecond away', () => {
    for (let sample = 0; sample < 30e6; sample += 99991) {
        const back = core.parseTime(core.formatTime(sample / RATE)) * RATE;
        assert.ok(Math.abs(back - sample) <= RATE / 2000 + 1e-6, String(sample));
    }
});

test('samplesToSeconds never falls after the sample, and stays within a billionth of it', () => {
    for (const rate of [22050, 44100, 48000, 96000]) {
        for (let sample = 0; sample < 40e6; sample += 97) {
            const back = core.samplesToSeconds(sample, rate) * rate;
            assert.ok(back <= sample && sample - back < 1e-7, rate + ' ' + sample + ' ' + back);
        }
    }
});

const BEATS = [0, 100, 200, 300, 450];

test('nearestBeat', () => {
    assert.equal(core.nearestBeat(BEATS, -20), 0);
    assert.equal(core.nearestBeat(BEATS, 149), 100);
    assert.equal(core.nearestBeat(BEATS, 151), 200);
    assert.equal(core.nearestBeat(BEATS, 300), 300);
    assert.equal(core.nearestBeat(BEATS, 9999), 450);
});

test('neighbourBeat skips the beat the marker is on', () => {
    assert.equal(core.neighbourBeat(BEATS, 200, 1), 300);
    assert.equal(core.neighbourBeat(BEATS, 200, -1), 100);
    assert.equal(core.neighbourBeat(BEATS, 201, -1), 200);
    assert.equal(core.neighbourBeat(BEATS, 201, 1), 300);
    assert.equal(core.neighbourBeat(BEATS, 0, -1), null);
    assert.equal(core.neighbourBeat(BEATS, 450, 1), null);
});

test('beatRank', () => {
    assert.equal(core.beatRank(BEATS, 0), 0);
    assert.equal(core.beatRank(BEATS, 300), 3);
    assert.equal(core.beatRank(BEATS, 375), 3.5);
    assert.equal(core.beatRank(BEATS, 451), null);
    assert.equal(core.beatRank(BEATS, -1), null);
});

test('beatGrid rescales the positions and numbers the bars', () => {
    const grid = core.beatGrid({ SampleRate: 22050, Positions: [0, 11025, 22050], Downbeats: [1] }, RATE);
    assert.deepEqual(grid.positions, [0, 22050, 44100]);
    assert.equal(grid.bars.get(1), 1);
    assert.equal(grid.bars.has(0), false);
    assert.equal(core.beatGrid({ SampleRate: 22050, Positions: [] }, RATE), null);
    assert.equal(core.beatGrid(null, RATE), null);
});

const LIMITS = { total: 1000, minLength: 100, locked: false };
const LOCKED = { total: 1000, minLength: 100, locked: true };

test('moveMarker keeps A before B and both in the track', () => {
    const loop = { start: 200, end: 600 };
    assert.deepEqual(core.moveMarker(loop, 'start', 300.4, LIMITS), { start: 300, end: 600 });
    assert.deepEqual(core.moveMarker(loop, 'start', 900, LIMITS), { start: 500, end: 600 });
    assert.deepEqual(core.moveMarker(loop, 'start', -5, LIMITS), { start: 0, end: 600 });
    assert.deepEqual(core.moveMarker(loop, 'end', 5000, LIMITS), { start: 200, end: 1000 });
    assert.deepEqual(core.moveMarker(loop, 'end', 0, LIMITS), { start: 200, end: 300 });
});

test('a locked move never changes the length of the loop', () => {
    const loop = { start: 200, end: 600 };
    assert.deepEqual(core.moveMarker(loop, 'start', 250, LOCKED), { start: 250, end: 650 });
    assert.deepEqual(core.moveMarker(loop, 'end', 500, LOCKED), { start: 100, end: 500 });
    assert.deepEqual(core.moveMarker(loop, 'start', 5000, LOCKED), { start: 600, end: 1000 });
    assert.deepEqual(core.moveMarker(loop, 'end', 0, LOCKED), { start: 0, end: 400 });
});

test('moveMarkerTo gives a position exactly, or nothing', () => {
    const loop = { start: 200, end: 600 };
    assert.deepEqual(core.moveMarkerTo(loop, 'start', 500, LIMITS), { start: 500, end: 600 });
    assert.equal(core.moveMarkerTo(loop, 'start', 501, LIMITS), null);
    assert.deepEqual(core.moveMarkerTo(loop, 'start', 600, LOCKED), { start: 600, end: 1000 });
    assert.equal(core.moveMarkerTo(loop, 'start', 601, LOCKED), null);
});

test('furthestEnd follows the rule of the server, in whole samples', () => {
    assert.equal(core.furthestEnd(1000, 44100), 5410);
    assert.equal(core.furthestEnd(1000, 22055), 3205);
});

test('markerRange', () => {
    const loop = { start: 200, end: 600 };
    assert.deepEqual(core.markerRange(loop, 'start', LIMITS), [0, 500]);
    assert.deepEqual(core.markerRange(loop, 'end', LIMITS), [300, 1000]);
    assert.deepEqual(core.markerRange(loop, 'start', LOCKED), [0, 600]);
    assert.deepEqual(core.markerRange(loop, 'end', LOCKED), [400, 1000]);
});

test('typedPosition accepts a limit as it is shown, and nothing further', () => {
    const range = [0, 1719930]; // 39.0007 s, shown as 0:39.001
    assert.equal(core.typedPosition(12.5, RATE, range), 551250);
    assert.equal(core.typedPosition(core.parseTime(core.formatTime(range[1] / RATE)), RATE, range), range[1]);
    assert.equal(core.typedPosition(39.003, RATE, range), null);
    assert.equal(core.typedPosition(1, RATE, [2 * RATE, 3 * RATE]), null);
});

test('edgeScroll is still in the middle and faster towards the edges', () => {
    assert.equal(core.edgeScroll(500, 1000, 50), 0);
    assert.equal(core.edgeScroll(25, 1000, 50), -0.5);
    assert.equal(core.edgeScroll(-300, 1000, 50), -1);
    assert.equal(core.edgeScroll(975, 1000, 50), 0.5);
    assert.equal(core.edgeScroll(1300, 1000, 50), 1);
});

test('rulerStep gives round numbers wide enough for a label', () => {
    for (const secondsPerPixel of [0.00002, 0.0005, 0.001, 0.0055, 0.02, 0.4, 2]) {
        const step = core.rulerStep(secondsPerPixel, 70);
        assert.ok(step / secondsPerPixel >= 69.9, String(secondsPerPixel));
        assert.ok(step / secondsPerPixel <= 70 * 2.6, String(secondsPerPixel));
    }

    assert.equal(core.rulerStep(6 / 1000, 70), 0.5);
});

const LOOP = { start: 10 * RATE, end: 40 * RATE };
const LISTEN = { total: 60 * RATE, before: 3 * RATE, after: 3 * RATE };

test('the transition plays the end of the loop, jumps once, then plays its start', () => {
    const plan = core.previewPlan('transition', LOOP, LISTEN);
    assert.equal(plan.from, 37 * RATE);
    assert.equal(plan.length, 6 * RATE);
    assert.equal(core.planPosition(plan, 0), 37 * RATE);
    assert.equal(core.planPosition(plan, 3 * RATE - 1), 40 * RATE - 1);
    assert.equal(core.planPosition(plan, 3 * RATE), 10 * RATE);
    assert.equal(core.planPosition(plan, 6 * RATE - 1), 13 * RATE - 1);
    assert.equal(core.planPosition(plan, 6 * RATE), null);
});

test('the loop goes on forever', () => {
    const plan = core.previewPlan('loop', LOOP, LISTEN);
    assert.equal(plan.length, Infinity);
    assert.equal(core.planPosition(plan, 33 * RATE), 10 * RATE);
    assert.equal(core.planPosition(plan, (3 + 30 * 7 + 5) * RATE), 15 * RATE);
});

test('listening around a marker does not jump, and stays in the track', () => {
    const plan = core.previewPlan('end', LOOP, LISTEN);
    assert.deepEqual([plan.from, plan.length, plan.loopEnd], [37 * RATE, 6 * RATE, null]);
    assert.equal(core.planPosition(plan, 4 * RATE), 41 * RATE);
    const early = core.previewPlan('start', { start: RATE, end: 59 * RATE }, LISTEN);
    assert.deepEqual([early.from, early.length], [0, 4 * RATE]);
    const late = core.previewPlan('end', { start: RATE, end: 59 * RATE }, LISTEN);
    assert.deepEqual([late.from, late.length], [56 * RATE, 4 * RATE]);
});

test('listening from a point loops when it is before B, or plays to the end of the track', () => {
    const inside = core.previewPlan('from', LOOP, Object.assign({ from: 5 * RATE }, LISTEN));
    assert.deepEqual([inside.from, inside.length, inside.loopEnd], [5 * RATE, Infinity, 40 * RATE]);
    const after = core.previewPlan('from', LOOP, Object.assign({ from: 50 * RATE }, LISTEN));
    assert.deepEqual([after.from, after.length, after.loopEnd], [50 * RATE, 10 * RATE, null]);
});

test('a loop end slightly past the decoded audio is brought back to it', () => {
    const plan = core.previewPlan('transition', { start: RATE, end: 60 * RATE + 529 }, LISTEN);
    assert.equal(plan.loopEnd, 60 * RATE);
    assert.equal(plan.from, 57 * RATE);
});

/** What the waveform needs of an AudioBuffer. */
function audioBuffer(...channels) {
    return {
        length: channels[0].length,
        numberOfChannels: channels.length,
        copyFromChannel: (to, channel, from) => to.set(channels[channel].subarray(from, from + to.length))
    };
}

test('waveColumns finds the same extremes from the samples and from the blocks', () => {
    const left = new Float32Array(100000);
    const right = new Float32Array(100000);
    for (let i = 0; i < left.length; i++) {
        left[i] = Math.sin(i / 7) * 0.5;
        right[i] = i === 51234 ? -0.9 : 0;
    }

    const summary = core.summarize(audioBuffer(left, right));
    assert.ok(Math.abs(summary.peak - 0.9) < 1e-6);
    for (const spp of [100, 512, 1000]) {
        const columns = core.waveColumns(summary, 0, spp, Math.ceil(left.length / spp));
        assert.ok(Math.abs(Math.min(...columns.min) + 0.9) < 1e-6, String(spp));
        assert.ok(Math.abs(Math.max(...columns.max) - 0.5) < 1e-3, String(spp));
        assert.ok(columns.rms[3] > 0.2 && columns.rms[3] < 0.3, String(spp));
    }
});

test('waveColumns is empty outside the track, and a column does not depend on the view', () => {
    const samples = Float32Array.from({ length: 1000 }, (_, i) => i / 1000);
    const summary = core.summarize(audioBuffer(samples));
    const columns = core.waveColumns(summary, -2, 100, 14);
    assert.ok(Number.isNaN(columns.min[1]));
    assert.ok(Number.isNaN(columns.min[12]));
    assert.equal(columns.min[2], 0);
    assert.equal(core.waveColumns(summary, 3, 100, 1).max[0], columns.max[5]);
});

test('a loop exported then imported is the same', () => {
    const doc = core.exportDocument({ id: 'auto-1-2', name: 'Main', start: 352800, end: 1764000, xfadeMs: 40, source: 'auto', score: 0.97, status: 'suggested' }, RATE);
    assert.deepEqual(doc, { version: 1, sampleRate: RATE, loops: [
        { id: 'auto-1-2', name: 'Main', start: 352800, end: 1764000, xfadeMs: 40, source: 'auto', score: 0.97, status: 'suggested' }] });
    const back = core.importDocument(JSON.stringify(doc), RATE, 60 * RATE);
    assert.equal(back.rescaled, false);
    assert.deepEqual(back.loops, [{ name: 'Main', start: 352800, end: 1764000, xfadeMs: 40 }]);
});

test('importDocument rescales, and assumes the rate of the track when there is none', () => {
    const text = JSON.stringify({ version: 1, sampleRate: 48000, loops: [{ start: 48000, end: 480000 }] });
    const back = core.importDocument(text, RATE, 60 * RATE);
    assert.equal(back.rescaled, true);
    assert.deepEqual([back.loops[0].start, back.loops[0].end], [44100, 441000]);
    assert.equal(core.importDocument('{"loops":[{"start":1,"end":50000}]}', RATE, 60 * RATE).loops[0].end, 50000);
});

test('importDocument says what is wrong', () => {
    const code = (text) => {
        try {
            core.importDocument(text, RATE, 60 * RATE);
        } catch (e) {
            return e.code;
        }

        return 'none';
    };
    assert.equal(code('not json'), 'json');
    assert.equal(code('[1]'), 'json');
    assert.equal(code('{"version":2,"loops":[{"start":1,"end":2}]}'), 'version');
    assert.equal(code('{"version":1,"loops":[]}'), 'empty');
    assert.equal(code('{"version":1}'), 'empty');
    assert.equal(code('{"loops":[{"start":"1","end":2}]}'), 'empty');
    assert.equal(code('{"loops":[{"start":5,"end":2}]}'), 'range');
    assert.equal(code('{"loops":[{"start":5,"end":99999999}]}'), 'range');
    assert.equal(code(`{"loops":[{"start":5,"end":${60 * RATE + 4410}}]}`), 'none');
    assert.equal(code(`{"loops":[{"start":5,"end":${60 * RATE + 4411}}]}`), 'range');
    assert.equal(code('{"loops":[{"start":5,"end":44104}]}'), 'short');
    assert.equal(code('{"loops":[{"start":5,"end":44105}]}'), 'none');
});

test('importDocument keeps the usable loops only', () => {
    const back = core.importDocument('{"loops":[{"start":5,"end":2},{"start":5,"end":9},{"start":1,"end":50000,"name":" x ","default":true},null]}', RATE, 60 * RATE);
    assert.deepEqual(back.loops, [{ name: 'x', start: 1, end: 50000, xfadeMs: 0 }]);
});

test('cutName keeps 100 characters, and whole ones', () => {
    assert.equal(core.cutName('Main'), 'Main');
    assert.equal(core.cutName('x'.repeat(130)), 'x'.repeat(100));
    assert.equal(core.cutName('x'.repeat(98) + '🎵🎵'), 'x'.repeat(98) + '🎵');
    assert.equal(core.cutName('x'.repeat(99) + '🎵'), 'x'.repeat(99));
});

test('newLoopId follows the rule of the format', () => {
    assert.match(core.newLoopId(), /^[A-Za-z0-9_-]{1,64}$/);
    assert.notEqual(core.newLoopId(), core.newLoopId());
});
