/*
 * Music Extender: the loop editor (issue #8), opened by "Customize…" in the menu of client.js, which loads it on demand.
 *
 * A dialog with two views: the loops of a track, then the editor of one of them. The other files of the editor hold
 * the calculations (editor-core.js), the sound (editor-audio.js), the waveforms (editor-wave.js), the texts
 * (editor-strings.js) and the style (editor.css).
 */
(function () {
    'use strict';

    const core = window.MusicExtenderEditorCore;
    const sound = window.MusicExtenderEditorAudio;
    const wave = window.MusicExtenderEditorWave;
    const strings = window.MusicExtenderEditorStrings;

    /** Seconds played before and after a marker or the jump. The default view shows as much. */
    const LISTEN_SECONDS = 3;
    const DEFAULT_SPAN = LISTEN_SECONDS * 2;
    const MIN_SPAN = 0.01;
    const MAX_SPAN = 60;
    /** Two presses closer than this, in time and place, are a double click, or a double tap. */
    const DOUBLE_PRESS_MS = 500;
    const DOUBLE_PRESS_PIXELS = 40;
    const MAGNET_KEY = 'musicExtender.magnet';
    const MARKERS = ['start', 'end'];

    // ---------------------------------------------------------------- page elements

    /** Creates an element. Attributes: "text", "on<Event>" for listeners, DOM properties and attributes; null is skipped. */
    function h(tag, attributes, children) {
        const el = document.createElement(tag);
        Object.keys(attributes || {}).forEach(function (name) {
            const value = attributes[name];
            if (value === null || value === undefined) {
                return;
            }

            if (name === 'text') {
                el.textContent = value;
            } else if (name.startsWith('on')) {
                el.addEventListener(name.slice(2).toLowerCase(), value);
            } else if (name in el && typeof value !== 'string') {
                el[name] = value;
            } else {
                el.setAttribute(name, value);
            }
        });
        (children || []).forEach(function (child) {
            if (child) {
                el.appendChild(child);
            }
        });
        return el;
    }

    function icon(name) {
        return h('span', { class: 'material-icons ' + name, 'aria-hidden': 'true' });
    }

    /** The magnet, which the icon font of Jellyfin does not have. */
    function magnetIcon() {
        const span = h('span', { class: 'mxeMagnetIcon', 'aria-hidden': 'true' });
        span.innerHTML = '<svg viewBox="0 0 24 24"><path d="M4 9h5v5a3 3 0 0 0 6 0V9h5v5a8 8 0 0 1-16 0zM4 3h5v4H4zM15 3h5v4h-5z"/></svg>';
        return span;
    }

    function iconButton(name, title, onClick, extraClass) {
        return h('button', {
            type: 'button', class: 'paper-icon-button-light ' + (extraClass || ''), title: title, 'aria-label': title, onClick: onClick
        }, [icon(name)]);
    }

    /** kind: "raised", "raised button-submit" (main action), "raised button-delete" or "mxeFlat" (without background). */
    function button(kind, iconName, label, title, onClick) {
        return h('button', { type: 'button', class: 'emby-button mxeButton ' + kind, title: title || null, onClick: onClick }, [
            typeof iconName === 'string' ? icon(iconName) : iconName,
            h('span', { class: 'mxeLabel', text: label })
        ]);
    }

    function otherMarker(which) {
        return which === 'start' ? 'end' : 'start';
    }

    /** What is edited of a loop of the server. */
    function draftOf(loop) {
        return { id: loop.Id, name: loop.Name || '', start: loop.Start, end: loop.End, xfadeMs: loop.XfadeMs, isDefault: loop.IsDefault };
    }

    function setLabel(btn, iconName, label) {
        btn.querySelector('.material-icons').className = 'material-icons ' + iconName;
        btn.querySelector('.mxeLabel').textContent = label;
    }

    function readMagnet() {
        try {
            return localStorage.getItem(MAGNET_KEY) === '1';
        } catch (e) {
            return false;
        }
    }

    function writeMagnet(on) {
        try {
            localStorage.setItem(MAGNET_KEY, on ? '1' : '0');
        } catch (e) { /* private mode */ }
    }

    // ---------------------------------------------------------------- the dialog

    /**
     * host: { client, itemId, language, media() (the audio element of the player), onTrack(itemId, track) (called with the
     * loops each time they are read or changed), onClose(), press: { x, y } (where the user clicked to open the dialog) }.
     */
    class Editor {
        constructor(host) {
            this.host = host;
            this.t = strings[host.language] || strings.en;
            this.closed = false;
            this.view = null;           // "list" or "edit"
            this.track = null;          // TrackLoopsDto
            this.item = null;           // Jellyfin's item, for the title
            this.canEdit = false;
            this.grid = null;           // beats
            this.sound = null;          // { state, bytes, abort, context, buffer, summary, player, exact, promise }
            this.playing = null;        // { kind, loop, id }: what is heard, or will be once the sound is ready
            this.resumePlayer = false;  // the player was paused by the editor
            this.magnet = readMagnet();
            this.busy = false;
            this.abort = new AbortController();
            this.messageTimer = 0;
            this.replayTimer = 0;
            this.frame = 0;
            // The last press of a pointer in the dialog, or the one that opened it.
            this.press = { x: host.press.x, y: host.press.y, time: performance.now(), ignored: true };
            this.renewed = 0;           // when the buttons were last replaced by others
            this.tabbed = false;        // the focus was moved with the Tab key, not with a pointer

            this.build();
            this.enterHistory();
            this.load();
        }

        // ------------------------------------------------------------ frame

        build() {
            this.header = h('div', { class: 'formDialogHeader mxeHeader' });
            this.body = h('div', { class: 'mxeBody' });
            this.footer = h('div', { class: 'mxeFooter' });
            this.message = h('div', { class: 'mxeMessage', role: 'status', 'aria-live': 'polite' });
            this.dialog = h('div', {
                class: 'dialog formDialog opened mxeDialog', role: 'dialog', 'aria-modal': 'true', 'aria-label': this.t.title, tabIndex: -1
            }, [this.header, this.body, this.footer]);
            this.backdrop = h('div', { class: 'dialogBackdrop dialogBackdropOpened' });
            this.root = h('div', { class: 'dialogContainer musicExtenderEditor' }, [this.dialog]);
            ['pointerdown', 'click'].forEach((name) => {
                this.root.addEventListener(name, (e) => this.filterPress(e), true);
            });
            this.root.addEventListener('pointerdown', (e) => {
                if (e.target === this.root) {
                    e.preventDefault();
                    this.leave(() => this.close());
                }
            });

            // Nothing typed or pressed here may reach the shortcuts of jellyfin-web, which listen higher in the page.
            ['keydown', 'keyup', 'keypress', 'click', 'wheel', 'contextmenu'].forEach((name) => {
                this.root.addEventListener(name, function (e) { e.stopPropagation(); });
            });
            this.onKey = (e) => this.key(e);
            this.onFocus = (e) => {
                if (!this.root.contains(e.target) && e.target !== document && e.target !== window) {
                    this.dialog.focus({ preventScroll: true });
                }
            };
            this.onMediaPlay = () => {
                // The player was started from elsewhere (keyboard, phone): do not play over it, nor touch it later.
                this.resumePlayer = false;
                this.stop();
            };
            this.onVolume = () => {
                if (this.sound && this.sound.player) {
                    this.sound.player.followVolume();
                }
            };
            this.onUnload = (e) => {
                if (this.changed()) {
                    e.preventDefault();
                    e.returnValue = '';
                }
            };
            window.addEventListener('keydown', this.onKey, true);
            window.addEventListener('beforeunload', this.onUnload);
            document.addEventListener('focusin', this.onFocus, true);
            document.addEventListener('play', this.onMediaPlay, true);
            document.addEventListener('volumechange', this.onVolume, true);

            this.opener = document.activeElement;
            document.body.appendChild(this.backdrop);
            document.body.appendChild(this.root);
            this.dialog.focus();
        }

        /**
         * The second press of a double click must not reach what has just taken the place of the button pressed first:
         * "Reject" where "Restore" was, the waveform where the list was…
         */
        filterPress(e) {
            const last = this.press;
            const now = performance.now();
            if (e.type === 'pointerdown') {
                const isDouble = now - last.time < DOUBLE_PRESS_MS
                    && Math.hypot(e.clientX - last.x, e.clientY - last.y) < DOUBLE_PRESS_PIXELS;
                this.press = { x: e.clientX, y: e.clientY, time: now, ignored: isDouble && (last.ignored || this.renewed > last.time) };
                this.tabbed = false;
            }

            // The click of an ignored press is ignored too, but not one from the keyboard (detail is 0).
            if (this.press.ignored && (e.type === 'pointerdown' || e.detail > 0 && now - last.time < DOUBLE_PRESS_MS)) {
                e.preventDefault();
                e.stopImmediatePropagation();
            }
        }

        /** Like the dialogs of jellyfin-web: the back button of the browser, or of the phone, closes the dialog. */
        enterHistory() {
            history.pushState(Object.assign({}, history.state, { musicExtender: true }), '');
            this.address = location.href;
            this.onPopState = () => {
                if (this.closed) {
                    return;
                }

                if (location.href !== this.address) {
                    this.close(true); // somewhere else in Jellyfin
                    return;
                }

                // The entry is gone: put it back while the dialog stays open.
                history.pushState(Object.assign({}, history.state, { musicExtender: true }), '');
                this.back();
            };
            window.addEventListener('popstate', this.onPopState);
        }

        close(moved) {
            if (this.closed) {
                return;
            }

            this.closed = true;
            this.stop();
            this.abort.abort();
            this.dropSound();
            this.dropLanes();
            cancelAnimationFrame(this.frame);
            clearTimeout(this.messageTimer);
            clearTimeout(this.replayTimer);
            window.removeEventListener('keydown', this.onKey, true);
            window.removeEventListener('beforeunload', this.onUnload);
            window.removeEventListener('popstate', this.onPopState);
            document.removeEventListener('focusin', this.onFocus, true);
            document.removeEventListener('play', this.onMediaPlay, true);
            document.removeEventListener('volumechange', this.onVolume, true);
            this.root.remove();
            this.backdrop.remove();
            if (!moved && history.state && history.state.musicExtender) {
                history.back();
            }

            const media = this.host.media();
            if (this.resumePlayer && media && media.paused) {
                media.play().catch(function () { /* the browser refused: the user can press play */ });
            }

            if (this.opener && this.opener.isConnected) {
                this.opener.focus({ preventScroll: true });
            }

            this.host.onClose();
        }

        /** Escape and the back button: from the editor to the list, from the list to the player. */
        back() {
            if (this.question) {
                this.question.cancel();
            } else if (this.view === 'edit') {
                this.leave(() => this.showList());
            } else {
                this.close();
            }
        }

        /** Runs an action that forgets the changes in progress, once the user agrees. */
        async leave(action) {
            if (this.question) {
                return;
            }

            if (this.changed()) {
                const answer = await this.ask(this.t.leave, this.t.leaveText, [
                    { label: this.t.discard, kind: 'raised', value: 'discard' },
                    { label: this.t.keepEditing, kind: 'raised button-submit', value: null }
                ]);
                if (answer !== 'discard') {
                    return;
                }
            }

            action();
        }

        /** Shows a question over the dialog. Resolves to the value of the chosen answer, null if cancelled. */
        ask(title, text, answers) {
            const previous = document.activeElement;
            return new Promise((resolve) => {
                const done = (value) => {
                    this.renewed = performance.now();
                    this.question.element.remove();
                    this.question = null;
                    if (!this.closed && previous && previous.isConnected) {
                        previous.focus({ preventScroll: true });
                    }

                    resolve(value);
                };
                const buttons = answers.map(function (a) {
                    return h('button', { type: 'button', class: 'emby-button mxeButton ' + a.kind, text: a.label, onClick: function () { done(a.value); } });
                });
                const box = h('div', { class: 'mxeQuestion', role: 'alertdialog', 'aria-modal': 'true', 'aria-label': title }, [
                    h('div', { class: 'mxeQuestionBox' }, [
                        h('h3', { text: title }),
                        text ? h('p', { text: text }) : null,
                        h('div', { class: 'mxeAnswers' + (answers.length > 2 ? ' mxeAnswersList' : '') }, buttons)
                    ])
                ]);
                this.renewed = performance.now();
                this.question = { element: box, cancel: function () { done(null); } };
                this.dialog.appendChild(box);
                buttons[buttons.length - 1].focus();
            });
        }

        /** Asks before losing something for good. */
        async confirm(title, text, action) {
            return await this.ask(title, text, [
                { label: this.t.cancel, kind: 'raised', value: null },
                { label: action, kind: 'raised button-delete', value: true }
            ]) === true;
        }

        /** A line at the bottom of the dialog. Errors stay until the next message. */
        say(text, isError) {
            clearTimeout(this.messageTimer);
            this.message.textContent = text || '';
            this.message.classList.toggle('mxeError', !!isError);
            if (text && !isError) {
                this.messageTimer = setTimeout(() => this.say(''), 7000);
            }
        }

        setHeader(title, subtitle, canGoBack) {
            this.header.replaceChildren(...[
                canGoBack ? iconButton('arrow_back', this.t.back, () => this.back(), 'mxeBack') : null,
                h('div', { class: 'mxeTitles' }, [title, subtitle]),
                iconButton('close', this.t.close, () => this.leave(() => this.close()))
            ].filter(Boolean));
        }

        trackTitle() {
            const artists = this.item && (this.item.Artists || []).join(', ');
            return h('div', { class: 'secondaryText mxeTrack', text: this.item ? this.item.Name + (artists ? ' – ' + artists : '') : '' });
        }

        // ------------------------------------------------------------ server

        async request(method, path, body) {
            const client = this.host.client;
            const headers = {};
            client.setRequestHeaders(headers);
            if (body) {
                headers['Content-Type'] = 'application/json';
            }

            let response;
            try {
                response = await fetch(client.getUrl('MusicExtender/' + path), {
                    method: method, headers: headers, body: body ? JSON.stringify(body) : undefined
                });
            } catch (e) {
                throw new Error(this.t.offline);
            }

            if (response.ok) {
                return response.status === 204 ? null : response.json();
            }

            const known = { 403: this.t.forbidden, 404: this.t.missing }[response.status];
            throw Object.assign(new Error(known || await this.serverReason(response)), { status: response.status });
        }

        /** The explanation given by the server: a text, or a JSON object with "errors" (a list for each field), "detail" and "title". */
        async serverReason(response) {
            const text = await response.text().catch(function () { return ''; });
            let reason = text;
            try {
                const json = JSON.parse(text);
                reason = typeof json === 'string' ? json : Object.values(json.errors || {}).flat().join(' ') || json.detail || json.title;
            } catch (e) { /* plain text */ }
            return this.t.failed(response.status) + (reason && reason.length < 300 ? ' ' + reason : '');
        }

        loopPath(id) {
            return 'Items/' + this.host.itemId + '/Loops/' + encodeURIComponent(id);
        }

        async load() {
            this.setHeader(h('h3', { class: 'formDialogHeaderTitle', text: this.t.title }), null, false);
            this.body.replaceChildren(h('div', { class: 'mxeEmpty', text: this.t.loading }));
            this.footer.replaceChildren();
            const client = this.host.client;
            try {
                const answers = await Promise.all([
                    this.request('GET', 'Items/' + this.host.itemId + '/Loops'),
                    this.request('GET', 'ClientSettings'),
                    client.getItem(client.getCurrentUserId(), this.host.itemId).catch(function () { return null; })
                ]);
                if (this.closed) {
                    return;
                }

                this.canEdit = answers[1].CanEditLoops === true;
                this.item = answers[2];
                this.setTrack(answers[0]);
                if (!(this.track.SampleRate > 0 && this.track.TotalSamples > 0)) {
                    throw new Error(this.t.unknownLength);
                }

                this.showList();
                if (this.track.HasBeats) {
                    const beats = await this.request('GET', 'Items/' + this.host.itemId + '/Beats');
                    this.grid = core.beatGrid(beats, this.track.SampleRate);
                    this.refresh();
                }
            } catch (e) {
                if (this.closed || this.view) {
                    return; // without the beats, the rest still works
                }

                this.body.replaceChildren(h('div', { class: 'mxeEmpty' }, [
                    h('p', { text: e.message }),
                    button('raised', 'refresh', this.t.retry, null, () => this.load())
                ]));
            }
        }

        setTrack(track) {
            this.track = track;
            this.host.onTrack(this.host.itemId, track);
        }

        /** Runs a change on the server, one at a time. Returns false if it failed, after telling why. */
        async change(action) {
            if (this.busy) {
                return false;
            }

            this.busy = true;
            this.refresh();
            try {
                await action();
                return !this.closed;
            } catch (e) {
                console.warn('[MusicExtender]', e);
                this.say(e.message, true);
                return false;
            } finally {
                this.busy = false;
                this.refresh();
            }
        }

        async putLoop(loop, changes) {
            const body = Object.assign({
                // A name read from a file can be longer than what the server takes.
                Name: core.cutName(loop.Name || '') || null, Start: loop.Start, End: loop.End, XfadeMs: loop.XfadeMs, IsDefault: loop.IsDefault, Status: 'accepted'
            }, changes);
            this.setTrack(await this.request('PUT', this.loopPath(loop.Id), body));
        }

        /** Removes what Jellyfin holds of a loop, then reads those of the track again. */
        async deleteLoop(id) {
            try {
                await this.request('DELETE', this.loopPath(id));
            } catch (e) {
                // Already removed: a former try got that far, then lost the connection.
                if (e.status !== 404 && e.status !== 409) {
                    throw e;
                }
            }

            this.setTrack(await this.request('GET', 'Items/' + this.host.itemId + '/Loops'));
        }

        findLoop(id) {
            return this.track.Loops.find(function (l) { return l.Id === id; });
        }

        /** Whether a loop can be played. When none can, the next one to be saved is the one in use, whatever is asked. */
        hasPlayable() {
            return this.track.Loops.some(function (l) { return l.Status === 'accepted'; });
        }

        isTooShort(loop) {
            return core.isTooShort(loop.Start, loop.End, this.track.SampleRate);
        }

        defaultName(loop) {
            return this.t.loopNumber(this.track.Loops.indexOf(loop) + 1);
        }

        loopName(loop) {
            return loop.Name || this.defaultName(loop);
        }

        time(sample, decimals) {
            return core.formatTime(sample / this.track.SampleRate, decimals);
        }

        number(value, decimals) {
            return value.toLocaleString(this.host.language, { maximumFractionDigits: decimals || 0 });
        }

        // ------------------------------------------------------------ sound

        /** Loads the track once. The promise resolves to false if it could not be loaded, or if the dialog was closed. */
        loadSound() {
            if (this.sound && this.sound.state !== 'failed') {
                return this.sound.promise;
            }

            const rate = this.track.SampleRate;
            const s = this.sound = { state: 'loading', bytes: 0, abort: new AbortController(), exact: true };
            s.promise = (async () => {
                try {
                    // At the rate of the file: the browser then keeps its samples as they are.
                    s.context = new AudioContext({ sampleRate: rate });
                    const loaded = await sound.load({
                        client: this.host.client, itemId: this.host.itemId, samples: this.track.TotalSamples,
                        context: s.context, signal: s.abort.signal,
                        onProgress: (bytes) => {
                            s.bytes = bytes;
                            this.refreshSound();
                        }
                    });
                    if (s.abort.signal.aborted) {
                        return false;
                    }

                    s.buffer = loaded.buffer;
                    s.exact = loaded.exact;
                    s.summary = core.summarize(s.buffer);
                    s.player = new sound.Player(s.context, s.buffer, () => this.volume(), () => this.stop());
                    s.state = 'ready';
                } catch (e) {
                    if (s.abort.signal.aborted) {
                        return false;
                    }

                    console.warn('[MusicExtender] could not load the audio', e);
                    s.state = 'failed';
                    this.playing = null;
                    if (s.context) {
                        s.context.close();
                    }
                }

                this.refresh();
                return s.state === 'ready';
            })();
            this.refreshSound();
            return s.promise;
        }

        /** Frees the memory: a track of 8 minutes takes about 170 MB once decoded. */
        dropSound() {
            const s = this.sound;
            this.sound = null;
            if (s) {
                s.abort.abort();
                if (s.context && s.context.state !== 'closed') {
                    s.context.close();
                }

                s.buffer = s.summary = s.player = null;
            }
        }

        total() {
            return this.sound && this.sound.buffer ? this.sound.buffer.length : this.track.TotalSamples;
        }

        /** That of the player, which the previews take the place of. */
        volume() {
            const media = this.host.media();
            return !media ? 1 : media.muted ? 0 : media.volume;
        }

        /** Plays something, see previewPlan. id is that of the loop, for the list. */
        async listen(kind, loop, id, from) {
            const wanted = this.playing = { kind: kind, loop: loop, id: id };
            this.refreshPlaying();
            const loading = this.loadSound();
            if (this.sound.context) {
                this.sound.context.resume(); // now, while the browser knows that the user pressed something
            }

            if (!await loading || this.playing !== wanted) {
                return;
            }

            const media = this.host.media();
            if (media && !media.paused) {
                media.pause();
                this.resumePlayer = true;
            }

            this.startPlan(from);
        }

        startPlan(from) {
            const seconds = LISTEN_SECONDS * this.track.SampleRate;
            this.sound.player.play(core.previewPlan(this.playing.kind, this.playing.loop, {
                total: this.total(), before: seconds, after: seconds, from: from
            }));
            this.refreshPlaying();
            cancelAnimationFrame(this.frame);
            const follow = () => {
                if (this.playing && !this.closed) {
                    this.showPlayhead(this.sound.player.position());
                    this.frame = requestAnimationFrame(follow);
                }
            };
            follow();
        }

        stop() {
            this.playing = null;
            if (this.sound && this.sound.player) {
                this.sound.player.stop();
            }

            if (!this.closed) {
                this.showPlayhead(null);
                this.refreshPlaying();
            }
        }

        showPlayhead(sample) {
            if (this.view === 'edit') {
                this.lanes.start.showPlayhead(sample);
                this.lanes.end.showPlayhead(sample);
                this.overview.showPlayhead(sample);
            } else if (this.view === 'list') {
                this.rows.forEach((row) => {
                    const visible = sample !== null && this.playing && this.playing.id === row.id;
                    row.playhead.hidden = !visible;
                    if (visible) {
                        row.playhead.style.left = sample / this.total() * 100 + '%';
                    }
                });
            }
        }

        refresh() {
            if (this.closed) {
                return;
            }

            this.refreshSound();
            this.refreshPlaying();
            if (this.view === 'edit') {
                this.refreshLoop();
                this.refreshTools();
            } else if (this.view === 'list') {
                this.dialog.classList.toggle('mxeBusy', this.busy);
            }
        }

        refreshPlaying() {
            const waiting = !!this.playing && (!this.sound || this.sound.state !== 'ready');
            if (this.view === 'list') {
                this.rows.forEach((row) => {
                    const on = !!this.playing && this.playing.id === row.id;
                    row.play.firstChild.className = 'material-icons ' + (on ? waiting ? 'autorenew mxeSpin' : 'stop' : 'play_arrow');
                    row.play.title = on ? this.t.stop : this.t.hearTransition;
                    row.play.setAttribute('aria-label', row.play.title + ' – ' + row.name);
                    row.element.classList.toggle('mxePlayingRow', on);
                });
            } else if (this.view === 'edit') {
                Object.keys(this.playButtons).forEach((kind) => {
                    const p = this.playButtons[kind];
                    const on = !!this.playing && (this.playing.kind === kind || kind === 'loop' && this.playing.kind === 'from');
                    p.element.classList.toggle('mxeOn', on);
                    p.element.setAttribute('aria-pressed', String(on));
                    setLabel(p.element, on ? waiting ? 'autorenew mxeSpin' : 'stop' : p.icon, p.label);
                });
            }
        }

        refreshSound() {
            const s = this.sound;
            if (this.view === 'list') {
                if (s && s.state === 'failed') {
                    this.say(this.t.soundFailed, true);
                }

                return;
            }

            if (this.view !== 'edit' || !s) {
                return;
            }

            this.dialog.classList.toggle('mxeLoadingSound', s.state === 'loading');
            this.notice.hidden = s.state === 'ready' && s.exact;
            this.hint.hidden = !this.notice.hidden;
            if (s.state === 'loading') {
                this.notice.textContent = s.bytes > 1e6 ? this.t.preparingSize(this.number(s.bytes / 1e6)) : this.t.preparing;
            } else if (s.state === 'failed') {
                this.notice.replaceChildren(h('span', { text: this.t.soundFailed }), button('raised', 'refresh', this.t.retry, null, () => this.loadSound()));
            } else {
                this.notice.textContent = this.t.soundInexact;
            }

            this.notice.classList.toggle('mxeError', s.state === 'failed');
        }

        // ------------------------------------------------------------ view 1: the loops of the track

        showList(focusId) {
            const t = this.t;
            this.stop();
            this.dropLanes();
            this.view = 'list';
            this.renewed = performance.now();
            this.draft = null;
            this.rows = [];
            this.dialog.classList.remove('mxeEditing', 'mxeLoadingSound');
            this.dialog.classList.add('mxeListing');
            this.setHeader(h('h3', { class: 'formDialogHeaderTitle', text: t.title }), this.trackTitle(), false);

            const loops = this.track.Loops;
            const groups = [
                { loops: loops.filter(function (l) { return l.Status === 'accepted'; }) },
                { loops: loops.filter(function (l) { return l.Status === 'suggested'; }), title: t.suggestions, hint: t.suggestionsHint },
                { loops: loops.filter(function (l) { return l.Status === 'rejected'; }), title: t.rejected, hint: t.rejectedHint }
            ].filter(function (g) { return g.loops.length > 0; });

            const content = groups.map((group) => h('section', { class: 'mxeGroup' }, [
                group.title ? h('h4', { text: group.title }) : null,
                group.title ? h('p', { class: 'secondaryText', text: group.hint }) : null,
                h('div', {}, group.loops.map((loop) => this.row(loop)))
            ]));
            if (loops.length === 0) {
                content.push(h('div', { class: 'mxeEmpty' }, [
                    icon('repeat'),
                    h('h4', { text: t.none }),
                    h('p', { class: 'secondaryText', text: this.canEdit ? t.noneHint : t.noneReadOnly })
                ]));
            }

            this.body.replaceChildren(...content);
            this.footer.replaceChildren(...[
                this.message,
                this.canEdit ? button('raised', 'file_upload', t.importFile, t.importTitle, () => this.chooseFile()) : null,
                this.canEdit ? button('raised' + (loops.length === 0 ? ' button-submit' : ''), 'add', t.create, null, () => this.createLoop()) : null
            ].filter(Boolean));
            this.refreshPlaying();

            const target = this.rows.find(function (r) { return r.id === focusId; }) || this.rows[0];
            (target ? target.open : this.footer.querySelector('.button-submit') || this.dialog).focus({ preventScroll: true });
        }

        row(loop) {
            const t = this.t;
            const total = this.track.TotalSamples;
            const name = this.loopName(loop);
            const tickTitle = loop.IsDefault ? t.active : loop.Status === 'accepted' ? t.use : t.approveAndUse;
            const tick = h('button', {
                type: 'button', class: 'paper-icon-button-light mxeTick' + (loop.IsDefault ? ' mxeTicked' : ''), title: tickTitle,
                'aria-label': tickTitle + ' – ' + name, 'aria-pressed': String(loop.IsDefault),
                disabled: !this.canEdit && !loop.IsDefault || loop.Status === 'rejected',
                onClick: () => this.useLoop(loop)
            }, [icon(loop.IsDefault ? 'check_circle' : 'radio_button_unchecked')]);
            const open = h('button', { type: 'button', class: 'mxeOpen', 'aria-label': t.open(name), onClick: () => this.editLoop(loop) }, [
                h('span', { class: 'mxeName', text: name }),
                h('span', { class: 'secondaryText mxeTimes', text: this.time(loop.Start) + ' → ' + this.time(loop.End) }),
                h('span', { class: 'secondaryText mxeLength', text: this.time(loop.End - loop.Start) }),
                this.isTooShort(loop) ? h('span', { class: 'mxeShort', text: t.tooShort }) : null
            ]);
            const playhead = h('span', { class: 'mxePlayhead', hidden: true });
            const part = h('span', { class: 'mxePart' });
            part.style.left = loop.Start / total * 100 + '%';
            part.style.width = Math.max(0.5, (loop.End - loop.Start) / total * 100) + '%';
            const play = iconButton('play_arrow', t.hearTransition, () => {
                if (this.playing && this.playing.id === loop.Id) {
                    this.stop();
                } else {
                    this.listen('transition', { start: loop.Start, end: loop.End }, loop.Id);
                }
            }, 'mxePlay');
            const element = h('div', { class: 'mxeRow mxe-' + loop.Status + (loop.IsDefault ? ' mxeActive' : '') }, [
                tick, open,
                h('span', { class: 'mxeStrip', 'aria-hidden': 'true' }, [part, playhead]),
                h('span', { class: 'mxeScore secondaryText', title: typeof loop.Score === 'number' ? t.score(this.score(loop)) : null, text: this.score(loop) }),
                play,
                h('span', { class: 'material-icons chevron_right mxeChevron', 'aria-hidden': 'true' })
            ]);
            this.rows.push({ id: loop.Id, name: name, element: element, open: open, play: play, playhead: playhead });
            return element;
        }

        score(loop) {
            // Rounded down: only a perfect score is shown as 100 %.
            return typeof loop.Score === 'number'
                ? (Math.floor(loop.Score * 1000) / 1000).toLocaleString(this.host.language, { style: 'percent', maximumFractionDigits: 1 })
                : '';
        }

        async useLoop(loop) {
            if (loop.IsDefault || !this.canEdit) {
                return;
            }

            const name = this.loopName(loop);
            if (await this.change(() => this.putLoop(loop, { IsDefault: true }))) {
                if (this.view === 'list') { // or a file was imported meanwhile
                    this.showList(loop.Id);
                }

                this.say(this.t.nowUsed(name));
            }
        }

        // ------------------------------------------------------------ view 2: the editor

        editLoop(loop) {
            if (!this.busy) { // the loops are about to change
                this.showEditor(draftOf(loop), loop);
            }
        }

        createLoop() {
            if (this.busy) {
                return;
            }

            const total = this.track.TotalSamples;
            let start = Math.round(total * 0.1);
            let end = Math.round(total * 0.9);
            if (this.grid) {
                // On the first beat of a bar when they are known.
                const bars = this.grid.bars.size > 1 ? Array.from(this.grid.bars.keys(), (i) => this.grid.positions[i]) : this.grid.positions;
                const a = core.nearestBeat(bars, start);
                const b = core.nearestBeat(bars, end);
                if (b - a >= this.minLength()) {
                    start = a;
                    end = b;
                }
            }

            this.showEditor({ id: core.newLoopId(), name: '', start: start, end: end, xfadeMs: 0, isDefault: false }, null);
        }

        /** draft: what is being edited. loop: the loop as saved on the server, or null for a new one. */
        showEditor(draft, loop, isImported) {
            this.stop();
            this.dropLanes();
            this.view = 'edit';
            draft.isDefault = draft.isDefault || !this.hasPlayable();
            this.draft = draft;
            this.loop = loop;
            this.saved = isImported ? null : Object.assign({}, draft);
            this.moves = [];
            this.locked = false;
            this.following = null;
            this.active = 'start';
            this.span = DEFAULT_SPAN * this.track.SampleRate;
            this.centre = { start: draft.start, end: draft.end };
            this.say('');
            this.buildEditor();
            this.loadSound();
            this.refresh();
            this.playButtons.transition.element.focus({ preventScroll: true });
        }

        buildEditor() {
            const t = this.t;
            this.dialog.classList.remove('mxeListing');
            this.dialog.classList.add('mxeEditing');

            // Title
            this.nameInput = h('input', {
                type: 'text', class: 'mxeNameInput', maxLength: 100, spellcheck: false, autocomplete: 'off', 'aria-label': t.name,
                readOnly: !this.canEdit, size: 1,
                onInput: () => {
                    this.draft.name = this.nameInput.value;
                    this.nameBox.dataset.text = this.nameInput.value || this.nameInput.placeholder;
                    this.refreshActions();
                }
            });
            this.nameBox = h('div', { class: 'mxeNameBox' }, [this.nameInput]);
            this.showName();
            this.chip = h('span', { class: 'mxeChip' });
            this.setHeader(h('div', { class: 'mxeNameLine' }, [this.nameBox, this.chip]), this.trackTitle(), true);

            // Whole track
            this.overview = new wave.Overview({
                grab: () => this.remember(),
                drag: (which, sample) => this.drag(which, sample, true),
                drop: () => this.drop(),
                listen: (sample) => this.listenFrom(sample)
            });

            // Listening and tools
            const play = (kind, iconName, label, title, extraClass) => {
                const element = button(extraClass || 'raised', iconName, label, title, () => this.togglePreview(kind));
                this.playButtons[kind] = { element: element, icon: iconName, label: label };
                return element;
            };
            this.playButtons = {};
            this.lengthText = h('div', { class: 'mxeInfo' });
            this.magnetButton = h('button', { type: 'button', class: 'emby-button mxeButton mxeFlat', onClick: () => this.toggleMagnet() },
                [magnetIcon(), h('span', { class: 'mxeLabel', text: t.magnet })]);
            this.lockButton = button('mxeFlat', 'lock_open', t.lock, t.lockTitle, () => {
                this.locked = !this.locked;
                this.refresh();
            });
            this.undoButton = iconButton('undo', t.undo, () => this.undo(), 'mxeUndo');
            this.zoomText = h('button', { type: 'button', class: 'mxeZoom', title: t.zoomReset, onClick: () => this.setSpan(DEFAULT_SPAN * this.track.SampleRate) });
            this.zoomInButton = iconButton('zoom_in', t.zoomIn, () => this.zoom(0.5));
            this.zoomOutButton = iconButton('zoom_out', t.zoomOut, () => this.zoom(2));
            const tools = h('div', { class: 'mxeTools' }, [
                h('div', { class: 'mxeTransport' }, [
                    play('transition', 'play_arrow', t.transition, t.transitionTitle, 'raised button-submit'),
                    play('loop', 'repeat', t.loop, t.loopTitle)
                ]),
                this.lengthText,
                h('div', { class: 'mxeToggles' }, [this.magnetButton, this.lockButton, this.undoButton]),
                h('div', { class: 'mxeZoomTools' }, [this.zoomOutButton, this.zoomText, this.zoomInButton])
            ]);

            // The two lanes
            this.lanes = {};
            this.fields = {};
            const lanes = h('div', { class: 'mxeLanes' }, MARKERS.map((which) => this.buildLane(which, play)));
            this.notice = h('div', { class: 'mxeNotice', role: 'status', hidden: true });
            this.hint = h('div', { class: 'mxeHint', text: t.hint });
            this.body.replaceChildren(this.overview.element, tools, lanes, this.notice, this.hint);
            this.buildActions();
        }

        showName() {
            this.nameInput.value = this.draft.name;
            this.nameInput.placeholder = this.loop ? this.defaultName(this.loop) : this.t.newLoop;
            // The style gives the field the width of this text.
            this.nameBox.dataset.text = this.draft.name || this.nameInput.placeholder;
        }

        buildLane(which, play) {
            const t = this.t;
            const lane = new wave.Lane(which, {
                grab: () => this.remember(),
                drag: (sample) => this.drag(which, sample),
                drop: () => this.drop(),
                scroll: (samples) => {
                    this.centre[which] = core.clamp(this.centre[which] + samples, 0, this.total());
                    this.refreshLanes();
                },
                listen: (sample) => this.listenFrom(sample),
                zoom: (factor) => this.zoom(factor)
            });
            this.lanes[which] = lane;
            lane.marker.setAttribute('aria-label', t.markerLabel[which]);
            lane.marker.addEventListener('focus', () => this.activate(which));

            const time = h('input', {
                type: 'text', class: 'emby-input mxeTime', inputMode: 'decimal', autocomplete: 'off', spellcheck: false, 'aria-label': t.timeLabel[which],
                onFocus: () => {
                    this.activate(which);
                    time.select();
                },
                onInput: () => {
                    this.fields[which].typed = true;
                    this.refreshActions();
                },
                onBlur: () => this.applyTime(which)
            });
            const detail = h('div', { class: 'mxeDetail secondaryText', id: 'mxeDetail-' + which });
            time.setAttribute('aria-describedby', detail.id);
            const nudge = [
                this.holdButton('keyboard_double_arrow_left', () => this.step(which, -1)),
                this.holdButton('chevron_left', () => this.nudge(which, -0.001 * this.track.SampleRate)),
                this.holdButton('chevron_right', () => this.nudge(which, 0.001 * this.track.SampleRate)),
                this.holdButton('keyboard_double_arrow_right', () => this.step(which, 1))
            ];
            const centre = iconButton('center_focus_strong', t.centre, () => this.follow(which), 'mxeCentre');
            lane.element.appendChild(centre);
            const element = h('section', { class: 'mxeLane mxeLane-' + which, 'aria-label': t.markerLabel[which], onPointerdown: () => this.activate(which) }, [
                h('div', { class: 'mxeLaneHead' }, [
                    h('div', { class: 'mxeLaneTitle' }, [
                        h('span', { class: 'mxeFlag', text: which === 'start' ? 'A' : 'B' }),
                        h('span', { class: 'mxeLaneName', text: which === 'start' ? t.markerStart : t.markerEnd })
                    ]),
                    time, detail,
                    h('div', { class: 'mxeNudge' }, nudge),
                    play(which, 'play_arrow', t.around[which], t.aroundTitle[which])
                ]),
                lane.element
            ]);
            this.fields[which] = { element: element, time: time, detail: detail, nudge: nudge, centre: centre, typed: false, error: '' };
            return element;
        }

        /** A button whose action repeats while it is held. */
        holdButton(iconName, action) {
            let timer = 0;
            let done = false; // by the press: nothing is left to do for the click that follows
            const end = function () { clearTimeout(timer); };
            const btn = iconButton(iconName, '', (e) => {
                if (e.detail === 0 || !done) { // 0: from the keyboard
                    action();
                }
            });
            btn.addEventListener('pointerdown', (e) => {
                if (e.button !== 0) {
                    return;
                }

                document.activeElement.blur(); // takes what was typed in a time field into account first
                const repeat = () => {
                    done = true;
                    action();
                    timer = setTimeout(repeat, 70);
                };
                // A finger may be there to scroll the dialog: wait until it leaves the button, or stays on it.
                done = e.pointerType === 'mouse';
                if (done) {
                    action();
                }

                end();
                timer = setTimeout(repeat, 450);
            });
            ['pointerup', 'pointerleave', 'pointercancel'].forEach(function (name) { btn.addEventListener(name, end); });
            return btn;
        }

        buildActions() {
            const t = this.t;
            const loop = this.loop;
            this.renewed = performance.now();
            const left = [button('mxeFlat', 'file_download', t.exportFile, t.exportTitle, () => this.exportLoop())];
            if (!this.canEdit) {
                this.footer.replaceChildren(h('div', { class: 'mxeActions' }, left), this.message);
                if (!this.message.textContent) {
                    this.message.textContent = t.readOnly;
                }

                return;
            }

            left.unshift(button('mxeFlat', 'file_upload', t.importFile, t.importTitle, () => this.chooseFile()));
            const onlyHere = loop && loop.Origin === 'database' && !loop.OverridesFile;
            if (loop && loop.Status === 'rejected') {
                left.push(button('mxeFlat', 'restore', t.restore, t.restoreTitle, () => this.leave(() => this.restoreLoop())));
            } else if (loop && !onlyHere) {
                left.push(button('mxeFlat', 'block', t.reject, t.rejectTitle, () => this.rejectLoop()));
                if (loop.OverridesFile) {
                    left.push(button('mxeFlat', 'settings_backup_restore', t.original, t.originalTitle, () => this.undoEdits()));
                }
            }

            if (onlyHere) {
                left.push(button('mxeFlat', 'delete', t.remove, t.removeTitle, () => this.removeLoop()));
            }

            this.useBox = h('input', { type: 'checkbox', checked: this.draft.isDefault, onChange: () => {
                this.draft.isDefault = this.useBox.checked;
                this.refreshActions();
            } });
            this.useLabel = h('label', { class: 'mxeUse' }, [this.useBox, h('span', { text: t.useForPlayback })]);
            this.copyButton = loop ? button('raised', 'content_copy', t.copy, null, () => this.save(true)) : null;
            // Saving makes a loop playable: say so when it was not.
            const saveLabel = !loop ? t.save : loop.Status === 'accepted' ? t.update : t.approve;
            this.saveButton = button('raised button-submit', 'check', saveLabel, null, () => this.save(false));
            this.footer.replaceChildren(
                h('div', { class: 'mxeActions' }, left), this.message,
                h('div', { class: 'mxeSave' }, [this.useLabel, this.copyButton, this.saveButton]));
        }

        dropLanes() {
            if (this.lanes) {
                this.lanes.start.destroy();
                this.lanes.end.destroy();
                this.overview.destroy();
                this.lanes = this.overview = null;
            }
        }

        // ------------------------------------------------------------ state of the editor

        minLength() {
            return core.MIN_LOOP_SECONDS * this.track.SampleRate;
        }

        limits() {
            // The decoded track can be longer than Jellyfin thinks (MP3).
            const total = Math.min(this.total(), core.furthestEnd(this.track.TotalSamples, this.track.SampleRate));
            return { total: total, minLength: this.minLength(), locked: this.locked };
        }

        /** Whether leaving would lose something. */
        changed() {
            return this.view === 'edit' && this.canEdit && (!this.saved
                || ['name', 'start', 'end', 'xfadeMs', 'isDefault'].some((key) => this.draft[key] !== this.saved[key]));
        }

        refreshLoop() {
            const t = this.t;
            MARKERS.forEach((which) => {
                const field = this.fields[which];
                const text = this.time(this.draft[which]);
                if (!field.typed) {
                    field.time.value = text;
                }

                field.time.setAttribute('aria-invalid', String(!!field.error));
                field.detail.classList.toggle('mxeError', !!field.error);
                field.detail.textContent = field.error || t.sample(this.number(this.draft[which]));

                const range = core.markerRange(this.draft, which, this.limits());
                const marker = this.lanes[which].marker;
                marker.setAttribute('aria-valuemin', range[0]);
                marker.setAttribute('aria-valuemax', range[1]);
                marker.setAttribute('aria-valuenow', this.draft[which]);
                marker.setAttribute('aria-valuetext', text);
            });
            this.refreshLanes();
            this.refreshActions();
            this.lengthText.replaceChildren(
                h('span', { class: 'secondaryText', text: t.length }),
                h('strong', { text: this.time(this.draft.end - this.draft.start) }),
                h('span', { class: 'secondaryText', text: this.beatCount() }));
        }

        /** "64 beats", or "63.9 beats" when a marker is off the grid. */
        beatCount() {
            const first = this.grid && core.beatRank(this.grid.positions, this.draft.start);
            const last = this.grid && core.beatRank(this.grid.positions, this.draft.end);
            if (typeof first !== 'number' || typeof last !== 'number') {
                return '';
            }

            const count = Math.round((last - first) * 10) / 10;
            return this.t.beats(this.number(count, 1), count === 1);
        }

        refreshLanes() {
            const common = {
                rate: this.track.SampleRate, total: this.total(), loop: this.draft, span: this.span, grid: this.grid,
                summary: this.sound && this.sound.summary || null
            };
            MARKERS.forEach((which) => {
                this.lanes[which].update(Object.assign({ centre: this.centre[which] }, common));
                const away = Math.abs(this.centre[which] - this.draft[which]) > this.span * 0.02;
                this.fields[which].centre.hidden = !away || this.lanes[which].dragging || !!this.following;
            });
            this.overview.update(Object.assign({
                windows: MARKERS.map((which) => [this.centre[which] - this.span / 2, this.centre[which] + this.span / 2])
            }, common));
        }

        refreshActions() {
            const loop = this.loop;
            const state = !loop ? '' : loop.Status === 'suggested' ? this.t.stateSuggested
                : loop.Status === 'rejected' ? this.t.stateRejected : this.isTooShort(loop) ? this.t.stateTooShort
                    : loop.IsDefault ? this.t.stateActive : '';
            this.chip.textContent = [state, loop ? this.score(loop) : ''].filter(Boolean).join(' · ');
            this.chip.hidden = !this.chip.textContent;
            this.chip.className = 'mxeChip' + (loop ? ' mxe-' + loop.Status : '');
            this.dialog.classList.toggle('mxeBusy', this.busy);
            if (!this.canEdit) {
                return;
            }

            const changed = this.changed();
            // A time being typed is only read when its field is left, by the click on this button for example.
            const typing = MARKERS.some((which) => this.fields[which].typed);
            this.saveButton.disabled = this.busy || !(changed || typing || !loop || loop.Status !== 'accepted');
            this.saveButton.title = changed ? this.t.unsaved : '';
            this.dialog.classList.toggle('mxeChanged', changed);
            if (this.copyButton) {
                this.copyButton.disabled = this.busy;
            }

            this.useBox.checked = this.draft.isDefault;
            this.useBox.disabled = !this.hasPlayable();
            this.useLabel.title = this.useBox.disabled ? this.t.useOnly : this.t.use;
            // The loop in use stays so until another one is chosen.
            this.useLabel.hidden = !!loop && loop.IsDefault;
        }

        refreshTools() {
            const t = this.t;
            const hasBeats = !!this.grid;
            this.magnetButton.disabled = !hasBeats;
            this.magnetButton.title = hasBeats ? t.magnetTitle : t.magnetNone;
            this.magnetButton.classList.toggle('mxeOn', hasBeats && this.magnet);
            this.magnetButton.setAttribute('aria-pressed', String(hasBeats && this.magnet));
            this.lockButton.classList.toggle('mxeOn', this.locked);
            this.lockButton.setAttribute('aria-pressed', String(this.locked));
            setLabel(this.lockButton, this.locked ? 'lock' : 'lock_open', t.lock);
            this.undoButton.disabled = this.moves.length === 0;

            const seconds = this.span / this.track.SampleRate;
            this.zoomText.textContent = seconds >= 0.995 ? this.number(seconds, 1) + ' s' : this.number(seconds * 1000) + ' ms';
            this.zoomInButton.disabled = seconds <= MIN_SPAN * 1.001;
            this.zoomOutButton.disabled = seconds >= MAX_SPAN * 0.999;
            MARKERS.forEach((which) => {
                const names = [hasBeats ? t.beatBefore : t.tenthBefore, t.earlier, t.later, hasBeats ? t.beatAfter : t.tenthAfter];
                this.fields[which].nudge.forEach(function (btn, i) {
                    btn.title = names[i];
                    btn.setAttribute('aria-label', names[i]);
                });
                this.fields[which].element.classList.toggle('mxeActiveLane', this.active === which);
            });
        }

        activate(which) {
            if (this.active !== which) {
                this.active = which;
                this.refreshTools();
            }
        }

        toggleMagnet() {
            this.magnet = !this.magnet;
            writeMagnet(this.magnet);
            this.refreshTools();
        }

        setSpan(samples) {
            const rate = this.track.SampleRate;
            this.span = core.clamp(samples, MIN_SPAN * rate, MAX_SPAN * rate);
            this.refreshLanes();
            this.refreshTools();
        }

        zoom(factor) {
            this.setSpan(this.span * factor);
        }

        // ------------------------------------------------------------ moving the markers

        /** Keeps the positions for "undo". Moves with the same key that follow each other are undone together. */
        remember(key) {
            const last = this.moves[this.moves.length - 1];
            const now = Date.now();
            if (key && last && last.key === key && now - last.time < 1000) {
                last.time = now;
                return;
            }

            this.moves.push({ start: this.draft.start, end: this.draft.end, key: key, time: now });
        }

        place(positions) {
            this.draft.start = positions.start;
            this.draft.end = positions.end;
            MARKERS.forEach((which) => {
                this.fields[which].typed = false;
                this.fields[which].error = '';
            });
        }

        /** While a marker is dragged: in a lane, whose view stays still, or in the overview, which the lanes follow. */
        drag(which, sample, isOverview) {
            const next = this.magnet && this.grid
                ? core.moveMarkerTo(this.draft, which, core.nearestBeat(this.grid.positions, sample), this.limits())
                : core.moveMarker(this.draft, which, sample, this.limits());
            if (!next) {
                return; // that beat is out of reach
            }

            this.place(next);
            const other = otherMarker(which);
            this.centre[other] = this.draft[other];
            if (isOverview) {
                this.centre[which] = this.draft[which];
            }

            this.activate(which);
            this.refreshLoop();
        }

        drop() {
            const last = this.moves[this.moves.length - 1];
            if (last && last.start === this.draft.start && last.end === this.draft.end) {
                this.moves.pop(); // back where it was: nothing to undo
            }

            this.refresh();
            this.follow(this.active);
            this.replay();
        }

        /** Moves a marker from the keyboard, a button, a field: never snapped. */
        moveTo(which, position, key) {
            const next = core.moveMarker(this.draft, which, position, this.limits());
            if (next.start === this.draft.start && next.end === this.draft.end) {
                return;
            }

            this.remember(key);
            this.place(next);
            MARKERS.forEach((m) => { this.centre[m] = this.draft[m]; });
            this.refresh();
            this.replay();
        }

        nudge(which, samples) {
            // At least one sample, and whole ones: 1 ms is 44.1 samples.
            const step = Math.sign(samples) * Math.max(1, Math.round(Math.abs(samples)));
            this.moveTo(which, this.draft[which] + step, 'nudge-' + which);
        }

        /** To the next beat, or by 100 ms if the beats are not known. */
        step(which, direction) {
            if (!this.grid) {
                this.moveTo(which, this.draft[which] + direction * Math.round(this.track.SampleRate / 10), 'step-' + which);
                return;
            }

            const beat = core.neighbourBeat(this.grid.positions, this.draft[which], direction);
            if (beat !== null && core.moveMarkerTo(this.draft, which, beat, this.limits())) { // or it is out of reach
                this.moveTo(which, beat, 'step-' + which);
            }
        }

        /**
         * Reads a time field, if something was typed in it. What it shows otherwise is rounded to the millisecond: reading
         * it again would move the marker.
         */
        applyTime(which) {
            const field = this.fields[which];
            if (!field.typed) {
                return;
            }

            const seconds = core.parseTime(field.time.value);
            const range = core.markerRange(this.draft, which, this.limits());
            const position = seconds === null ? null : core.typedPosition(seconds, this.track.SampleRate, range);
            if (seconds === null) {
                field.error = this.t.badTime;
            } else if (position === null) {
                field.error = this.t.badRange(this.time(range[0]), this.time(range[1]));
            } else {
                const other = this.fields[otherMarker(which)];
                const refused = other.typed ? other.time.value : null;
                field.typed = false;
                field.error = '';
                this.moveTo(which, position);
                if (refused !== null) {
                    // Perhaps only because of where this marker was, as when both are typed to go further in the track.
                    other.typed = true;
                    other.time.value = refused;
                    this.applyTime(otherMarker(which));
                }
            }

            this.refreshLoop();
        }

        /** Whether the positions are those shown in the fields. If not, goes to the field that is wrong. */
        takeTimes() {
            MARKERS.forEach((which) => this.applyTime(which));
            const wrong = MARKERS.find((which) => this.fields[which].typed);
            if (wrong) {
                this.fields[wrong].time.focus();
            }

            return !wrong;
        }

        forgetTyping(which) {
            this.fields[which].typed = false;
            this.fields[which].error = '';
            this.refreshLoop();
        }

        undo() {
            const last = this.moves.pop();
            if (last) {
                this.place(last);
                (last.imported || []).forEach((change) => {
                    if (this.draft[change.key] === change.to) { // the name may have been typed again since
                        this.draft[change.key] = change.from;
                    }
                });
                this.showName();
                MARKERS.forEach((which) => { this.centre[which] = this.draft[which]; });
                this.refresh();
                this.replay();
            }
        }

        /** Brings a marker back to the middle of its lane, smoothly. */
        follow(which) {
            const from = this.centre[which];
            const to = this.draft[which];
            const instant = Math.abs(to - from) > this.span || matchMedia('(prefers-reduced-motion: reduce)').matches;
            const start = performance.now();
            const run = this.following = {};
            const step = (now) => {
                if (this.following !== run || this.view !== 'edit' || this.closed) {
                    return;
                }

                const progress = instant ? 1 : core.clamp((now - start) / 220, 0, 1);
                if (this.lanes[which].dragging || this.draft[which] !== to) {
                    this.following = null; // moved again meanwhile
                    return;
                }

                this.centre[which] = from + (to - from) * (1 - Math.pow(1 - progress, 3));
                if (progress === 1) {
                    this.centre[which] = to;
                    this.following = null;
                } else {
                    requestAnimationFrame(step);
                }

                this.refreshLanes();
            };
            requestAnimationFrame(step);
        }

        // ------------------------------------------------------------ listening in the editor

        /** The same button starts and stops. */
        togglePreview(kind) {
            const heard = this.playing && this.playing.kind;
            if (heard === kind || heard === 'from' && kind === 'loop') {
                this.stop();
            } else {
                this.listen(kind, this.draft, this.draft.id);
            }
        }

        listenFrom(sample) {
            this.listen('from', this.draft, this.draft.id, sample);
        }

        /** What is heard follows the markers: it starts again, once they stop moving. */
        replay() {
            clearTimeout(this.replayTimer);
            if (!this.playing || !this.sound.player || !this.sound.player.playing) {
                return;
            }

            const heard = this.playing;
            this.replayTimer = setTimeout(() => {
                if (this.playing === heard && !this.closed) {
                    this.startPlan(heard.kind === 'from' ? this.sound.player.position() || this.draft.start : undefined);
                }
            }, 200);
        }

        // ------------------------------------------------------------ saving

        async save(asCopy) {
            if (!this.takeTimes()) {
                return;
            }

            const t = this.t;
            const loop = this.loop;
            const draft = this.draft;
            const sent = Object.assign({}, draft);
            let name = draft.name.trim();
            if (asCopy && this.saved && name === this.saved.name.trim()) {
                name = t.copyName(name || this.loopName(loop));
            }

            const id = asCopy ? core.newLoopId() : draft.id;
            // The copy of the loop in use does not take its place, unless asked for.
            const isDefault = draft.isDefault && !(asCopy && loop.IsDefault);
            const done = await this.change(() => this.putLoop({
                Id: id, Name: name, Start: draft.start, End: draft.end, XfadeMs: draft.xfadeMs, IsDefault: isDefault
            }));
            if (done && this.draft === draft) {
                this.savedAs(id, sent, asCopy ? t.copied : !loop ? t.created : loop.Status === 'accepted' ? t.saved : t.approved);
            } else if (done && this.view === 'list') {
                this.showList(id); // the user did not wait
            }
        }

        /** Shows a loop as the server has it, without moving the view. What was changed since it was sent stays so. */
        savedAs(id, sent, message) {
            const loop = this.findLoop(id);
            const focused = document.activeElement;
            this.loop = loop;
            this.saved = draftOf(loop);
            Object.keys(this.saved).forEach((key) => {
                if (this.draft[key] === sent[key]) {
                    this.draft[key] = this.saved[key];
                }
            });
            this.showName();
            this.buildActions();
            this.refresh();
            this.say(message);
            if (!focused || !focused.isConnected || focused === document.body) {
                this.playButtons.transition.element.focus({ preventScroll: true });
            }
        }

        rejectLoop() {
            this.leave(async () => {
                const loop = this.loop;
                if (await this.change(() => this.putLoop(loop, { Status: 'rejected', IsDefault: false }))) {
                    this.showList(loop.Id);
                    this.say(this.t.rejectedDone);
                }
            });
        }

        /** Brings a rejected loop back as it was before, with what had been changed in it. */
        async restoreLoop() {
            const loop = this.loop;
            const done = await this.change(async () => {
                if (loop.OverridesFile) {
                    // Without the version of Jellyfin, the loop of the file is a suggestion again if it was one.
                    await this.deleteLoop(loop.Id);
                }

                const now = this.findLoop(loop.Id);
                if (now && this.isEdited(loop, now)) {
                    await this.putLoop(loop, { IsDefault: now.IsDefault });
                } else if (now && now.Status === 'rejected') {
                    // Rejected in the file itself, or only stored in Jellyfin: accept it.
                    await this.putLoop(now);
                }
            });
            if (done) {
                this.showRestored(loop.Id);
            }
        }

        /** Whether a loop saved in Jellyfin is more than a copy of the one of the file. */
        isEdited(loop, original) {
            return loop.Start !== original.Start || loop.End !== original.End || loop.XfadeMs !== original.XfadeMs
                || core.cutName(loop.Name || '') !== core.cutName(original.Name || '');
        }

        /** The loop of the file, in place of the one saved in Jellyfin. */
        async undoEdits() {
            const loop = this.loop;
            if (await this.confirm(this.t.originalAsk, this.t.originalText, this.t.original)
                && await this.change(() => this.deleteLoop(loop.Id))) {
                this.showRestored(loop.Id);
            }
        }

        showRestored(id) {
            const loop = this.findLoop(id);
            if (loop) {
                this.editLoop(loop);
            } else {
                this.showList();
            }

            this.say(this.t.restored);
        }

        async removeLoop() {
            const loop = this.loop;
            if (await this.confirm(this.t.removeAsk, this.t.removeText, this.t.remove)
                && await this.change(() => this.deleteLoop(loop.Id))) {
                this.showList();
                this.say(this.t.removed);
            }
        }

        // ------------------------------------------------------------ files

        exportLoop() {
            if (!this.takeTimes()) {
                return;
            }

            const loop = this.loop;
            const untouched = loop && !this.changed() && this.draft.start === loop.Start && this.draft.end === loop.End;
            const doc = core.exportDocument({
                id: this.draft.id, name: this.draft.name.trim(), start: this.draft.start, end: this.draft.end, xfadeMs: this.draft.xfadeMs,
                source: untouched ? loop.Source : 'manual', score: loop && loop.Score, status: untouched ? loop.Status : 'accepted'
            }, this.track.SampleRate);
            const title = (this.item && this.item.Name || 'track').replace(/[\\/:*?"<>|\u0000-\u001f]/g, '_');
            const url = URL.createObjectURL(new Blob([JSON.stringify(doc, null, 2) + '\n'], { type: 'application/json' }));
            const link = h('a', { href: url, download: title + '.loops.json' });
            this.root.appendChild(link);
            link.click();
            link.remove();
            setTimeout(function () { URL.revokeObjectURL(url); }, 10000);
        }

        chooseFile() {
            const input = h('input', { type: 'file', accept: '.json,application/json', class: 'mxeFile', onChange: () => {
                if (input.files.length > 0) {
                    input.files[0].text().then((text) => this.importText(text));
                }

                input.remove();
            } });
            this.root.appendChild(input);
            input.click();
        }

        /** In the editor, takes the positions of the file; in the list, starts a new loop from them. Nothing is saved yet. */
        async importText(text) {
            const rate = this.track.SampleRate;
            let doc;
            this.say('');
            try {
                doc = core.importDocument(text, rate, this.track.TotalSamples);
            } catch (e) {
                this.say(this.t.importErrors[e.code] || e.message, true);
                return;
            }

            let loop = doc.loops[0];
            if (doc.loops.length > 1) {
                const answers = doc.loops.map((l, i) => ({
                    label: (l.name || this.t.loopNumber(i + 1)) + '  ' + this.time(l.start) + ' → ' + this.time(l.end), kind: 'raised', value: l
                }));
                loop = await this.ask(this.t.chooseImported, '', answers.concat({ label: this.t.cancel, kind: 'mxeFlat', value: null }));
            }

            if (!loop || this.closed) {
                return;
            }

            if (this.view === 'edit') {
                this.remember();
                this.place(loop);
                // Undone with the positions.
                const changes = [{ key: 'xfadeMs', from: this.draft.xfadeMs, to: loop.xfadeMs }];
                if (loop.name && !this.draft.name.trim()) {
                    changes.push({ key: 'name', from: this.draft.name, to: loop.name });
                }

                changes.forEach((change) => { this.draft[change.key] = change.to; });
                this.moves[this.moves.length - 1].imported = changes;
                this.showName();

                MARKERS.forEach((which) => { this.centre[which] = this.draft[which]; });
                this.refresh();
                this.replay();
            } else {
                this.showEditor({
                    id: core.newLoopId(), name: loop.name, start: loop.start, end: loop.end, xfadeMs: loop.xfadeMs, isDefault: false
                }, null, true);
            }

            this.say(doc.rescaled ? this.t.importedRescaled(doc.sampleRate, rate) : this.t.imported);
        }

        // ------------------------------------------------------------ keyboard

        key(e) {
            if (!this.root.contains(e.target)) {
                e.stopPropagation(); // the focus was lost: still ours
            }

            const target = e.target instanceof Element ? e.target : document.body;
            const isText = target.matches('input[type="text"]');
            if (e.key === 'Escape') {
                e.preventDefault();
                e.stopPropagation();
                const which = MARKERS.find((m) => this.view === 'edit' && this.fields[m].time === target);
                if (which && !this.question && this.fields[which].typed) {
                    this.forgetTyping(which);
                    target.select();
                } else {
                    this.back();
                }

                return;
            }

            if (e.key === 'Tab') {
                this.tabbed = true;
                this.keepFocus(e);
                return;
            }

            if (this.question || this.view !== 'edit') {
                return;
            }

            if (isText) {
                if (e.key === 'Enter') {
                    e.preventDefault();
                    MARKERS.forEach((m) => {
                        if (this.fields[m].time === target) {
                            this.applyTime(m);
                            target.select();
                        }
                    });
                }

                return;
            }

            if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'z') {
                e.preventDefault();
                this.undo();
                return;
            }

            if (e.ctrlKey || e.metaKey) {
                return;
            }

            const rate = this.track.SampleRate;
            const direction = e.key === 'ArrowLeft' ? -1 : e.key === 'ArrowRight' ? 1 : 0;
            if (direction !== 0) {
                this.nudge(this.active, direction * (e.altKey ? 1 : e.shiftKey ? 0.01 * rate : 0.001 * rate));
            } else if (e.key === 'PageUp' || e.key === 'PageDown') {
                this.step(this.active, e.key === 'PageUp' ? 1 : -1);
            } else if (e.key === '+' || e.key === '=') {
                this.zoom(0.5);
            } else if (e.key === '-') {
                this.zoom(2);
            } else if (e.key === ' ' && !(target.matches('button, input') && this.tabbed)) {
                // A button reached with the keyboard keeps its space bar; one that was clicked does not. The browser cannot
                // tell: for Chrome, a clicked button matches :focus-visible as soon as a key is pressed.
                if (!e.repeat) {
                    if (this.playing) {
                        this.stop();
                    } else {
                        this.togglePreview('transition');
                    }
                }
            } else {
                return;
            }

            e.preventDefault();
        }

        /** The Tab key goes round inside the dialog, or inside the question it shows. */
        keepFocus(e) {
            const area = this.question ? this.question.element : this.dialog;
            const all = Array.from(area.querySelectorAll('button, input, [tabindex="0"]')).filter(function (el) {
                return !el.disabled && el.offsetParent !== null;
            });
            const first = all[0];
            const last = all[all.length - 1];
            const inside = all.includes(document.activeElement);
            if (!first) {
                e.preventDefault();
            } else if (e.shiftKey && (document.activeElement === first || !inside)) {
                e.preventDefault();
                last.focus();
            } else if (!e.shiftKey && (document.activeElement === last || !inside)) {
                e.preventDefault();
                first.focus();
            }
        }
    }

    window.MusicExtenderEditor = {
        /** Opens the dialog. Returns it. */
        open: function (host) { return new Editor(host); }
    };
})();
