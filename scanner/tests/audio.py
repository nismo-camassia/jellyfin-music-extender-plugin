"""Synthetic audio for the tests: no commercial track is needed."""

import json
import os
import subprocess

import numpy as np
import soundfile

ENCODERS = {
    ".flac": ["-c:a", "flac"],
    ".m4a": ["-c:a", "alac"],
    ".mp3": ["-c:a", "libmp3lame", "-b:a", "192k"],
    ".ogg": ["-c:a", "libvorbis", "-q:a", "5"],
    ".opus": ["-c:a", "libopus", "-b:a", "160k"],
    ".wav": ["-c:a", "pcm_s16le"],
}


def encode(source, target, *extra):
    encoder = ENCODERS[os.path.splitext(target)[1]]
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", source, *encoder, *extra, target], check=True)


def tone(target, rate=44100, seconds=1, *extra):
    """A short file with real tags and audio, when its content does not matter."""
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"sine=frequency=440:sample_rate={rate}:duration={seconds}", *ENCODERS[os.path.splitext(target)[1]],
                    *extra, target], check=True)


def song(target, rate, bpm=120, offset=0.5, bars=8, repeats=3):
    """Drums and chords: a pattern of a few bars played several times. Returns (beat times, loop length in seconds)."""
    beat = 60 / bpm
    beats = offset + np.arange(bars * 4 * repeats) * beat
    signal = np.zeros(int((beats[-1] + 2) * rate))
    noise = np.random.default_rng(3).standard_normal(int(0.2 * rate))
    t = np.arange(len(noise)) / rate
    drums = [np.sin(2 * np.pi * (50 * t + 1.5 * (1 - np.exp(-t * 40)))) * np.exp(-t * 25), noise * np.exp(-t * 35) * 0.5]
    hat = np.diff(noise, append=0) * np.exp(-t * 120) * 0.3
    roots = np.random.default_rng(5).integers(0, 12, bars * 2)

    def add(sound, time):
        start = round(time * rate)
        length = min(len(sound), len(signal) - start)
        signal[start:start + length] += sound[:length]

    for i, time in enumerate(beats):
        add(drums[i % 2], time)
        add(hat, time)
        add(hat, time + beat / 2)
        if i % 2 == 0:
            s = np.arange(int(2 * beat * rate)) / rate
            root = 220 * 2 ** (roots[i // 2 % len(roots)] / 12)
            add(sum(np.sin(2 * np.pi * root * ratio * s) for ratio in (1, 1.25, 1.5)) * 0.15 * np.exp(-s), time)
    source = target + ".source.wav"
    soundfile.write(source, 0.7 * signal / np.abs(signal).max(), rate, subtype="PCM_16")
    encode(source, target)
    os.unlink(source)
    return beats, bars * 4 * beat


def decoded_samples(path):
    """(sample rate, number of samples) as ffmpeg decodes the file."""
    info = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate", "-of", "json", path],
        capture_output=True, check=True).stdout)
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-ac", "1", "-f", "s16le", "-"],
                         capture_output=True, check=True).stdout
    return int(info["streams"][0]["sample_rate"]), len(raw) // 2
