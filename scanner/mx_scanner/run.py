"""The scan: finds the files to do, analyzes them in parallel, merges and writes the results."""

import fnmatch
import os
import queue
import threading
import time
import unicodedata

from . import detect, document, files, rules
from .worker import Analyzer, WorkerCrash

# Bump it when the analysis changes enough to be worth scanning everything again
ANALYSIS_VERSION = 1

# Temporary files older than this were left by a scan that was killed: a write takes a few seconds
LEFTOVER_AGE = 3600  # seconds

# Folders created by Synology NAS: thumbnails and deleted files
IGNORED_FOLDERS = {"@eaDir", "#recycle"}

# Measured (see README.md): the libraries and the model stay loaded, the spectrograms grow with the length of the track
PROCESS_MEMORY_MB = 800
TRACK_MEMORY_MB_PER_SECOND = 5.5


class ScanError(Exception):
    """The scan cannot run at all."""


class Scanner:
    def __init__(self, settings, state, log=print):
        self.settings = settings
        self.state = state
        self.log = log
        self.stopped = threading.Event()
        self._analyzers = []
        self._threads = []
        self._memory = MemoryBudget(settings.memory - settings.jobs * PROCESS_MEMORY_MB)
        self._fingerprint = (f"v{ANALYSIS_VERSION} min={settings.min_score} suggest={settings.suggest_score} "
                             f"max={settings.max_loops} beats={int(settings.beats)}")

    def run(self):
        """Returns {outcome: number of files}, including "unchanged"."""
        settings = self.settings
        found, leftovers = find_files(settings.music, settings.output == "tags", self.log)
        if settings.output != "none":
            remove_leftovers(leftovers)
        if not found:
            raise ScanError(f"no audio file in {settings.music}: is the music folder mounted there?")
        selected = [f for f in found if matches(f, settings.path)] if settings.path else found
        if not selected:
            raise ScanError(f"no audio file matches the path {settings.path!r}")
        if not settings.path:
            self.state.forget_missing(set(found))

        todo = [f for f in selected if settings.force or not self._is_done(f)]
        counts = {"unchanged": len(selected) - len(todo)}
        self.log(f"{len(selected)} files, {len(todo)} to scan, {counts['unchanged']} unchanged since the last scan")
        if todo and settings.output != "none":
            self._check_writable(selected)

        # Files whose process died (memory, most of the time) get a second chance at the end, one at a time.
        retry = self._scan_all(todo, settings.jobs, counts, may_retry=True)
        if retry:
            self.log(f"Trying again {len(retry)} files that crashed, one at a time")
            self._scan_all(retry, 1, counts, may_retry=False)
        return counts

    def stop(self):
        self.stopped.set()
        for analyzer in self._analyzers:
            analyzer.close()
        deadline = time.monotonic() + 8  # "docker stop" waits 10 s
        for thread in self._threads:  # let a write in progress finish
            thread.join(max(0, deadline - time.monotonic()))

    def _is_done(self, file):
        path = os.path.join(self.settings.music, file)
        try:
            stat = os.stat(path)
        except OSError:  # broken link, or file removed meanwhile: the scan of this file will report it
            return False
        return self.state.is_done(file, stat, self._fingerprint, os.path.exists(files.sidecar_path(path)))

    def _check_writable(self, selected):
        folders = {os.path.dirname(os.path.join(self.settings.music, f)) for f in selected}
        if not any(os.access(folder, os.W_OK) for folder in folders):
            raise ScanError(
                f"cannot write in {self.settings.music}: it is mounted read-only, or belongs to another user than "
                f"{os.geteuid()}:{os.getegid()}. Mount it without ':ro', set the user of the container, or use the "
                "output 'none' to only get a report.")

    def _scan_all(self, todo, jobs, counts, may_retry):
        waiting, results = queue.SimpleQueue(), queue.SimpleQueue()
        for file in todo:
            waiting.put(file)
        jobs = min(jobs, len(todo))

        def work():
            analyzer = Analyzer(max(1, self.settings.cpus // max(1, jobs)))
            self._analyzers.append(analyzer)
            while not self.stopped.is_set():
                try:
                    file = waiting.get_nowait()
                except queue.Empty:
                    break
                results.put(self._scan(file, analyzer))
            analyzer.close()

        self._threads = [threading.Thread(target=work, daemon=True) for _ in range(jobs)]
        for thread in self._threads:
            thread.start()

        retry = []
        for number in range(1, len(todo) + 1):
            file, row, stat, has_sidecar, crashed = results.get()
            if crashed and may_retry:
                retry.append(file)
                self.log(f"[{number}/{len(todo)}] {file}: {row['message']}, will be tried again")
                continue
            self.state.record(file, stat, self._fingerprint, has_sidecar, row)
            counts[row["outcome"]] = counts.get(row["outcome"], 0) + 1
            self.log(f"[{number}/{len(todo)}] {file}: {describe(row)}")
        return retry

    def _scan(self, file, analyzer):
        """Never raises: any problem becomes a "failed" row."""
        path = os.path.join(self.settings.music, file)
        started = time.monotonic()
        row, crashed, stat = {"file": file}, False, None
        try:
            stat = os.stat(path)
            self._scan_file(path, stat, analyzer, row)
            if self.settings.output in ("tags", "both"):
                stat = os.stat(path)  # writing tags changes the file
        except document.UnreadableDocument as e:
            row.update(outcome="unreadable-loops", message=f"existing loops left untouched, {e}")
        except Exception as e:  # noqa: BLE001 - keep going with the other files
            crashed = isinstance(e, WorkerCrash)
            expected = isinstance(e, (WorkerCrash, detect.AnalysisError, files.TagError))
            if isinstance(e, OSError):
                stat = None  # permissions, full disk: not the fault of the file, which every run must try again
            row.update(outcome="failed", message=str(e) if expected else f"{type(e).__name__}: {e}")
        row["scan_s"] = round(time.monotonic() - started, 1)
        return file, row, stat or _NO_STAT, os.path.exists(files.sidecar_path(path)), crashed

    def _scan_file(self, path, stat, analyzer, row):
        settings = self.settings
        rate, duration = detect.probe(path)
        row["duration_s"] = round(duration, 1)
        folder = os.path.dirname(path)
        if settings.output != "none" and not os.access(folder, os.W_OK):
            raise PermissionError(f"cannot write in {folder}")
        self._read_existing(path, rate, rate)  # an unreadable document is reported before the long analysis

        with self._memory.reserve(TRACK_MEMORY_MB_PER_SECOND * duration):
            if self.stopped.is_set():
                raise WorkerCrash("scan interrupted")
            result = analyzer.analyze(path, settings.beats, settings.timeout)
        if _version(os.stat(path)) != _version(stat):  # e.g. it was still being copied into the library
            raise detect.AnalysisError("the file changed during its analysis: the next run will scan it again")

        candidates = result["candidates"]
        # Read again: the loops may have been edited during the analysis.
        rate = result["rate"] or rate
        sidecar, tag, legacy = self._read_existing(path, rate, result["samples"])
        in_sidecar = document.protected(sidecar) if sidecar else []
        # The plugin only looks at the legacy tags when there is no loop in the LOOPS tag.
        in_tags = document.protected(tag) if tag and tag["loops"] else [legacy] if legacy else []

        def merge(existing, inherited, beats):
            return document.merge(existing, inherited, candidates, beats, rate, settings)

        main = merge(sidecar, in_tags, result["beats"])
        if in_tags and main["loops"] == in_tags and not in_sidecar:
            # Nothing was detected: without any loop, the sidecar file does not hide the tags, and needs no copy of them.
            main = merge(sidecar, [], result["beats"])
        if (settings.output in ("sidecar", "both") and not document.same_content(main, sidecar)
                and (sidecar or not document.is_empty(main))):
            files.write_sidecar(path, document.dumps(main))
        if settings.output in ("tags", "both") and os.path.splitext(path)[1].lower() in files.TAG_EXTENSIONS:
            tagged = merge(tag, in_tags or in_sidecar, None)
            self._write_tags(path, tag, tagged)
            if settings.output == "tags":
                main = tagged
        fill_row(row, main, len(in_sidecar or in_tags), candidates, rate, result["beats"])

    def _read_existing(self, path, rate, samples):
        """Returns (sidecar document, LOOPS tag document, loop of the legacy tags), each of them possibly None."""
        text = files.read_sidecar(path)
        sidecar = document.parse(text, rate) if text is not None else None
        tags = files.read_tags(path)
        tag = None
        if tags.get("LOOPS", "").strip():
            try:
                tag = document.parse(tags["LOOPS"], rate)
            except document.UnreadableDocument:
                if self.settings.output in ("tags", "both"):
                    raise
        return sidecar, tag, document.legacy_loop(tags, rate, samples)

    def _write_tags(self, path, old, new):
        current = files.read_tags(path)
        changes = {}
        if new["loops"] and not document.same_content(new, old):
            changes["LOOPS"] = document.dumps(new, indent=None)
        elif not new["loops"] and old:
            changes["LOOPS"] = None

        # The legacy tags are only touched if a scan wrote them: they then match a detected loop of the LOOPS tag.
        legacy = {name: value for name, value in current.items() if name.startswith(("LOOPSTART", "LOOP_", "LOOPLENGTH", "LOOPEND"))}
        ours = {"LOOPSTART", "LOOPLENGTH"} == set(legacy) and any(
            loop.get("source") == "auto" and legacy["LOOPSTART"] == str(loop["start"])
            and legacy["LOOPLENGTH"] == str(loop["end"] - loop["start"]) for loop in (old or {"loops": []})["loops"])
        if ours or not legacy:
            default = document.default_loop(new["loops"])
            wanted = {
                "LOOPSTART": str(default["start"]) if default else None,
                "LOOPLENGTH": str(default["end"] - default["start"]) if default else None,
            }
            changes.update({name: value for name, value in wanted.items() if value != current.get(name)})
        if changes:
            files.write_tags(path, changes)


class _NoStat:
    st_size = 0
    st_mtime_ns = 0


_NO_STAT = _NoStat()


def _version(stat):
    return stat.st_size, stat.st_mtime_ns


class MemoryBudget:
    """Keeps the analyses running at the same time within the available memory, whatever the number of jobs."""

    def __init__(self, total_mb):
        self._total = self._free = max(1, total_mb)
        self._changed = threading.Condition()

    def reserve(self, needed_mb):
        # A track needing more than everything still gets its chance, alone.
        return self._Reservation(self, min(needed_mb, self._total))

    class _Reservation:
        def __init__(self, budget, amount):
            self._budget, self._amount = budget, amount

        def __enter__(self):
            with self._budget._changed:
                self._budget._changed.wait_for(lambda: self._budget._free >= self._amount)
                self._budget._free -= self._amount

        def __exit__(self, *_):
            with self._budget._changed:
                self._budget._free += self._amount
                self._budget._changed.notify_all()


def find_files(music, tags_only, log=print):
    """Returns the audio files of the library, relative to its folder and sorted, and the leftover temporary files."""
    extensions = files.TAG_EXTENSIONS if tags_only else files.EXTENSIONS
    found, leftovers = [], []
    for folder, folders, names in os.walk(music, onerror=lambda e: log(f"WARNING: folder skipped: {e}")):
        folders[:] = sorted(f for f in folders if not f.startswith(".") and f not in IGNORED_FOLDERS)
        for name in names:
            if name.startswith(files.TEMPORARY_PREFIX) and name.endswith(files.TEMPORARY_SUFFIX):
                leftovers.append(os.path.join(folder, name))
            elif os.path.splitext(name)[1].lower() in extensions and not name.startswith("."):
                found.append(os.path.relpath(os.path.join(folder, name), music))
    # Two files with the same name (song.flac, song.mp3) share one sidecar, whose positions fit only one of them.
    unique = {}
    for file in sorted(found):
        unique.setdefault(files.sidecar_path(file), file)
    return sorted(found if tags_only else unique.values()), leftovers


def remove_leftovers(leftovers):
    """Another scan, with another state folder, may be writing right now: only old files are removed."""
    for path in leftovers:
        try:
            if time.time() - os.stat(path).st_mtime > LEFTOVER_AGE:
                os.unlink(path)
        except OSError:
            pass  # read-only folder: reported later, with a clear message


def matches(file, pattern):
    """pattern: a file or a folder, or a pattern such as "AC-DC/*" or "*.mp3", relative to the music folder."""
    file, pattern = (unicodedata.normalize("NFC", text) for text in (file, pattern.strip("/")))
    return file == pattern or file.startswith(pattern + "/") or fnmatch.fnmatchcase(file, pattern)


def fill_row(row, doc, kept, candidates, rate, beats):
    detected = [loop for loop in doc["loops"] if loop.get("source") == "auto" and loop.get("status") != "rejected"]
    accepted = sum(loop.get("status", "accepted") == "accepted" for loop in detected)
    row.update(accepted=accepted, suggested=len(detected) - accepted, kept=kept,
               outcome="accepted" if accepted else "suggested" if detected else "no-loop")
    if candidates:
        start, end, score = candidates[0]
        lengths = [e - s for s, e, _ in candidates[:rules.CONSISTENT_CANDIDATES]]
        row.update(best_score=round(score, 4), best_start_s=round(start / rate, 3), best_end_s=round(end / rate, 3),
                   best_length_s=round((end - start) / rate, 3))
        if len(lengths) == rules.CONSISTENT_CANDIDATES:
            row["top3_spread_ms"] = round(1000 * (max(lengths) - min(lengths)) / rate, 1)
    if beats:
        row.update(tempo=beats["tempo"], beats=len(beats["positions"]))


def describe(row):
    if "message" in row:
        return f"{row['outcome']}: {row['message']}"
    text = {"accepted": f"{row['accepted']} accepted, {row['suggested']} suggested",
            "suggested": f"{row['suggested']} suggested"}.get(row["outcome"], "no loop")
    if row["kept"]:
        text += f", {row['kept']} kept"
    if "best_score" in row:
        text += f", best score {row['best_score']:.4f}"
    if "tempo" in row:
        text += f", {row['tempo']:.0f} BPM"
    return f"{text} ({row['scan_s']:.0f} s)"
