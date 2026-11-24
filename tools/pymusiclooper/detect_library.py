"""Detect loop points for a whole folder and build a test library with sidecar files.

For each audio file under SOURCE, runs PyMusicLooper (top N candidates), copies the
file to the same relative path under DEST, and writes a sidecar next to the copy
(<name>.loops.json, format v1, see docs/loop-format.md). The best candidate is the
default loop, the others are kept as alternatives (source "auto", with their score).
Source files are never modified.

A summary is written to DEST/detection.tsv; tracks with no candidate get no sidecar.
Already processed files (sidecar present) are skipped, so the script can be resumed.

Usage (inside the pymusiclooper container):
    docker compose run --rm -T --entrypoint python pymusiclooper \
        /opt/tools/detect_library.py /music /work/library [--jobs 3] [--top 3]
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

EXTENSIONS = {".flac", ".mp3", ".m4a", ".ogg", ".opus", ".wav"}


def sample_rate(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate",
         "-of", "default=nw=1:nk=1", path],
        capture_output=True, text=True, check=True)
    return int(out.stdout.strip())


def duration(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", path],
        capture_output=True, text=True, check=True)
    return float(out.stdout.strip())


_worker = threading.local()
_worker_ids = iter(range(1000))
_worker_lock = threading.Lock()


def numba_env():
    """Each worker gets its own numba cache: parallel processes writing the shared one crash (segfault)."""
    if not hasattr(_worker, "env"):
        with _worker_lock:
            n = next(_worker_ids)
        _worker.env = dict(os.environ, NUMBA_CACHE_DIR=f"/tmp/numba-cache-{n}")
    return _worker.env


def run_pymusiclooper(path, top):
    return subprocess.run(
        ["pymusiclooper", "export-points", "--path", path, "--alt-export-top", str(top)],
        capture_output=True, text=True, timeout=1800, env=numba_env(), cwd="/tmp")


def detect(path, top):
    """Returns [(start, end, note_distance, loudness_difference, score)], best first."""
    out = run_pymusiclooper(path, top)
    if out.returncode != 0:
        out = run_pymusiclooper(path, top)  # one retry
    candidates = []
    for line in out.stdout.splitlines():
        parts = line.split()
        if len(parts) == 5:
            try:
                start, end = int(parts[0]), int(parts[1])
                candidates.append((start, end, float(parts[2]), float(parts[3]), float(parts[4])))
            except ValueError:
                pass
    if not candidates and out.returncode != 0:
        lines = (out.stderr + out.stdout).strip().splitlines()
        raise RuntimeError(f"exit {out.returncode}: {lines[-1] if lines else 'no output'}")
    return candidates


def process(src, rel, dest_root, top):
    dest = os.path.join(dest_root, rel)
    sidecar = os.path.splitext(dest)[0] + ".loops.json"
    if os.path.exists(sidecar):
        return rel, None, "skipped"

    t0 = time.time()
    rate = sample_rate(src)
    length = duration(src)
    candidates = detect(src, top)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.copy2(src, dest)
    if not candidates:
        return rel, {"rate": rate, "duration": length, "candidates": []}, f"no loop ({time.time() - t0:.0f} s)"

    loops = []
    for i, (start, end, _, _, score) in enumerate(candidates):
        loops.append({
            "id": "auto-%d" % (i + 1),
            "name": "Auto #%d" % (i + 1),
            "start": start,
            "end": end,
            "source": "auto",
            "score": round(score, 4),
            "default": i == 0,
        })
    with open(sidecar, "w", encoding="utf-8") as f:
        json.dump({"version": 1, "sampleRate": rate, "loops": loops}, f, indent=2, ensure_ascii=False)
    return rel, {"rate": rate, "duration": length, "candidates": candidates}, f"ok ({time.time() - t0:.0f} s)"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source")
    parser.add_argument("dest")
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--top", type=int, default=3)
    args = parser.parse_args()

    files = []
    for root, _, names in os.walk(args.source):
        for name in sorted(names):
            if os.path.splitext(name)[1].lower() in EXTENSIONS and not name.startswith("."):
                path = os.path.join(root, name)
                files.append((path, os.path.relpath(path, args.source)))
    files.sort(key=lambda f: f[1])
    print(f"{len(files)} files", flush=True)

    os.makedirs(args.dest, exist_ok=True)
    summary = os.path.join(args.dest, "detection.tsv")
    new_summary = not os.path.exists(summary)
    with open(summary, "a", encoding="utf-8") as tsv, ThreadPoolExecutor(args.jobs) as pool:
        if new_summary:
            tsv.write("file\tduration_s\tloop_start_s\tloop_end_s\tloop_length_s\tnote_distance\tloudness_difference\tscore\n")
        futures = {pool.submit(process, src, rel, args.dest, args.top): rel for src, rel in files}
        for done, future in enumerate(as_completed(futures), 1):
            rel = futures[future]
            try:
                rel, result, status = future.result()
            except Exception as e:  # noqa: BLE001 - keep going with the other files
                print(f"[{done}/{len(files)}] {rel}: ERROR {e}", flush=True)
                tsv.write(f"{rel}\t\t\t\t\t\t\tERROR\n")
                tsv.flush()
                continue
            print(f"[{done}/{len(files)}] {rel}: {status}", flush=True)
            if result is None:
                continue
            rate = result["rate"]
            if result["candidates"]:
                s, e, nd, ld, score = result["candidates"][0]
                tsv.write(f"{rel}\t{result['duration']:.1f}\t{s / rate:.3f}\t{e / rate:.3f}\t{(e - s) / rate:.3f}"
                          f"\t{nd:.4f}\t{ld:.4f}\t{score:.4f}\n")
            else:
                tsv.write(f"{rel}\t{result['duration']:.1f}\t\t\t\t\t\tNONE\n")
            tsv.flush()


if __name__ == "__main__":
    sys.exit(main())
