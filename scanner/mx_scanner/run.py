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
ANALYSIS_VERSION = 2

# Temporary files older than this were left by a scan that was killed: a write takes a few seconds
LEFTOVER_AGE = 3600  # seconds

# Folders created by Synology NAS: thumbnails and deleted files
IGNORED_FOLDERS = {"@eaDir", "#recycle"}

# Measured (see README.md): the libraries and the model stay loaded, the spectrograms grow with the number of samples
PROCESS_MEMORY_MB = 800
TRACK_MEMORY_MB_PER_SECOND = 5.5  # up to 48 kHz


class ScanError(Exception):
    """The scan cannot run at all."""


class SharedSidecar(Exception):
    """Writing the sidecar file of a track would hide the loops of another one."""


class Scanner:
    def __init__(self, settings, state, log=print):
        self.settings = settings
        self.state = state
        self.log = log
        self.stopped = threading.Event()
        self._analyzers = []
        self._threads = []
        self._same_sidecar = {}  # file: the other files with the same name and another extension
        self._memory = MemoryBudget(settings.memory - settings.jobs * PROCESS_MEMORY_MB)
        self._fingerprint = (f"v{ANALYSIS_VERSION} min={settings.min_score} suggest={settings.suggest_score} "
                             f"max={settings.max_loops} beats={int(settings.beats)}")

    def run(self):
        """Returns {outcome: number of files}, including "unchanged"."""
        settings = self.settings
        found, leftovers = find_files(settings.music, settings.output == "tags", self.log)
        if settings.output != "tags":
            found = self._one_per_sidecar(found)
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

    def _one_per_sidecar(self, found):
        """song.flac and song.mp3 share one sidecar file, whose positions fit only one of them: the first one."""
        first = {}
        for file in found:
            kept = first.setdefault(files.sidecar_path(file), file)
            if kept != file:
                self._same_sidecar.setdefault(kept, []).append(file)
                if not self.settings.path or matches(file, self.settings.path):
                    self.log(f"WARNING: {file} is not scanned: it has the same {files.SIDECAR_SUFFIX} file as {kept}")
        return list(first.values())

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
            self._scan_file(path, stat, analyzer, row, self._same_sidecar.get(file, []))
            if self.settings.output in ("tags", "both"):
                stat = os.stat(path)  # writing tags changes the file
        except document.UnreadableDocument as e:
            row.update(outcome="unreadable-loops", message=f"existing loops left untouched, {e}")
        except SharedSidecar as e:
            row.update(outcome="shared-sidecar", message=str(e))
        except Exception as e:  # noqa: BLE001 - keep going with the other files
            crashed = isinstance(e, WorkerCrash)
            expected = isinstance(e, (WorkerCrash, detect.AnalysisError, files.TagError))
            if isinstance(e, OSError):
                stat = None  # permissions, full disk: not the fault of the file, which every run must try again
            row.update(outcome="failed", message=str(e) if expected else f"{type(e).__name__}: {e}")
        row["scan_s"] = round(time.monotonic() - started, 1)
        return file, row, stat or _NO_STAT, os.path.exists(files.sidecar_path(path)), crashed

    def _scan_file(self, path, stat, analyzer, row, same_sidecar):
        settings = self.settings
        rate, duration = detect.probe(path)
        row["duration_s"] = round(duration, 1)
        folder = os.path.dirname(path)
        if settings.output != "none" and not os.access(folder, os.W_OK):
            raise PermissionError(f"cannot write in {folder}")
        # What must not be overwritten or hidden is reported before the long analysis
        sidecar, _, _ = self._read_existing(path, rate, rate)
        if settings.output != "tags" and not (sidecar and document.protected(sidecar)):
            self._check_not_hidden([os.path.join(settings.music, other) for other in same_sidecar])

        with self._memory.reserve(TRACK_MEMORY_MB_PER_SECOND * duration * max(1, rate / 48000)):
            if self.stopped.is_set():
                raise WorkerCrash("scan interrupted")
            result = analyzer.analyze(path, settings.beats, settings.timeout)
        if files.version(os.stat(path)) != files.version(stat):  # e.g. it was still being copied into the library
            raise detect.AnalysisError("the file changed during its analysis: the next run will scan it again")

        candidates = result["candidates"]
        # Read again: the loops may have been edited during the analysis.
        rate = result["rate"] or rate
        sidecar, tag, legacy = self._read_existing(path, rate, result["samples"])
        in_sidecar = document.protected(sidecar) if sidecar else []
        in_tags = document.protected_in_tags(tag, legacy)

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
            self._write_tags(path, tag, tagged, stat)
            if settings.output == "tags":
                main = tagged
        fill_row(row, main, len(in_sidecar or in_tags), candidates, rate, result["beats"])

    def _read_existing(self, path, rate, samples):
        """Returns (sidecar document, LOOPS tag document, loop of the legacy tags), each of them possibly None."""
        text = files.read_sidecar(path)
        sidecar = document.parse(text, rate) if text is not None else None
        try:
            tag, legacy = document.parse_tags(files.read_tags(path), rate, samples)
        except document.UnreadableDocument as e:
            # The plugin may understand it. It does not matter if the sidecar file already hides it, and nobody writes it.
            if self.settings.output in ("tags", "both") or not (sidecar and document.protected(sidecar)):
                raise document.UnreadableDocument(f"LOOPS tag: {e}") from e
            tag = legacy = None
        return sidecar, tag, legacy

    @staticmethod
    def _check_not_hidden(others):
        """The plugin reads the shared sidecar file for all of them, instead of their own tags."""
        for path in others:
            try:
                rate, duration = detect.probe(path)
                hidden = document.protected_in_tags(*document.parse_tags(files.read_tags(path), rate, round(duration * rate)))
            except document.UnreadableDocument:
                hidden = True
            except detect.AnalysisError:  # not an audio file for the plugin either
                hidden = False
            if hidden:
                raise SharedSidecar(f"nothing written: the {files.SIDECAR_SUFFIX} file would hide the loops in the tags of "
                                    f"{os.path.basename(path)}. Rename one of the two files, or remove these tags")

    def _write_tags(self, path, old, new, stat):
        current = files.read_tags(path)
        changes = {}
        if new["loops"] and not document.same_content(new, old):
            changes["LOOPS"] = document.dumps(new, indent=None)
        elif not new["loops"] and old:
            changes["LOOPS"] = None

        # The legacy tags are only touched if a scan wrote them: their positions are then in the id of a loop of the LOOPS
        # tag, which stays the same when a person moves that loop.
        legacy = {name: value for name, value in current.items() if name.startswith(("LOOPSTART", "LOOP_", "LOOPLENGTH", "LOOPEND"))}
        found = [rules.found_positions(loop["id"]) for loop in old["loops"]] if old else []
        if not legacy or legacy in [_legacy_tags(*positions) for positions in found if positions]:
            default = document.default_loop(new["loops"])
            wanted = {"LOOPSTART": None, "LOOPLENGTH": None}
            # A loop made by a person gets none: the next scan could not tell whether that person wrote them.
            if default and rules.found_positions(default["id"]) == (default["start"], default["end"]):
                wanted = _legacy_tags(default["start"], default["end"])
            changes.update({name: value for name, value in wanted.items() if value != current.get(name)})
        if changes:
            files.write_tags(path, changes, stat)


def _legacy_tags(start, end):
    return {"LOOPSTART": str(start), "LOOPLENGTH": str(end - start)}


class _NoStat:
    st_size = 0
    st_mtime_ns = 0


_NO_STAT = _NoStat()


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
    return sorted(found), leftovers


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
    detected = [loop for loop in doc["loops"] if loop.get("source") == "auto" and rules.status(loop) != "rejected"]
    accepted = sum(rules.status(loop) == "accepted" for loop in detected)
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
