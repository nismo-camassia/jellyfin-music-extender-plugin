/*
 * Music Extender: web player (issue #7).
 *
 * Loaded by jellyfin-web's index.html (the plugin adds the script tag as the page is served).
 * Adds a button next to "Repeat" in the now playing bar. Its menu sets how long a track should last;
 * when the playing track has a loop, the player jumps back from the loop end to the loop start until
 * that duration is reached, then lets the end of the track play so the queue goes on as usual.
 *
 * jellyfin-web does not expose its playback manager, so the script works on the <audio> element
 * of the HTML audio player. The item id comes from the playback reports the client sends to the
 * server (ApiClient.reportPlayback*), because the element often plays a blob: URL (hls.js, or a
 * file downloaded beforehand) that does not contain it; the /Audio/{id}/ URL is used when present.
 *
 * "Customize…" in the menu opens the loop editor (issue #8), whose files are only loaded then.
 *
 * The interface follows the display language of Jellyfin (<html lang>), in English or French.
 */
(function () {
    'use strict';

    if (window.MusicExtender) {
        return;
    }

    // e.g. https://server/MusicExtender/client.js?v=<version>. Only known while the script runs for the first time.
    var SCRIPT_URL = document.currentScript ? document.currentScript.src : '';
    var EDITOR_STYLE = 'editor.css';
    var EDITOR_SCRIPTS = ['editor-core.js', 'editor-audio.js', 'editor-wave.js', 'editor-strings.js', 'editor.js'];

    var STORAGE_KEY = 'musicExtender.targetMinutes';
    var CHOICES = [5, 10, 15, 20, 30, 60];
    // Jump this long before the loop end at the latest, to absorb timer lateness.
    var EARLY_MS = 4;
    // Do not jump if playback is already this far past the loop end (e.g. the user seeked past it).
    var LATE_TOLERANCE = 0.75;
    var MIN_LOOP_SECONDS = 1;

    var STRINGS = {
        fr: {
            button: 'Prolonger la piste',
            buttonActive: function (m) { return 'Prolonger la piste : ' + m + ' min'; },
            title: 'Durée d’écoute',
            off: 'Désactivé',
            minutes: function (m) { return m + ' min'; },
            noLoop: 'Pas de boucle pour cette piste',
            loading: 'Recherche de la boucle…',
            noTrack: 'Aucune piste en cours',
            loop: function (a, b) { return 'Boucle ' + a + ' → ' + b; },
            total: function (d) { return 'Durée prévue ≈ ' + d; },
            longEnough: 'La piste dure déjà assez longtemps',
            customize: 'Personnaliser…',
            editorFailed: 'L’éditeur n’a pas pu être chargé. Réessayez.'
        },
        en: {
            button: 'Extend track',
            buttonActive: function (m) { return 'Extend track: ' + m + ' min'; },
            title: 'Listening time',
            off: 'Off',
            minutes: function (m) { return m + ' min'; },
            noLoop: 'No loop for this track',
            loading: 'Looking for the loop…',
            noTrack: 'Nothing playing',
            loop: function (a, b) { return 'Loop ' + a + ' → ' + b; },
            total: function (d) { return 'Planned length ≈ ' + d; },
            longEnough: 'The track is already long enough',
            customize: 'Customize…',
            editorFailed: 'The editor could not be loaded. Try again.'
        }
    };

    /** The display language of Jellyfin, which sets <html lang> and may change it at any time. */
    function language() {
        var lang = (document.documentElement.getAttribute('lang') || navigator.language || 'en').toLowerCase().split('-')[0];
        return STRINGS[lang] ? lang : 'en';
    }

    function T() {
        return STRINGS[language()];
    }

    // ---------------------------------------------------------------- state

    var targetMinutes = readTarget();
    var defaultMinutes = 10;
    var loopCache = new Map(); // itemId -> Promise<loop | null>
    // Item id of the local playback, from the last playback report sent to the server.
    var reportedItemId = null;

    // The track being played.
    var current = {
        audio: null,
        itemId: null,
        loop: null,       // { start, end } in seconds, or null
        loaded: false,    // loops fetched
        played: 0,        // seconds actually listened to on this track
        lastTime: null,
        jumps: 0,
        lastJump: null,   // { from, to }: positions of the last jump, to check its precision
        timer: 0
    };

    function readTarget() {
        try {
            var v = parseInt(localStorage.getItem(STORAGE_KEY), 10);
            return v > 0 ? v : 0;
        } catch (e) {
            return 0;
        }
    }

    function setTarget(minutes) {
        targetMinutes = minutes > 0 ? minutes : 0;
        try {
            localStorage.setItem(STORAGE_KEY, String(targetMinutes));
        } catch (e) { /* private mode */ }
        clearTimer();
        updateButton();
    }

    // ---------------------------------------------------------------- server

    function api() {
        return window.ApiClient && window.ApiClient.accessToken && window.ApiClient.accessToken() ? window.ApiClient : null;
    }

    function itemIdFromUrl(url) {
        // e.g. .../Audio/{id}/universal?... or .../Audio/{id}/stream.flac?static=true
        var m = /\/Audio\/([0-9a-f]{32}|[0-9a-f-]{36})\//i.exec(url || '');
        return m ? normalizeId(m[1]) : null;
    }

    function normalizeId(id) {
        return id ? String(id).replace(/-/g, '').toLowerCase() : null;
    }

    /**
     * Wraps the playback report methods of the ApiClient class to learn which item is playing.
     * They are called with { ItemId, PositionTicks, ... } when a track starts, on progress and when it stops.
     */
    function hookPlaybackReports() {
        var client = window.ApiClient;
        var proto = client && Object.getPrototypeOf(client);
        if (!proto || typeof proto.reportPlaybackStart !== 'function' || proto.reportPlaybackStart.musicExtender) {
            return;
        }

        ['reportPlaybackStart', 'reportPlaybackProgress', 'reportPlaybackStopped'].forEach(function (name) {
            var original = proto[name];
            if (typeof original !== 'function') {
                return;
            }

            var wrapped = function (options) {
                try {
                    if (options && options.ItemId) {
                        reportedItemId = name === 'reportPlaybackStopped' ? null : normalizeId(options.ItemId);
                    }
                } catch (e) { /* never break playback reporting */ }
                return original.apply(this, arguments);
            };
            wrapped.musicExtender = true;
            proto[name] = wrapped;
        });
    }

    /** The loop to play among those of a track, or null. */
    function chooseLoop(track) {
        // Suggested and rejected loops are only for the editor.
        var loops = ((track && track.Loops) || []).filter(function (l) { return l.Status === 'accepted'; });
        var loop = loops.filter(function (l) { return l.IsDefault; })[0] || loops[0];
        // The editor allows exactly the minimum, which a subtraction of seconds can miss by a hair.
        if (!loop || loop.EndSeconds - loop.StartSeconds < MIN_LOOP_SECONDS - 1e-6) {
            return null;
        }

        return {
            id: loop.Id,
            start: loop.StartSeconds,
            end: loop.EndSeconds,
            duration: track.SampleRate > 0 ? track.TotalSamples / track.SampleRate : 0
        };
    }

    function fetchLoop(itemId) {
        if (loopCache.has(itemId)) {
            return loopCache.get(itemId);
        }

        var client = api();
        if (!client) {
            return Promise.resolve(null);
        }

        var promise = client.getJSON(client.getUrl('MusicExtender/Items/' + itemId + '/Loops'))
            .then(chooseLoop)
            .catch(function (e) {
                console.warn('[MusicExtender] could not get the loops of ' + itemId, e);
                if (loopCache.get(itemId) === promise) {
                    loopCache.delete(itemId); // try again next time
                }

                return null;
            });
        loopCache.set(itemId, promise);
        return promise;
    }

    function fetchSettings() {
        var client = api();
        if (!client) {
            return;
        }

        client.getJSON(client.getUrl('MusicExtender/ClientSettings')).then(function (s) {
            if (s && s.DefaultTargetMinutes > 0) {
                defaultMinutes = s.DefaultTargetMinutes;
            }
        }).catch(function () { /* keep the default */ });
    }

    // ---------------------------------------------------------------- loop engine

    function trackDuration(audio) {
        if (isFinite(audio.duration) && audio.duration > 0) {
            return audio.duration;
        }

        return current.loop ? current.loop.duration : 0;
    }

    function newTrack(audio, itemId) {
        clearTimer();
        current.audio = audio;
        current.itemId = itemId;
        current.loop = null;
        current.loaded = false;
        current.played = 0;
        current.lastTime = null;
        current.jumps = 0;
        current.lastJump = null;
        updateButton();

        var asked = fetchLoop(itemId);
        asked.then(function (loop) {
            // The editor may have read or changed the loops before this answer.
            var isOld = loopCache.has(itemId) && loopCache.get(itemId) !== asked;
            if (current.itemId !== itemId || isOld) {
                return;
            }

            current.loop = loop;
            current.loaded = true;
            updateButton();
            renderMenuStatus();
        });
    }

    /** Uses the loops of a track that the editor just read or changed. The listening time goes on. */
    function updateLoops(itemId, track) {
        var loop = chooseLoop(track);
        loopCache.set(itemId, Promise.resolve(loop));
        if (current.itemId === itemId) {
            clearTimer(); // the next timeupdate schedules the jump again
            current.loop = loop;
            current.loaded = true;
            updateButton();
        }
    }

    /** Whether reaching the loop end now should jump back to the loop start. */
    function shouldJump() {
        var loop = current.loop;
        if (!loop || targetMinutes <= 0) {
            return false;
        }

        var target = targetMinutes * 60;
        var length = loop.end - loop.start;
        var outro = Math.max(0, trackDuration(current.audio) - loop.end);
        // Jump while the listening time, without this extra lap, ends closer to the target than with it.
        return current.played + outro + length / 2 < target;
    }

    function jump(audio) {
        var loop = current.loop;
        var t = audio.currentTime;
        if (t < loop.end - EARLY_MS / 1000 - 0.001 || t > loop.end + LATE_TOLERANCE) {
            return false;
        }

        // Keep the overshoot past the loop end, so the timeline stays continuous.
        audio.currentTime = loop.start + Math.max(0, t - loop.end);
        current.jumps++;
        current.lastJump = { from: t, to: audio.currentTime };
        current.lastTime = audio.currentTime;
        return true;
    }

    function clearTimer() {
        if (current.timer) {
            clearTimeout(current.timer);
            current.timer = 0;
        }
    }

    function schedule(audio) {
        var loop = current.loop;
        if (!loop || audio.paused || current.timer || !shouldJump()) {
            return;
        }

        var t = audio.currentTime;
        var remaining = (loop.end - t) / (audio.playbackRate || 1);
        if (remaining > 1.5 || t > loop.end + LATE_TOLERANCE) {
            return; // timeupdate fires every ~250 ms: wait until close to the end
        }

        current.timer = setTimeout(function tick() {
            current.timer = 0;
            if (audio !== current.audio || audio.paused || !current.loop || !shouldJump()) {
                return;
            }

            var left = (current.loop.end - audio.currentTime) / (audio.playbackRate || 1);
            if (left * 1000 > EARLY_MS) {
                // Timers fire early or late: get closer and check again.
                current.timer = setTimeout(tick, Math.max(0, left * 1000 - EARLY_MS));
                return;
            }

            jump(audio);
        }, Math.max(0, remaining * 1000 - EARLY_MS));
    }

    function onTimeUpdate(e) {
        var audio = e.target;
        if (!(audio instanceof HTMLAudioElement)) {
            return;
        }

        var itemId = itemIdFromUrl(audio.currentSrc || audio.src) || reportedItemId;
        if (!itemId) {
            return; // new source, not reported yet: wait for the next timeupdate
        }

        if (itemId !== current.itemId || audio !== current.audio) {
            newTrack(audio, itemId);
        }

        var t = audio.currentTime;
        if (current.lastTime !== null) {
            var delta = t - current.lastTime;
            // Count listening time; seeks and our own jumps are not listening time.
            if (delta > 0 && delta < 1.5) {
                current.played += delta;
            }
        }

        current.lastTime = t;

        // Safety net if the timer could not run in time (e.g. heavily throttled tab).
        if (current.loop && t >= current.loop.end && t <= current.loop.end + LATE_TOLERANCE && shouldJump()) {
            clearTimer();
            jump(audio);
            return;
        }

        schedule(audio);
    }

    function onPauseOrSeek(e) {
        if (e.target === current.audio) {
            clearTimer();
            if (e.type === 'seeked') {
                current.lastTime = current.audio.currentTime;
            }
        }
    }

    function onSourceChange(e) {
        if (!(e.target instanceof HTMLAudioElement)) {
            return;
        }

        // The report of the new track comes after it starts playing: forget the previous one meanwhile.
        reportedItemId = null;
        if (e.target === current.audio) {
            clearTimer();
            current.itemId = null;
            current.loop = null;
            updateButton();
        }
    }

    // Media events do not bubble, but they go through the capture phase of document.
    document.addEventListener('timeupdate', onTimeUpdate, true);
    document.addEventListener('pause', onPauseOrSeek, true);
    document.addEventListener('seeking', onPauseOrSeek, true);
    document.addEventListener('seeked', onPauseOrSeek, true);
    document.addEventListener('emptied', onSourceChange, true);
    document.addEventListener('loadstart', onSourceChange, true);

    // ---------------------------------------------------------------- loop editor

    var editorFiles = null; // Promise, once asked for
    var editor = null;
    var editorFailed = false; // told in the menu, which opens again

    function loadFile(name) {
        return new Promise(function (resolve, reject) {
            var url = SCRIPT_URL.replace(/client\.js(?=\?|$)/, 'Assets/' + name);
            var isStyle = /\.css$/.test(name);
            var el = document.createElement(isStyle ? 'link' : 'script');
            if (isStyle) {
                el.rel = 'stylesheet';
                el.href = url;
            } else {
                el.async = false; // run in the order they are added
                el.src = url;
            }

            el.onload = resolve;
            el.onerror = function () {
                el.remove();
                reject(new Error('could not load ' + url));
            };
            document.head.appendChild(el);
        });
    }

    /** press: { x, y }, where the user clicked. */
    function openEditor(opener, press) {
        var client = api();
        var itemId = current.itemId;
        if (!client || !itemId || editor) {
            return;
        }

        editorFailed = false;
        if (!editorFiles) {
            editorFiles = Promise.all([EDITOR_STYLE].concat(EDITOR_SCRIPTS).map(loadFile));
        }

        editorFiles.then(function () {
            if (editor) {
                return;
            }

            opener.focus(); // the editor gives the focus back when it closes
            editor = window.MusicExtenderEditor.open({
                client: client,
                itemId: itemId,
                language: language(),
                media: function () { return current.audio; },
                press: press,
                onTrack: updateLoops,
                onClose: function () { editor = null; }
            });
        }).catch(function (e) {
            console.warn('[MusicExtender] could not open the loop editor', e);
            editorFiles = null; // try again next time
            editorFailed = true;
            if (menu) {
                renderMenuStatus();
            } else if (opener.isConnected) {
                openMenu(opener);
            }
        });
    }

    // ---------------------------------------------------------------- user interface

    var style = document.createElement('style');
    style.textContent = [
        '.musicExtenderButton.musicExtender-noLoop { opacity: .45; }',
        '.musicExtenderMenu { position: fixed; z-index: 1100; min-width: 13em; padding: .5em 0; border-radius: .3em;',
        '  box-shadow: 0 .2em 1em rgba(0,0,0,.5); font-size: 90%; }',
        '.musicExtenderMenu h3 { margin: .2em 1em .5em; font-size: 1em; font-weight: 600; opacity: .8; }',
        '.musicExtenderMenu button { display: flex; align-items: center; gap: .6em; width: 100%; padding: .55em 1em; border: 0;',
        '  background: none; color: inherit; font: inherit; text-align: left; cursor: pointer; }',
        '.musicExtenderMenu button:hover, .musicExtenderMenu button:focus-visible { background: rgba(128,128,128,.2); outline: none; }',
        '.musicExtenderMenu .material-icons { width: 1em; font-size: 1.2em; }',
        '.musicExtenderStatus { margin: .4em 1em .4em; padding-top: .5em; border-top: 1px solid rgba(128,128,128,.3);',
        '  font-size: .9em; opacity: .75; line-height: 1.5; }'
    ].join('\n');
    document.head.appendChild(style);

    var menu = null;

    function formatTime(seconds) {
        seconds = Math.max(0, Math.round(seconds));
        var h = Math.floor(seconds / 3600);
        var m = Math.floor((seconds % 3600) / 60);
        var s = seconds % 60;
        var mm = h > 0 && m < 10 ? '0' + m : String(m);
        return (h > 0 ? h + ':' : '') + mm + ':' + (s < 10 ? '0' : '') + s;
    }

    /** Length of the current track once extended, assuming it is listened to from the start. */
    function plannedLength() {
        var loop = current.loop;
        var duration = current.audio ? trackDuration(current.audio) : 0;
        if (!loop || !duration) {
            return 0;
        }

        var length = loop.end - loop.start;
        var laps = Math.max(0, Math.round((targetMinutes * 60 - duration) / length));
        return duration + laps * length;
    }

    function buttons() {
        return document.querySelectorAll('.musicExtenderButton');
    }

    function updateButton() {
        var hasLoop = !!current.loop;
        var label = targetMinutes > 0 ? T().buttonActive(targetMinutes) : T().button;
        if (targetMinutes > 0 && current.itemId && current.loaded && !hasLoop) {
            label += ' (' + T().noLoop.toLowerCase() + ')';
        }

        buttons().forEach(function (btn) {
            btn.classList.toggle('buttonActive', targetMinutes > 0);
            btn.classList.toggle('musicExtender-noLoop', targetMinutes > 0 && !!current.itemId && current.loaded && !hasLoop);
            btn.title = label;
            btn.setAttribute('aria-label', label);
        });
    }

    function createButton() {
        var btn = document.createElement('button');
        btn.setAttribute('is', 'paper-icon-button-light');
        btn.className = 'musicExtenderButton mediaButton paper-icon-button-light';
        btn.type = 'button';
        btn.innerHTML = '<span class="material-icons more_time" aria-hidden="true"></span>';
        btn.addEventListener('click', function (e) {
            e.stopPropagation();
            if (menu) {
                closeMenu();
            } else {
                openMenu(btn);
            }
        });
        return btn;
    }

    function choices() {
        var list = CHOICES.slice();
        [defaultMinutes, targetMinutes].forEach(function (m) {
            if (m > 0 && list.indexOf(m) < 0) {
                list.push(m);
            }
        });
        return list.sort(function (a, b) { return a - b; });
    }

    function renderMenuStatus() {
        if (!menu) {
            return;
        }

        var status = menu.querySelector('.musicExtenderStatus');
        var lines = [];
        if (!current.itemId) {
            lines.push(T().noTrack);
        } else if (!current.loaded) {
            lines.push(T().loading);
        } else if (!current.loop) {
            lines.push(T().noLoop);
        } else {
            lines.push(T().loop(formatTime(current.loop.start), formatTime(current.loop.end)));
            if (targetMinutes > 0) {
                var planned = plannedLength();
                var duration = trackDuration(current.audio);
                lines.push(planned > duration + 0.5 ? T().total(formatTime(planned)) : T().longEnough);
            }
        }

        if (editorFailed) {
            lines.push(T().editorFailed);
        }

        status.textContent = '';
        lines.forEach(function (line) {
            var div = document.createElement('div');
            div.textContent = line;
            status.appendChild(div);
        });
    }

    function openMenu(anchor) {
        closeMenu();
        menu = document.createElement('div');
        menu.className = 'musicExtenderMenu';
        menu.setAttribute('role', 'menu');

        // Follow the theme of the now playing bar.
        var bar = anchor.closest('.nowPlayingBar') || document.body;
        var cs = getComputedStyle(bar);
        var bg = cs.backgroundColor;
        menu.style.background = bg && bg !== 'rgba(0, 0, 0, 0)' && bg !== 'transparent' ? bg : '#202020';
        menu.style.color = cs.color || '#fff';

        var title = document.createElement('h3');
        title.textContent = T().title;
        menu.appendChild(title);

        [0].concat(choices()).forEach(function (m) {
            var item = document.createElement('button');
            item.type = 'button';
            item.setAttribute('role', 'menuitemradio');
            item.setAttribute('aria-checked', String(m === targetMinutes));
            item.innerHTML = '<span class="material-icons" aria-hidden="true"></span><span></span>';
            item.firstChild.textContent = m === targetMinutes ? 'check' : '';
            item.lastChild.textContent = m === 0 ? T().off : T().minutes(m);
            item.addEventListener('click', function (e) {
                e.stopPropagation();
                setTarget(m);
                closeMenu();
            });
            menu.appendChild(item);
        });

        var status = document.createElement('div');
        status.className = 'musicExtenderStatus';
        menu.appendChild(status);
        renderMenuStatus();

        if (current.itemId) {
            var customize = document.createElement('button');
            customize.type = 'button';
            customize.className = 'musicExtenderCustomize';
            customize.setAttribute('role', 'menuitem');
            customize.innerHTML = '<span class="material-icons tune" aria-hidden="true"></span><span></span>';
            customize.lastChild.textContent = T().customize;
            customize.addEventListener('click', function (e) {
                e.stopPropagation();
                closeMenu();
                openEditor(anchor, { x: e.clientX, y: e.clientY });
            });
            menu.appendChild(customize);
        }

        document.body.appendChild(menu);

        // Above the button, kept inside the window.
        var r = anchor.getBoundingClientRect();
        var w = menu.offsetWidth;
        var h = menu.offsetHeight;
        var left = Math.min(Math.max(8, r.left + r.width / 2 - w / 2), window.innerWidth - w - 8);
        var top = r.top - h - 8;
        if (top < 8) {
            top = Math.min(r.bottom + 8, window.innerHeight - h - 8);
        }

        menu.style.left = left + 'px';
        menu.style.top = Math.max(8, top) + 'px';

        var checked = menu.querySelector('[aria-checked="true"]');
        if (checked) {
            checked.focus();
        }

        setTimeout(function () {
            document.addEventListener('click', onOutsideClick, true);
            document.addEventListener('keydown', onMenuKey, true);
        }, 0);
    }

    function closeMenu() {
        if (!menu) {
            return;
        }

        menu.remove();
        menu = null;
        editorFailed = false;
        document.removeEventListener('click', onOutsideClick, true);
        document.removeEventListener('keydown', onMenuKey, true);
    }

    function onOutsideClick(e) {
        if (menu && !menu.contains(e.target) && !(e.target.closest && e.target.closest('.musicExtenderButton'))) {
            closeMenu();
        }
    }

    function onMenuKey(e) {
        if (!menu) {
            return;
        }

        var items = Array.prototype.slice.call(menu.querySelectorAll('button'));
        var index = items.indexOf(document.activeElement);
        if (e.key === 'Escape') {
            closeMenu();
        } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
            var next = (index + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length;
            items[next].focus();
        } else {
            return;
        }

        e.preventDefault();
        e.stopPropagation();
    }

    /**
     * Adds the button next to every "Repeat" button of the now playing bar that does not have it yet, and to the full
     * screen player: on a phone, Jellyfin hides all but two buttons of the bar.
     */
    function addButtons() {
        var added = false;
        document.querySelectorAll('.nowPlayingPage .btnToggleContextMenu').forEach(function (more) {
            if (!more.parentNode.querySelector('.musicExtenderButton')) {
                more.parentNode.insertBefore(createButton(), more);
                added = true;
            }
        });
        document.querySelectorAll('.nowPlayingBar .toggleRepeatButton').forEach(function (repeat) {
            var next = repeat.nextElementSibling;
            if (next && next.classList.contains('musicExtenderButton')) {
                return;
            }

            repeat.parentNode.insertBefore(createButton(), repeat.nextSibling);
            added = true;
        });

        if (added) {
            fetchSettings();
            updateButton();
        }
    }

    var pending = false;
    new MutationObserver(function () {
        if (!pending) {
            pending = true;
            requestAnimationFrame(function () {
                pending = false;
                hookPlaybackReports();
                addButtons();
            });
        }
    }).observe(document.body, { childList: true, subtree: true });
    hookPlaybackReports();
    addButtons();

    // Follow language changes made in the user settings.
    new MutationObserver(function () {
        updateButton();
        if (menu) {
            closeMenu();
        }
    }).observe(document.documentElement, { attributes: true, attributeFilter: ['lang'] });

    // For debugging from the browser console.
    window.MusicExtender = {
        state: function () {
            return {
                targetMinutes: targetMinutes,
                itemId: current.itemId,
                reportedItemId: reportedItemId,
                loop: current.loop,
                played: current.played,
                jumps: current.jumps,
                lastJump: current.lastJump,
                currentTime: current.audio ? current.audio.currentTime : null
            };
        },
        setTarget: setTarget
    };
})();
