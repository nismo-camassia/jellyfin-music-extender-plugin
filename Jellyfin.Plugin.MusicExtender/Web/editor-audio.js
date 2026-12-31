/*
 * Music Extender: the sound of the loop editor (issue #8). It loads a whole track in memory, already decoded, and plays
 * parts of it with the Web Audio API, which jumps from one sample to another without the gap of an <audio> element.
 */
(function () {
    'use strict';

    const core = window.MusicExtenderEditorCore;

    /** Decoded audio takes 4 bytes per sample and channel. Above this, a track is loaded in mono. */
    const MAX_STEREO_BYTES = 700e6;
    /** Very short fades when the sound starts and stops, to avoid a click. There is none at the jump of a loop. */
    const FADE_SECONDS = 0.008;
    /** Start slightly later than asked, so that the start is not missed. */
    const START_DELAY = 0.04;

    function headers(client) {
        const out = {};
        client.setRequestHeaders(out);
        return out;
    }

    /** Downloads a file, calling onProgress with the number of bytes received. */
    async function download(url, client, signal, onProgress) {
        const response = await fetch(url, { headers: headers(client), signal: signal });
        if (!response.ok) {
            throw new Error('HTTP ' + response.status);
        }

        const reader = response.body.getReader();
        const parts = [];
        let size = 0;
        for (;;) {
            const chunk = await reader.read();
            if (chunk.done) {
                break;
            }

            parts.push(chunk.value);
            size += chunk.value.length;
            onProgress(size);
        }

        // A Blob joins the parts without a second copy in the memory of the page.
        return new Blob(parts).arrayBuffer();
    }

    /**
     * Loads a track. Returns { buffer, exact }: exact is false when the browser decoded the original file itself.
     *
     * Jellyfin decodes the file with ffmpeg and sends FLAC: browsers cannot decode every format (ALAC), and the scanner
     * uses ffmpeg too, so the samples are numbered the same way. This route does not need the right to transcode.
     */
    async function load(options) {
        const client = options.client;
        const session = 'musicextender-' + core.newLoopId();
        const stream = 'Audio/' + options.itemId + '/stream';
        const mono = options.samples * 2 * 4 > MAX_STEREO_BYTES;
        try {
            const data = await download(client.getUrl(stream + '.flac', {
                audioCodec: 'flac',
                maxAudioChannels: mono ? 1 : 2,
                deviceId: client.deviceId(),
                // Must be new each time: Jellyfin answers with the file already made for a known session.
                playSessionId: session
            }), client, options.signal, options.onProgress);
            return { buffer: await options.context.decodeAudioData(data), exact: true };
        } catch (e) {
            if (options.signal.aborted) {
                throw e;
            }

            console.warn('[MusicExtender] no FLAC stream for ' + options.itemId + ', trying the original file', e);
        } finally {
            // Otherwise Jellyfin keeps the temporary file until its daily cleaning.
            fetch(client.getUrl('Videos/ActiveEncodings', { deviceId: client.deviceId(), playSessionId: session }), {
                method: 'DELETE', headers: headers(client), keepalive: true
            }).catch(function () { /* cleaned later */ });
        }

        const original = await download(client.getUrl(stream, { static: true }), client, options.signal, options.onProgress);
        return { buffer: await options.context.decodeAudioData(original), exact: false };
    }

    /** Plays the plans of editor-core.js. volume() is asked at each start, onStop is called when the sound ends by itself. */
    class Player {
        constructor(context, buffer, volume, onStop) {
            this.context = context;
            this.buffer = buffer;
            this.volume = volume;
            this.onStop = onStop;
            this.current = null;
        }

        get playing() {
            return this.current !== null;
        }

        play(plan) {
            this.stop();
            this.context.resume();
            this.current = Player.schedule(this.context, this.buffer, plan, this.context.currentTime + START_DELAY, this.volume());
            const started = this.current;
            started.source.onended = () => {
                if (this.current === started) {
                    this.current = null;
                    this.onStop();
                }
            };
        }

        stop() {
            const playing = this.current;
            if (!playing) {
                return;
            }

            this.current = null;
            const now = this.context.currentTime;
            playing.gain.gain.cancelScheduledValues(now);
            playing.gain.gain.setValueAtTime(playing.gain.gain.value, now);
            playing.gain.gain.linearRampToValueAtTime(0, now + FADE_SECONDS);
            playing.source.stop(now + FADE_SECONDS * 2);
        }

        /** The volume has changed. */
        followVolume() {
            if (this.current) {
                this.current.output.gain.setTargetAtTime(this.volume(), this.context.currentTime, FADE_SECONDS);
            }
        }

        /** The sample being heard, or null. */
        position() {
            if (!this.current) {
                return null;
            }

            const latency = this.context.outputLatency || this.context.baseLatency || 0;
            const elapsed = (this.context.currentTime - latency - this.current.when) * this.buffer.sampleRate;
            return core.planPosition(this.current.plan, elapsed);
        }

        /** Also used by the tests, with an OfflineAudioContext. */
        static schedule(context, buffer, plan, time, volume) {
            const rate = buffer.sampleRate;
            // On a whole sample, or the browser would interpolate every sample.
            const when = core.samplesToSeconds(Math.ceil(time * rate), rate);
            const source = context.createBufferSource();
            source.buffer = buffer;
            if (plan.loopEnd !== null) {
                source.loop = true;
                source.loopStart = core.samplesToSeconds(plan.loopStart, rate);
                source.loopEnd = core.samplesToSeconds(plan.loopEnd, rate);
            }

            // The volume is apart from the fades, so that each can change during the other.
            const output = context.createGain();
            output.gain.value = volume;
            output.connect(context.destination);
            const gain = context.createGain();
            gain.gain.setValueAtTime(0, when);
            gain.gain.linearRampToValueAtTime(1, when + FADE_SECONDS);
            source.connect(gain);
            gain.connect(output);
            source.start(when, core.samplesToSeconds(plan.from, rate));
            if (plan.length !== Infinity) {
                const end = when + plan.length / rate;
                gain.gain.setValueAtTime(1, Math.max(when + FADE_SECONDS, end - FADE_SECONDS));
                gain.gain.linearRampToValueAtTime(0, end);
                source.stop(end);
            }

            return { source: source, gain: gain, output: output, plan: plan, when: when };
        }
    }

    window.MusicExtenderEditorAudio = { load: load, Player: Player };
})();
