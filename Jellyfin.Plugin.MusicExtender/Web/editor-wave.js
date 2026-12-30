/*
 * Music Extender: the waveforms of the loop editor (issue #8). A Lane shows a few seconds around a marker, the Overview
 * shows the whole track. They draw what they are given and report gestures; editor.js decides what they do.
 *
 * Why not wavesurfer.js: it scrolls an element as wide as the zoomed track. A marker close to the start or to the end of
 * the track, which is common for loops, cannot be centred in it, and Firefox limits the width of elements, so that far
 * into a zoomed track the wrong part is shown.
 */
(function () {
    'use strict';

    const core = window.MusicExtenderEditorCore;

    const BARS_HEIGHT = 17;
    const RULER_HEIGHT = 18;
    /** Movement, in pixels, below which a press is a click. */
    const CLICK_TOLERANCE = 4;
    /** Views scrolled per second when a marker is held at the edge. */
    const EDGE_SPEED = 0.9;

    function element(className, parent) {
        const el = document.createElement('div');
        el.className = className;
        if (parent) {
            parent.appendChild(el);
        }

        return el;
    }

    /** Common to both: a canvas that follows the size of its element and the density of the screen. */
    class Surface {
        constructor(className, onResize) {
            this.element = element(className);
            this.canvas = document.createElement('canvas');
            this.canvas.setAttribute('aria-hidden', 'true');
            this.element.appendChild(this.canvas);
            this.width = 0;
            this.height = 0;
            this.observer = new ResizeObserver(() => {
                this.width = this.element.clientWidth;
                this.height = this.element.clientHeight;
                onResize();
            });
            this.observer.observe(this.element);
        }

        /** Clears the canvas. Returns its context, in screen pixels, or null if there is nothing to draw on. */
        begin() {
            const ratio = window.devicePixelRatio || 1;
            const w = Math.round(this.width * ratio);
            const h = Math.round(this.height * ratio);
            if (w === 0 || h === 0) {
                return null;
            }

            if (this.canvas.width !== w || this.canvas.height !== h) {
                this.canvas.width = w;
                this.canvas.height = h;
            }

            this.ratio = ratio;
            const g = this.canvas.getContext('2d');
            g.setTransform(1, 0, 0, 1, 0, 0);
            g.globalAlpha = 1;
            g.clearRect(0, 0, w, h);
            const style = getComputedStyle(this.element);
            this.ink = style.color;
            this.accent = style.getPropertyValue('--mxe-accent').trim() || '#00a4dc';
            g.font = Math.round(11 * ratio) + 'px ' + style.fontFamily;
            return g;
        }

        fill(g, color, alpha, x, y, w, h) {
            g.globalAlpha = alpha;
            g.fillStyle = color;
            g.fillRect(x, y, w, h);
            g.globalAlpha = 1;
        }

        destroy() {
            this.observer.disconnect();
            // Frees the bitmap at once.
            this.canvas.width = 0;
            this.canvas.height = 0;
        }
    }

    /**
     * Draws the columns from one to another: the extremes, with the mean level on top. One rectangle at a time: filling
     * them all as a single path takes twenty times longer in Firefox.
     */
    function drawColumns(g, columns, from, to, middle, scale) {
        const alpha = g.globalAlpha;
        g.globalAlpha = alpha * 0.5;
        for (let x = from; x < to; x++) {
            if (columns.max[x] === columns.max[x]) { // not NaN
                g.fillRect(x, middle - columns.max[x] * scale, 1, Math.max(1, (columns.max[x] - columns.min[x]) * scale));
            }
        }

        g.globalAlpha = alpha;
        for (let x = from; x < to; x++) {
            if (columns.rms[x] > 0) {
                g.fillRect(x, middle - columns.rms[x] * scale, 1, columns.rms[x] * scale * 2);
            }
        }
    }

    /**
     * Calls draw(from, to) for each part of the canvas: in the loop with the accent colour, out of it in grey. a and b are
     * the edges of the loop.
     */
    function insideAndOutside(g, surface, a, b, draw) {
        const w = surface.canvas.width;
        const from = core.clamp(a, 0, w);
        const to = core.clamp(b, 0, w);
        [[from, to, surface.accent, 1], [0, from, surface.ink, 0.45], [to, w, surface.ink, 0.45]].forEach(function (part) {
            if (part[1] > part[0]) {
                g.fillStyle = g.strokeStyle = part[2];
                g.globalAlpha = part[3];
                draw(part[0], part[1]);
                g.globalAlpha = 1;
            }
        });
    }

    /**
     * handlers: grab(), drag(sample), drop(), scroll(samples), listen(sample), zoom(factor), centre().
     * update() receives { rate, total, loop, centre, span, grid, summary }: centre and span, in samples, are what is
     * shown; summary is null until the sound is loaded.
     */
    class Lane extends Surface {
        constructor(which, handlers) {
            super('mxeLaneView', () => this.draw());
            this.which = which;
            this.handlers = handlers;
            this.view = null;
            this.dragging = false;
            this.endDrag = null;

            this.playhead = element('mxePlayhead', this.element);
            this.playhead.hidden = true;
            this.marker = element('mxeMarker', this.element);
            this.marker.innerHTML = '<span class="mxeFlag"></span>';
            this.marker.firstChild.textContent = which === 'start' ? 'A' : 'B';
            this.marker.setAttribute('role', 'slider');
            this.marker.tabIndex = 0;

            this.listenToPointers();
            this.element.addEventListener('wheel', (e) => this.onWheel(e), { passive: false });
        }

        update(view) {
            this.view = view;
            this.draw();
        }

        /** Samples per pixel of the canvas, and the number of the first column: whole columns, so nothing flickers. */
        measure() {
            const columns = Math.max(1, this.canvas.width);
            this.perColumn = this.view.span / columns;
            this.first = Math.round((this.view.centre - this.view.span / 2) / this.perColumn);
        }

        column(sample) {
            return sample / this.perColumn - this.first;
        }

        /** The sample under a horizontal position in the page. */
        sampleAt(clientX) {
            const x = clientX - this.element.getBoundingClientRect().left;
            return (x * this.ratio + this.first) * this.perColumn;
        }

        draw() {
            const g = this.view && this.begin();
            if (!g) {
                return;
            }

            this.measure();
            const v = this.view;
            const w = this.canvas.width;
            const h = this.canvas.height;
            const top = Math.round(BARS_HEIGHT * this.ratio);
            const bottom = h - Math.round(RULER_HEIGHT * this.ratio);
            const a = Math.round(this.column(v.loop.start));
            const b = Math.round(this.column(v.loop.end));

            const from = core.clamp(a, 0, w);
            this.fill(g, this.accent, 0.1, from, top, core.clamp(b, 0, w) - from, bottom - top);
            if (v.summary) {
                this.drawWave(g, top, bottom, a, b);
            }

            this.drawBeyond(g, Math.round(this.column(0)), Math.round(this.column(v.total)), top, bottom);
            this.drawBeats(g, top, bottom);
            this.drawRuler(g, bottom);

            const x = Math.round(this.column(v.loop[this.which]));
            this.marker.style.transform = 'translateX(' + x / this.ratio + 'px)';
            this.marker.classList.toggle('mxeHidden', x < -1 || x > w + 1);
        }

        drawWave(g, top, bottom, a, b) {
            const summary = this.view.summary;
            const middle = (top + bottom) / 2;
            const scale = (bottom - top) / 2 * 0.94 / Math.max(summary.peak, 0.02);
            const w = this.canvas.width;
            if (this.perColumn >= 4) {
                const columns = core.waveColumns(summary, this.first, this.perColumn, w);
                insideAndOutside(g, this, a, b, function (from, to) {
                    drawColumns(g, columns, from, to, middle, scale);
                });
                return;
            }

            // Close enough to draw the samples themselves, one line per channel.
            const from = Math.max(0, Math.floor(this.first * this.perColumn) - 1);
            const to = Math.min(summary.length - 1, Math.ceil((this.first + w) * this.perColumn) + 1);
            const channels = from <= to ? summary.read(from, to + 1) : [];
            const dots = 1 / this.perColumn > 7 * this.ratio;
            insideAndOutside(g, this, a, b, (left, right) => {
                g.save();
                g.beginPath();
                g.rect(left, 0, right - left, this.canvas.height);
                g.clip();
                g.lineWidth = 1.25 * this.ratio;
                g.lineJoin = 'round';
                channels.forEach((samples) => {
                    g.beginPath();
                    for (let i = from; i <= to; i++) {
                        g.lineTo(this.column(i), middle - samples[i - from] * scale);
                    }

                    g.stroke();
                    for (let i = from; dots && i <= to; i++) {
                        const size = 3 * this.ratio;
                        g.fillRect(this.column(i) - size / 2, middle - samples[i - from] * scale - size / 2, size, size);
                    }
                });
                g.restore();
            });
        }

        /** Before the start and after the end of the track. */
        drawBeyond(g, start, end, top, bottom) {
            const w = this.canvas.width;
            [[0, Math.min(start, w), start], [Math.max(end, 0), w, end]].forEach((zone) => {
                if (zone[1] <= zone[0]) {
                    return;
                }

                g.save();
                g.beginPath();
                g.rect(zone[0], top, zone[1] - zone[0], bottom - top);
                g.clip();
                g.strokeStyle = this.ink;
                g.globalAlpha = 0.13;
                g.lineWidth = this.ratio;
                g.beginPath();
                const step = 9 * this.ratio;
                const height = bottom - top;
                // From the edge of the track, so that the stripes move with it.
                for (let x = zone[2] - Math.ceil((zone[2] - zone[0] + height) / step) * step; x < zone[1]; x += step) {
                    g.moveTo(x, bottom);
                    g.lineTo(x + height, top);
                }

                g.stroke();
                g.restore();
                this.fill(g, this.ink, 0.45, zone[2], top, this.ratio, height);
            });
        }

        drawBeats(g, top, bottom) {
            const grid = this.view.grid;
            if (!grid) {
                return;
            }

            const w = this.canvas.width;
            const line = Math.max(1, Math.round(this.ratio));
            const start = core.lowerBound(grid.positions, this.first * this.perColumn);
            const end = core.lowerBound(grid.positions, (this.first + w) * this.perColumn);
            const beatWidth = end - start > 1 ? w / (end - start) / this.ratio : Infinity;
            const flag = this.column(this.view.loop[this.which]);
            let lastLabel = -Infinity;
            g.textBaseline = 'middle';
            g.textAlign = 'left';
            for (let i = start; i < end; i++) {
                const bar = grid.bars.get(i);
                if (bar === undefined && beatWidth < 5 && grid.bars.size > 0 || beatWidth < 1.5) {
                    continue;
                }

                const x = Math.round(this.column(grid.positions[i]));
                const strong = bar !== undefined;
                this.fill(g, this.ink, strong ? 0.6 : 0.26, x, strong ? 0 : top, line, strong ? bottom : bottom - top);
                // The number would be half hidden by the flag of the marker.
                const hidden = x > flag - 36 * this.ratio && x < flag + 10 * this.ratio;
                if (strong && !hidden && x - lastLabel > 30 * this.ratio) {
                    g.globalAlpha = 0.75;
                    g.fillStyle = this.ink;
                    g.fillText(String(bar), x + 4 * this.ratio, top / 2 + this.ratio);
                    lastLabel = x;
                }
            }

            g.globalAlpha = 1;
        }

        drawRuler(g, bottom) {
            const v = this.view;
            const perSecond = v.rate / this.perColumn;
            const step = core.rulerStep(1 / perSecond, 74 * this.ratio);
            const decimals = Math.max(0, -Math.floor(Math.log10(step) + 1e-9));
            const last = Math.min(v.total, (this.first + this.canvas.width) * this.perColumn) / v.rate;
            g.textBaseline = 'middle';
            g.textAlign = 'left';
            for (let i = Math.max(0, Math.ceil(this.first * this.perColumn / v.rate / step)); i * step <= last; i++) {
                const x = Math.round(this.column(i * step * v.rate));
                this.fill(g, this.ink, 0.5, x, bottom, this.ratio, 6 * this.ratio);
                g.globalAlpha = 0.65;
                g.fillStyle = this.ink;
                const label = core.formatTime(i * step, decimals);
                if (x + 6 * this.ratio + g.measureText(label).width < this.canvas.width) {
                    g.fillText(label, x + 4 * this.ratio, bottom + (RULER_HEIGHT / 2 + 1) * this.ratio);
                }
            }

            g.globalAlpha = 1;
        }

        showPlayhead(sample) {
            const x = sample === null || !this.view ? -1 : this.column(sample) / this.ratio;
            const visible = x >= 0 && x <= this.width;
            this.playhead.hidden = !visible;
            if (visible) {
                this.playhead.style.transform = 'translateX(' + x + 'px)';
            }
        }

        // ------------------------------------------------------------ gestures

        listenToPointers() {
            const pointers = new Map(); // on the waveform, not on the marker
            let press = null;           // { x, centre, moved } of a press on the waveform
            let pinch = 0;              // distance between two fingers
            const distance = () => {
                const xs = Array.from(pointers.values());
                return Math.abs(xs[0] - xs[1]);
            };

            this.element.addEventListener('pointerdown', (e) => {
                if (e.button !== 0 || !this.view || e.target.closest('button')) {
                    return;
                }

                if (e.target.closest('.mxeMarker')) {
                    if (!this.dragging) { // by another finger
                        this.dragMarker(e);
                    }

                    return;
                }

                this.element.setPointerCapture(e.pointerId);
                pointers.set(e.pointerId, e.clientX);
                press = pointers.size === 1 ? { x: e.clientX, last: e.clientX, moved: false } : null;
                pinch = pointers.size === 2 ? distance() : 0;
            });

            this.element.addEventListener('pointermove', (e) => {
                if (!pointers.has(e.pointerId)) {
                    return;
                }

                pointers.set(e.pointerId, e.clientX);
                if (pinch > 0 && pointers.size === 2) {
                    const now = Math.max(20, distance());
                    this.handlers.zoom(pinch / now);
                    pinch = now;
                } else if (press && (press.moved || Math.abs(e.clientX - press.x) > CLICK_TOLERANCE)) {
                    press.moved = true;
                    this.element.classList.add('mxePanning');
                    this.handlers.scroll((press.last - e.clientX) * this.ratio * this.perColumn);
                    press.last = e.clientX;
                }
            });

            const release = (e) => {
                if (!pointers.delete(e.pointerId)) {
                    return;
                }

                this.element.classList.remove('mxePanning');
                if (e.type === 'pointerup' && press && !press.moved) {
                    this.handlers.listen(this.sampleAt(e.clientX));
                }

                press = null;
                pinch = 0;
            };
            this.element.addEventListener('pointerup', release);
            this.element.addEventListener('pointercancel', release);
        }

        dragMarker(down) {
            const marker = this.marker;
            const markerX = this.element.getBoundingClientRect().left + this.column(this.view.loop[this.which]) / this.ratio;
            const offset = down.clientX - markerX;
            let x = down.clientX;
            let moved = false;
            let frame = 0;
            let before = 0;

            // Keeps the view scrolling while the marker is held at an edge.
            const scroll = (now) => {
                const elapsed = before ? Math.min(0.1, (now - before) / 1000) : 0;
                before = now;
                const local = x - offset - this.element.getBoundingClientRect().left;
                const speed = core.edgeScroll(local, this.width, Math.min(56, this.width * 0.1));
                if (speed !== 0) {
                    this.handlers.scroll(speed * elapsed * EDGE_SPEED * this.view.span);
                    this.handlers.drag(this.sampleAt(x - offset));
                }

                frame = requestAnimationFrame(scroll);
            };
            const move = (e) => {
                if (e.pointerId !== down.pointerId) {
                    return;
                }

                x = e.clientX;
                if (!moved && Math.abs(x - down.clientX) < 2) {
                    return;
                }

                if (!moved) {
                    moved = true;
                    this.handlers.grab();
                    frame = requestAnimationFrame(scroll);
                }

                this.handlers.drag(this.sampleAt(x - offset));
            };
            const up = (e) => {
                if (e.pointerId !== down.pointerId) {
                    return;
                }

                this.endDrag();
                if (moved) {
                    this.handlers.drop();
                }
            };

            this.endDrag = () => {
                cancelAnimationFrame(frame);
                marker.removeEventListener('pointermove', move);
                marker.removeEventListener('pointerup', up);
                marker.removeEventListener('pointercancel', up);
                this.dragging = false;
                this.endDrag = null;
                this.element.classList.remove('mxeDragging');
            };
            this.dragging = true;
            this.element.classList.add('mxeDragging');
            marker.setPointerCapture(down.pointerId);
            marker.addEventListener('pointermove', move);
            marker.addEventListener('pointerup', up);
            marker.addEventListener('pointercancel', up);
            marker.focus({ preventScroll: true });
            down.preventDefault();
        }

        onWheel(e) {
            if (!this.view) {
                return;
            }

            const unit = e.deltaMode === 1 ? 16 : 1; // Firefox counts lines
            if (e.ctrlKey || e.metaKey) {
                e.preventDefault();
                this.handlers.zoom(Math.exp(core.clamp(e.deltaY * unit, -40, 40) * 0.01));
            } else if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
                e.preventDefault();
                this.handlers.scroll((e.deltaX || e.deltaY) * unit * this.ratio * this.perColumn);
            }
        }

        destroy() {
            if (this.endDrag) {
                this.endDrag(); // the editor was left with the marker held
            }

            super.destroy();
        }
    }

    /** The whole track. handlers: grab(), drag(which, sample), drop(which), listen(sample). */
    class Overview extends Surface {
        constructor(handlers) {
            super('mxeOverview', () => this.draw());
            this.view = null;
            this.columns = null;
            this.handles = {};
            ['start', 'end'].forEach((which) => {
                const handle = element('mxeHandle mxeHandle-' + which, this.element);
                handle.textContent = which === 'start' ? 'A' : 'B';
                this.handles[which] = handle;
            });
            this.playhead = element('mxePlayhead', this.element);
            this.playhead.hidden = true;

            this.element.addEventListener('pointerdown', (e) => {
                if (e.button !== 0 || !this.view) {
                    return;
                }

                const which = ['start', 'end'].find((w) => this.handles[w] === e.target);
                if (!which) {
                    handlers.listen(this.sampleAt(e.clientX));
                    return;
                }

                const handle = this.handles[which];
                const offset = e.clientX - this.element.getBoundingClientRect().left - this.x(this.view.loop[which]);
                let moved = false;
                const move = (m) => {
                    if (!moved && Math.abs(m.clientX - e.clientX) < 2) {
                        return;
                    }

                    if (!moved) {
                        moved = true;
                        handlers.grab(which);
                    }

                    handlers.drag(which, this.sampleAt(m.clientX - offset));
                };
                const up = () => {
                    handle.removeEventListener('pointermove', move);
                    handle.removeEventListener('pointerup', up);
                    handle.removeEventListener('pointercancel', up);
                    if (moved) {
                        handlers.drop(which);
                    }
                };
                handle.setPointerCapture(e.pointerId);
                handle.addEventListener('pointermove', move);
                handle.addEventListener('pointerup', up);
                handle.addEventListener('pointercancel', up);
                e.preventDefault();
            });
        }

        /** view: { rate, total, loop, summary, windows: [[from, to]] }, windows being what the lanes show. */
        update(view) {
            this.view = view;
            this.draw();
        }

        x(sample) {
            return core.clamp(sample / this.view.total, 0, 1) * this.width;
        }

        sampleAt(clientX) {
            const x = clientX - this.element.getBoundingClientRect().left;
            return core.clamp(x / this.width, 0, 1) * this.view.total;
        }

        draw() {
            const g = this.view && this.begin();
            if (!g) {
                return;
            }

            const v = this.view;
            const w = this.canvas.width;
            const h = this.canvas.height;
            const a = Math.round(this.x(v.loop.start) * this.ratio);
            const b = Math.round(this.x(v.loop.end) * this.ratio);
            this.fill(g, this.accent, 0.14, a, 0, b - a, h);
            if (v.summary) {
                if (!this.columns || this.columns.min.length !== w || this.columns.of !== v.summary) {
                    this.columns = core.waveColumns(v.summary, 0, v.total / w, w);
                    this.columns.of = v.summary;
                }

                insideAndOutside(g, this, a, b, (from, to) => {
                    drawColumns(g, this.columns, from, to, h / 2, h / 2 * 0.9 / Math.max(v.summary.peak, 0.02));
                });
            }

            // What the lanes show: a line under the waveform.
            v.windows.forEach((range) => {
                const from = this.x(range[0]) * this.ratio;
                const size = Math.max(3 * this.ratio, this.x(range[1]) * this.ratio - from);
                this.fill(g, this.ink, 0.7, from, h - 2 * this.ratio, size, 2 * this.ratio);
            });
            this.handles.start.style.transform = 'translateX(' + a / this.ratio + 'px)';
            this.handles.end.style.transform = 'translateX(' + b / this.ratio + 'px)';
        }

        showPlayhead(sample) {
            this.playhead.hidden = sample === null || !this.view;
            if (!this.playhead.hidden) {
                this.playhead.style.transform = 'translateX(' + this.x(sample) + 'px)';
            }
        }
    }

    window.MusicExtenderEditorWave = { Lane: Lane, Overview: Overview };
})();
