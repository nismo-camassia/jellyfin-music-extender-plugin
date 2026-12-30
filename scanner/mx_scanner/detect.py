"""Analysis of one audio file: loop candidates (PyMusicLooper) and beats (beat_this).

The heavy libraries are imported when needed, so that the parent process, which only coordinates, stays light.
"""

import json
import os
import re
import subprocess
import sys
import tempfile

MODEL = "/opt/beat_this-final0.ckpt"

_beat_tracker = None


class AnalysisError(Exception):
    """A file that cannot be analyzed, with a message for the report."""


def probe(path):
    """Returns (sample rate, duration in seconds) of the first audio stream."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate:format=duration",
         "-of", "json", path],
        capture_output=True, text=True, errors="replace", timeout=300)
    try:
        info = json.loads(out.stdout)
        rate, duration = int(info["streams"][0]["sample_rate"]), info["format"].get("duration")
    except (ValueError, KeyError, IndexError) as e:
        raise AnalysisError(f"not a readable audio file: {_last_line(out.stderr)}") from e
    return rate, float(duration) if duration else _decoded_duration(path)


def _decoded_duration(path):
    """For a file that does not tell its length, such as a FLAC file written to a pipe: decodes it."""
    out = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-map", "0:a:0", "-f", "null", "-progress", "-", "-"],
                         capture_output=True, text=True, errors="replace", timeout=300)
    times = re.findall(r"^out_time_us=(\d+)", out.stdout, re.MULTILINE)
    if not times:
        raise AnalysisError(f"not a readable audio file: {_last_line(out.stderr)}")
    return int(times[-1]) / 1e6


def analyze(path, with_beats):
    """Returns {"rate", "samples", "candidates": [(start, end, score)] best first, "beats": object or None}."""
    with tempfile.TemporaryDirectory(prefix="mx-") as folder:
        # PyMusicLooper reads a WAV file decoded by ffmpeg, at the original sample rate: its positions are then
        # ffmpeg's samples for every format, and no codec is left to its own decoders.
        wav = os.path.join(folder, "audio.wav")
        out = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-map", "0:a:0", "-c:a", "pcm_f32le", "-rf64", "auto", wav],
            capture_output=True, text=True, errors="replace")
        if out.returncode != 0:
            raise AnalysisError(f"ffmpeg cannot decode it: {_last_line(out.stderr)}")
        audio, candidates = _find_loops(wav)
    if audio is None:
        return {"rate": 0, "samples": 0, "candidates": [], "beats": None}
    from . import seam

    mono = audio.playback_audio.mean(axis=1)
    candidates = [(start, seam.exact_end(audio.playback_audio, mono, audio.rate, start, end), score)
                  for start, end, score in candidates]
    result = {"rate": audio.rate, "samples": audio.length, "candidates": candidates, "beats": None}
    if with_beats:
        del audio
        result["beats"] = _find_beats(mono, result["rate"])
    return result


def _find_loops(wav):
    from pymusiclooper.analysis import find_best_loop_points
    from pymusiclooper.audio import MLAudio
    from pymusiclooper.exceptions import AudioLoadError, LoopNotFoundError

    try:
        audio = MLAudio(wav)
    except AudioLoadError as e:
        if "silence" in str(e) or "No audio data" in str(e):
            return None, []
        raise
    try:
        pairs = find_best_loop_points(audio)
    except LoopNotFoundError:
        pairs = []
    candidates = [(int(p.loop_start), int(p.loop_end), float(p.score)) for p in pairs]
    return audio, [c for c in candidates if 0 <= c[0] < c[1] <= audio.length]


def _find_beats(mono, rate):
    from . import beats

    global _beat_tracker
    if _beat_tracker is None:
        from beat_this.inference import Audio2Beats
        _beat_tracker = Audio2Beats(MODEL)
    found, downbeats = _beat_tracker(mono, rate)
    return beats.to_document(found, downbeats, rate, len(mono))


def _last_line(text):
    lines = text.strip().splitlines()
    return lines[-1] if lines else "no output"


def _warm_up():
    """Run at image build: analyzes a synthetic track, which compiles and caches the numba functions."""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "tone.flac")
        subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
             "aevalsrc='sin(2*PI*(220+110*mod(floor(t*2),4))*t)*exp(-6*mod(t,0.5))|sin(2*PI*330*t)*exp(-6*mod(t,0.5))'"
             ":s=44100:d=24", path],
            check=True)
        result = analyze(path, with_beats=True)
        print(f"warm-up: {len(result['candidates'])} candidates, {len((result['beats'] or {}).get('positions', []))} beats")
        if not result["candidates"]:
            sys.exit("the warm-up found no loop: the analysis is broken")


if __name__ == "__main__" and sys.argv[1:] == ["--warm-up"]:
    os.environ["NUMBA_CACHE_DIR"] = os.environ["MX_NUMBA_CACHE"]
    _warm_up()
