/*
 * Music Extender: the logic of the loop editor that needs neither the page nor the audio (issue #8).
 *
 * Every position is a whole number of samples. Times are only for display and typing.
 * Tested with "node --test tests/web/*.test.js".
 */
(function (root, factory) {
    'use strict';

    if (typeof module === 'object' && module.exports) {
        module.exports = factory();
    } else {
        root.MusicExtenderEditorCore = factory();
    }
})(typeof self === 'undefined' ? this : self, function () {
    'use strict';

    /** The player ignores shorter loops (MIN_LOOP_SECONDS in client.js). */
    const MIN_LOOP_SECONDS = 1;
    const FORMAT_VERSION = 1;
    /** Limit of the server. */
    const MAX_NAME_LENGTH = 100;

    function clamp(value, min, max) {
        return Math.min(Math.max(value, min), Math.max(min, max));
    }

    // ---------------------------------------------------------------- times

    /**
     * Reads "h:mm:ss.mmm", "m:ss.mmm" or plain seconds, with a dot or a comma.
     * Returns seconds, or null if the text is not a time.
     */
    function parseTime(text) {
        const parts = String(text === null || text === undefined ? '' : text).trim().replace(',', '.').split(':');
        const last = parts.pop();
        if (parts.length > 2 || !/^(\d+(\.\d*)?|\.\d+)$/.test(last) || !parts.every(function (p) { return /^\d+$/.test(p); })) {
            return null;
        }

        // Only the first number may go past 59: "90:00" is valid, "1:75" is not.
        if (parts.length > 0 && Number(last) >= 60 || parts.length > 1 && Number(parts[1]) >= 60) {
            return null;
        }

        return parts.reduce(function (total, p) { return (total + Number(p)) * 60; }, 0) + Number(last);
    }

    /** "m:ss.mmm", or "h:mm:ss.mmm" from one hour. */
    function formatTime(seconds, decimals) {
        const digits = decimals === undefined ? 3 : decimals;
        const unit = Math.pow(10, digits);
        // Round first, so that 59.9996 s gives 1:00.000 and not 0:60.000.
        const total = Math.round(Math.max(0, seconds) * unit);
        const whole = Math.floor(total / unit);
        const h = Math.floor(whole / 3600);
        const m = Math.floor(whole / 60) % 60;
        const s = whole % 60;
        return (h > 0 ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(s).padStart(2, '0')
            + (digits > 0 ? '.' + String(total % unit).padStart(digits, '0') : '');
    }

    /**
     * The time of a sample, for the Web Audio API. One sample in seven has no exact time: the browser must then find
     * a position just before the sample and not just after it, or Chrome plays one sample too many at the loop end.
     */
    function samplesToSeconds(sample, rate) {
        const t = sample / rate;
        return t * rate > sample ? t - t * Number.EPSILON / 2 : t;
    }

    // ---------------------------------------------------------------- beats

    /** Index of the first position >= value. */
    function lowerBound(positions, value) {
        let low = 0;
        let high = positions.length;
        while (low < high) {
            const middle = (low + high) >> 1;
            if (positions[middle] < value) {
                low = middle + 1;
            } else {
                high = middle;
            }
        }

        return low;
    }

    function nearestBeat(positions, value) {
        const i = lowerBound(positions, value);
        if (i === 0 || i < positions.length && positions[i] - value < value - positions[i - 1]) {
            return positions[i];
        }

        return positions[i - 1];
    }

    /** The beat after (direction 1) or before (-1) a position, or null if there is none. */
    function neighbourBeat(positions, value, direction) {
        let i = lowerBound(positions, value);
        if (direction < 0) {
            i--;
        } else if (positions[i] === value) {
            i++;
        }

        return i >= 0 && i < positions.length ? positions[i] : null;
    }

    /** The rank of a position among the beats, with a fraction between two of them, or null outside the beats. */
    function beatRank(positions, value) {
        const i = lowerBound(positions, value);
        if (positions[i] === value) {
            return i;
        }

        return i === 0 || i === positions.length ? null : i - 1 + (value - positions[i - 1]) / (positions[i] - positions[i - 1]);
    }

    /**
     * The beats sent by the server, at the sample rate of the audio: positions, and the bar number of those that start one.
     * Returns null if there are none.
     */
    function beatGrid(beats, rate) {
        if (!beats || !beats.Positions || beats.Positions.length === 0) {
            return null;
        }

        const bars = new Map();
        (beats.Downbeats || []).forEach(function (index, i) { bars.set(index, i + 1); });
        return {
            positions: beats.Positions.map(function (p) { return rescale(p, beats.SampleRate, rate); }),
            bars: bars
        };
    }

    // ---------------------------------------------------------------- moving the markers

    /** The last sample the server accepts as the end of a loop: Jellyfin only knows about how long a track is. */
    function furthestEnd(total, rate) {
        return total + Math.floor(rate / 10);
    }

    /**
     * Moves a marker ("start" or "end") as close as possible to a position.
     * options: total (samples in the track), minLength, locked (both markers move by the same distance).
     */
    function moveMarker(loop, which, position, options) {
        const target = Math.round(position);
        if (options.locked) {
            const delta = clamp(target - loop[which], -loop.start, options.total - loop.end);
            return { start: loop.start + delta, end: loop.end + delta };
        }

        const min = Math.min(options.minLength, options.total);
        return which === 'start'
            ? { start: clamp(target, 0, loop.end - min), end: loop.end }
            : { start: loop.start, end: clamp(target, loop.start + min, options.total) };
    }

    /** Moves a marker exactly to a position, a beat for example. Returns null if it is out of reach. */
    function moveMarkerTo(loop, which, position, options) {
        const moved = moveMarker(loop, which, position, options);
        return moved[which] === position ? moved : null;
    }

    /** Where a marker may go: [first, last] sample. */
    function markerRange(loop, which, options) {
        return [
            moveMarker(loop, which, 0, options)[which],
            moveMarker(loop, which, options.total, options)[which]
        ];
    }

    /**
     * The sample of a typed time, kept in a range [first, last], or null if it is out of it. The limits are shown rounded
     * to the millisecond, and a limit typed as it is shown must be accepted.
     */
    function typedPosition(seconds, rate, range) {
        const position = Math.round(seconds * rate);
        const rounding = Math.ceil(rate / 2000);
        return position < range[0] - rounding || position > range[1] + rounding ? null : clamp(position, range[0], range[1]);
    }

    // ---------------------------------------------------------------- view

    /** Speed of the automatic scrolling, from -1 to 1, when a marker is dragged near or past an edge of the view. */
    function edgeScroll(x, width, margin) {
        if (x < margin) {
            return -Math.min(1, (margin - x) / margin);
        }

        return x > width - margin ? Math.min(1, (x - width + margin) / margin) : 0;
    }

    /** Seconds between two labels of the time ruler: a round number that leaves each label at least minPixels. */
    function rulerStep(secondsPerPixel, minPixels) {
        const wanted = secondsPerPixel * minPixels;
        const steps = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600];
        if (wanted > 1) {
            return steps.find(function (s) { return s >= wanted; }) || 3600;
        }

        const power = Math.pow(10, Math.floor(Math.log10(wanted)));
        return [1, 2, 5, 10].map(function (s) { return s * power; }).find(function (s) { return s >= wanted * 0.999; });
    }

    // ---------------------------------------------------------------- listening

    /**
     * What to play, in samples: { from, length, loopStart, loopEnd }. length is Infinity when it goes on until stopped.
     * kind: "start" or "end" (around a marker), "transition" (once through the jump), "loop" (over and over, beginning
     * just before the jump), "from" (from options.from, then loops).
     */
    function previewPlan(kind, loop, options) {
        const total = options.total;
        const before = Math.round(options.before);
        const after = Math.round(options.after);
        // The positions of a file can go slightly past its last decoded sample.
        const loopEnd = Math.min(loop.end, total);
        const loopStart = Math.min(loop.start, loopEnd - 1);
        if (kind === 'start' || kind === 'end') {
            const marker = kind === 'start' ? loopStart : loopEnd;
            const first = Math.max(0, marker - before);
            return { from: first, length: Math.min(total, marker + after) - first, loopStart: null, loopEnd: null };
        }

        if (kind === 'from') {
            const from = clamp(Math.round(options.from), 0, total - 1);
            return from < loopEnd
                ? { from: from, length: Infinity, loopStart: loopStart, loopEnd: loopEnd }
                : { from: from, length: total - from, loopStart: null, loopEnd: null };
        }

        const from = Math.max(0, loopEnd - before);
        return {
            from: from,
            length: kind === 'transition' ? loopEnd - from + after : Infinity,
            loopStart: loopStart,
            loopEnd: loopEnd
        };
    }

    /** The sample heard after a number of samples of a plan, or null once it is over. */
    function planPosition(plan, elapsed) {
        if (elapsed < 0) {
            return plan.from;
        }

        if (elapsed >= plan.length) {
            return null;
        }

        const position = plan.from + elapsed;
        return plan.loopEnd === null || position < plan.loopEnd
            ? position
            : plan.loopStart + (position - plan.loopEnd) % (plan.loopEnd - plan.loopStart);
    }

    // ---------------------------------------------------------------- waveform

    const BLOCK = 128;
    /** Blocks read at once. */
    const BLOCKS_READ = 512;

    /**
     * Reads parts of an AudioBuffer: read(from, to) returns one array per channel, used again by the next call.
     * Firefox empties the arrays of getChannelData() when the buffer is played, and copies the whole track to fill
     * them again; copyFromChannel() works at any time.
     */
    function reader(buffer) {
        const arrays = Array.from({ length: buffer.numberOfChannels }, () => new Float32Array(0));
        return function (from, to) {
            return arrays.map(function (array, channel) {
                const large = array.length < to - from ? arrays[channel] = new Float32Array(to - from) : array;
                const part = large.subarray(0, to - from);
                buffer.copyFromChannel(part, channel, from);
                return part;
            });
        };
    }

    /** Lowest, highest and mean square values of each block of samples, all channels together, to draw long parts fast. */
    function summarize(buffer) {
        const read = reader(buffer);
        const length = buffer.length;
        const count = Math.ceil(length / BLOCK);
        const min = new Float32Array(count);
        const max = new Float32Array(count);
        const square = new Float32Array(count);
        let peak = 0;
        let channels;
        for (let b = 0; b < count; b++) {
            const inPart = b % BLOCKS_READ;
            if (inPart === 0) {
                channels = read(b * BLOCK, Math.min(length, (b + BLOCKS_READ) * BLOCK));
            }

            const from = inPart * BLOCK;
            const to = Math.min(channels[0].length, from + BLOCK);
            let low = Infinity;
            let high = -Infinity;
            let sum = 0;
            for (const samples of channels) {
                for (let i = from; i < to; i++) {
                    const v = samples[i];
                    low = v < low ? v : low;
                    high = v > high ? v : high;
                    sum += v * v;
                }
            }

            min[b] = low;
            max[b] = high;
            square[b] = sum / ((to - from) * channels.length);
            peak = Math.max(peak, -low, high);
        }

        return { read: read, length: length, min: min, max: max, square: square, peak: peak };
    }

    /**
     * The columns of a waveform: column i covers samplesPerColumn samples from (first + i) * samplesPerColumn, so
     * a column keeps its shape when the view scrolls. Returns { min, max, rms }, NaN outside the track.
     */
    function waveColumns(summary, first, samplesPerColumn, count) {
        const out = { min: new Float32Array(count), max: new Float32Array(count), rms: new Float32Array(count) };
        const useBlocks = samplesPerColumn >= BLOCK * 4;
        const origin = clamp(Math.floor(first * samplesPerColumn), 0, summary.length);
        const channels = useBlocks ? null : summary.read(origin, clamp(Math.ceil((first + count) * samplesPerColumn) + 1, origin, summary.length));
        for (let c = 0; c < count; c++) {
            const from = Math.max(0, Math.floor((first + c) * samplesPerColumn));
            const to = Math.min(summary.length, Math.max(from + 1, Math.floor((first + c + 1) * samplesPerColumn)));
            if (first + c < 0 || from >= to) {
                out.min[c] = out.max[c] = out.rms[c] = NaN;
                continue;
            }

            let low = Infinity;
            let high = -Infinity;
            let sum = 0;
            let n = 0;
            if (useBlocks) {
                const lastBlock = Math.max(Math.floor(from / BLOCK) + 1, Math.floor(to / BLOCK));
                for (let b = Math.floor(from / BLOCK); b < lastBlock; b++, n++) {
                    low = Math.min(low, summary.min[b]);
                    high = Math.max(high, summary.max[b]);
                    sum += summary.square[b];
                }
            } else {
                for (const samples of channels) {
                    for (let i = from - origin; i < to - origin; i++, n++) {
                        const v = samples[i];
                        low = v < low ? v : low;
                        high = v > high ? v : high;
                        sum += v * v;
                    }
                }
            }

            out.min[c] = low;
            out.max[c] = high;
            out.rms[c] = Math.sqrt(sum / n);
        }

        return out;
    }

    // ---------------------------------------------------------------- JSON documents (docs/loop-format.md)

    function rescale(position, fromRate, toRate) {
        return fromRate > 0 && toRate > 0 && fromRate !== toRate ? Math.round(position * toRate / fromRate) : position;
    }

    /** loop: { id, name, start, end, xfadeMs, source, score, status }. */
    function exportDocument(loop, rate) {
        const out = { id: loop.id };
        if (loop.name) {
            out.name = loop.name;
        }

        out.start = loop.start;
        out.end = loop.end;
        out.xfadeMs = loop.xfadeMs || 0;
        out.source = loop.source || 'manual';
        if (out.source === 'auto' && typeof loop.score === 'number') {
            out.score = loop.score;
        }

        if (loop.status && loop.status !== 'accepted') {
            out.status = loop.status;
        }

        return { version: FORMAT_VERSION, sampleRate: rate, loops: [out] };
    }

    /** A name as short as the server wants it, not cut in the middle of a character. */
    function cutName(name) {
        return name.slice(0, MAX_NAME_LENGTH).replace(/[\uD800-\uDBFF]$/, '');
    }

    /** Whether a loop is too short for the player, which then ignores it. */
    function isTooShort(start, end, rate) {
        return end - start < MIN_LOOP_SECONDS * rate;
    }

    /**
     * Reads the loops of a document for a track. Returns { loops: [{ name, start, end, xfadeMs }], sampleRate (of the
     * document), rescaled }.
     * Throws an Error whose code is "json", "version", "empty" (no loop), "range" (no loop fits in the track) or "short"
     * (those that do would never be played).
     */
    function importDocument(text, rate, total) {
        function fail(code) {
            const error = new Error('Loop document refused: ' + code);
            error.code = code;
            throw error;
        }

        let doc;
        try {
            doc = JSON.parse(String(text).replace(/^\uFEFF/, ''));
        } catch (e) {
            fail('json');
        }

        if (!doc || typeof doc !== 'object' || Array.isArray(doc)) {
            fail('json');
        }

        if (doc.version !== undefined && !(doc.version <= FORMAT_VERSION)) {
            fail('version');
        }

        const loops = (Array.isArray(doc.loops) ? doc.loops : []).filter(function (l) {
            return l && Number.isInteger(l.start) && Number.isInteger(l.end);
        });
        if (loops.length === 0) {
            fail('empty');
        }

        const from = doc.sampleRate > 0 ? doc.sampleRate : rate;
        const inTrack = loops.map(function (l) {
            return {
                name: typeof l.name === 'string' ? cutName(l.name.trim()) : '',
                start: rescale(l.start, from, rate),
                end: rescale(l.end, from, rate),
                xfadeMs: Number.isInteger(l.xfadeMs) ? clamp(l.xfadeMs, 0, 10000) : 0
            };
        }).filter(function (l) {
            // Same tolerance as the server.
            return l.start >= 0 && l.end > l.start && l.end <= furthestEnd(total, rate);
        });
        if (inTrack.length === 0) {
            fail('range');
        }

        const usable = inTrack.filter(function (l) { return !isTooShort(l.start, l.end, rate); });
        if (usable.length === 0) {
            fail('short');
        }

        return { loops: usable, sampleRate: from, rescaled: from !== rate };
    }

    /** An id for a loop created here. The random part avoids a clash between two people working at the same time. */
    function newLoopId() {
        return 'user-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 8);
    }

    return {
        MIN_LOOP_SECONDS: MIN_LOOP_SECONDS,
        clamp: clamp,
        parseTime: parseTime,
        formatTime: formatTime,
        samplesToSeconds: samplesToSeconds,
        nearestBeat: nearestBeat,
        neighbourBeat: neighbourBeat,
        beatRank: beatRank,
        lowerBound: lowerBound,
        beatGrid: beatGrid,
        furthestEnd: furthestEnd,
        moveMarker: moveMarker,
        moveMarkerTo: moveMarkerTo,
        markerRange: markerRange,
        typedPosition: typedPosition,
        edgeScroll: edgeScroll,
        rulerStep: rulerStep,
        previewPlan: previewPlan,
        planPosition: planPosition,
        summarize: summarize,
        waveColumns: waveColumns,
        rescale: rescale,
        cutName: cutName,
        isTooShort: isTooShort,
        exportDocument: exportDocument,
        importDocument: importDocument,
        newLoopId: newLoopId
    };
});
