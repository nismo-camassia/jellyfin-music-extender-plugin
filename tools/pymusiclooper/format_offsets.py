"""Measure sample offsets introduced by audio formats and decoders.

Loop points (LOOPSTART / LOOPLENGTH) are stored in samples. They are only
portable if the tool that writes them (PyMusicLooper, which decodes with
librosa -> libsndfile, or ffmpeg for M4A) and the player that reads them count
samples the same way. Lossy codecs add encoder delay / priming samples that
some decoders trim and others don't.

This script generates a reference signal with noise bursts at known
positions, encodes it into several formats and sample rates, decodes each file
with librosa (as PyMusicLooper does) and with ffmpeg (as Jellyfin does), and
measures the offset against the reference by cross-correlation.

Offset > 0: the decoded audio is late (extra samples at the start).

Usage (inside the pymusiclooper container):
    docker compose run --rm -T --entrypoint python pymusiclooper /opt/tools/format_offsets.py [OUT_DIR]

With OUT_DIR (e.g. /work/format-test), the reference WAVs and every encoded
file are kept there, to test other decoders (browsers, players) later.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import warnings

import librosa
import numpy as np
import soundfile as sf
from scipy.signal import correlate

warnings.filterwarnings("ignore")

DURATION = 8.0
RATES = [44100, 48000, 96000]
FORMATS = {
    # name: (extension, ffmpeg encoder args)
    "FLAC": ("flac", ["-c:a", "flac"]),
    "ALAC (m4a)": ("m4a", ["-c:a", "alac"]),
    "AAC (m4a)": ("m4a", ["-c:a", "aac", "-b:a", "192k"]),
    "MP3 CBR": ("mp3", ["-c:a", "libmp3lame", "-b:a", "192k"]),
    "MP3 VBR": ("mp3", ["-c:a", "libmp3lame", "-q:a", "2"]),
    "Vorbis (ogg)": ("ogg", ["-c:a", "libvorbis", "-q:a", "5"]),
    "Opus": ("opus", ["-c:a", "libopus", "-b:a", "160k"]),
    # Control: 1000 samples of silence added on purpose -> must measure +1000
    "CONTROL +1000": ("flac", ["-af", "adelay=delays=1000S:all=1", "-c:a", "flac"]),
    # Degraded files: no gapless info for the decoder (old or third-party encoders)
    "MP3 no LAME tag": ("mp3", ["-c:a", "libmp3lame", "-b:a", "192k", "-write_xing", "0"]),
    "AAC no editlist": ("m4a", ["-c:a", "aac", "-b:a", "192k", "-use_editlist", "0"]),
}
MAX_LAG_SECONDS = 0.2


def reference(rate):
    """Quiet noise floor plus loud noise bursts at irregular known positions."""
    rng = np.random.default_rng(42)
    n = int(DURATION * rate)
    sig = rng.standard_normal(n) * 0.01
    for t in (0.5, 1.7, 3.1, 4.2, 6.6):
        a, b = int(t * rate), int((t + 0.08) * rate)
        sig[a:b] += rng.standard_normal(b - a) * 0.4
    return np.clip(sig, -1, 1).astype(np.float32)


def ffmpeg_decode(path):
    rate = int(subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate",
         "-of", "csv=p=0", path], capture_output=True, text=True, check=True).stdout.strip())
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32), rate


def librosa_decode(path):
    y, rate = librosa.load(path, sr=None, mono=True)
    return y, rate


def offset(decoded, dec_rate, ref, ref_rate):
    if dec_rate != ref_rate:
        ref = librosa.resample(ref, orig_sr=ref_rate, target_sr=dec_rate)
    max_lag = int(MAX_LAG_SECONDS * dec_rate)
    seg = decoded[: len(ref) + max_lag]
    corr = correlate(seg, ref[: len(seg)], mode="full", method="fft")
    lags = np.arange(-len(ref[: len(seg)]) + 1, len(seg))
    window = np.abs(lags) <= max_lag
    lag = int(lags[window][np.argmax(corr[window])])
    return lag, len(decoded) - len(ref)


def fmt(lag, extra, rate):
    return f"{lag:+6d} ({lag / rate * 1000:+6.2f} ms) len{extra:+6d}"


def keep(path, out_dir, name, rate):
    if out_dir:
        safe = "".join(c if c.isalnum() else "_" for c in name).strip("_")
        shutil.copy(path, os.path.join(out_dir, f"{rate}_{safe}{os.path.splitext(path)[1]}"))


def main():
    out_dir = sys.argv[1] if len(sys.argv) > 1 else None
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        print(f"{'format':14} {'src Hz':>6} {'dec Hz':>6}  {'librosa (PyMusicLooper)':32}  {'ffmpeg (Jellyfin)':32}  diff")
        for rate in RATES:
            ref = reference(rate)
            wav = os.path.join(tmp, f"ref_{rate}.wav")
            sf.write(wav, ref, rate, subtype="PCM_24")
            keep(wav, out_dir, "reference", rate)
            for name, (ext, args) in FORMATS.items():
                out = os.path.join(tmp, f"t_{rate}.{ext}")
                r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", wav, *args, out], capture_output=True, text=True)
                if r.returncode != 0:
                    print(f"{name:14} {rate:6}  encode failed: {r.stderr.strip().splitlines()[-1]}")
                    continue
                keep(out, out_dir, name, rate)
                cols = []
                lags = []
                dec_rate = None
                for decode in (librosa_decode, ffmpeg_decode):
                    try:
                        y, dec_rate_i = decode(out)
                        lag, extra = offset(y, dec_rate_i, ref, rate)
                        dec_rate = dec_rate_i
                        lags.append(lag)
                        cols.append(fmt(lag, extra, dec_rate_i))
                    except Exception as e:  # noqa: BLE001 - report and continue
                        lags.append(None)
                        cols.append(f"error: {type(e).__name__}")
                diff = "" if None in lags else f"{lags[1] - lags[0]:+d}"
                print(f"{name:14} {rate:6} {dec_rate or 0:6}  {cols[0]:32}  {cols[1]:32}  {diff}")


if __name__ == "__main__":
    main()
