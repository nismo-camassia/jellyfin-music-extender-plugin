"""Generate the small audio fixtures used by the plugin unit tests.

Each fixture is a 3-second tone with loop metadata in one of the supported
representations (see docs/loop-format.md). Run inside the pymusiclooper tool
container, which has ffmpeg and mutagen:

    docker compose run --rm -T -v "$PWD/tests/Jellyfin.Plugin.MusicExtender.Tests/Fixtures:/out" \
        --entrypoint python pymusiclooper /opt/tools/make_fixtures.py /out

The expected values are asserted in LoopFileReaderTests.cs: keep both in sync.
"""

import json
import os
import subprocess
import sys

from mutagen.flac import FLAC
from mutagen.id3 import ID3, TXXX
from mutagen.mp4 import MP4, MP4FreeForm
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

OUT = sys.argv[1] if len(sys.argv) > 1 else "fixtures"


def encode(name, rate, args):
    path = os.path.join(OUT, name)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate={rate}:duration=3",
         "-ac", "1", *args, path],
        check=True)
    return path


def vorbis(path, cls, **tags):
    f = cls(path)
    for k, v in tags.items():
        f[k] = v
    f.save()


def mp4(path, **tags):
    f = MP4(path)
    for k, v in tags.items():
        f.tags[f"----:com.apple.iTunes:{k}"] = [MP4FreeForm(v.encode())]
    f.save()


def id3(path, **tags):
    f = ID3(path)
    for k, v in tags.items():
        f.add(TXXX(encoding=3, desc=k, text=[v]))
    f.save()


LOOPS_JSON = json.dumps({
    "version": 1,
    "sampleRate": 44100,
    "loops": [
        {"id": "main", "name": "Main", "start": 22050, "end": 110250, "xfadeMs": 0, "source": "manual", "default": True},
        {"id": "short", "name": "Short", "start": 44100, "end": 88200, "xfadeMs": 40, "source": "auto", "score": 0.97},
    ],
})

FLAC_ARGS = ["-c:a", "flac"]

os.makedirs(OUT, exist_ok=True)

# Legacy LOOPSTART / LOOPLENGTH, in samples, one per container format
vorbis(encode("legacy.flac", 44100, FLAC_ARGS), FLAC, LOOPSTART="44100", LOOPLENGTH="88200")
vorbis(encode("legacy.ogg", 44100, ["-c:a", "libvorbis"]), OggVorbis, LOOPSTART="44100", LOOPLENGTH="88200")
vorbis(encode("legacy.opus", 48000, ["-c:a", "libopus"]), OggOpus, LOOPSTART="48000", LOOPLENGTH="96000")
mp4(encode("legacy-alac.m4a", 44100, ["-c:a", "alac"]), LOOPSTART="44100", LOOPLENGTH="88200")
mp4(encode("legacy-aac.m4a", 44100, ["-c:a", "aac"]), LOOPSTART="44100", LOOPLENGTH="88200")
id3(encode("legacy.mp3", 44100, ["-c:a", "libmp3lame"]), LOOPSTART="44100", LOOPLENGTH="88200")

# Variants of the legacy tags
vorbis(encode("loop-start-end.flac", 44100, FLAC_ARGS), FLAC, LOOP_START="22050", LOOP_END="110250")
vorbis(encode("seconds.flac", 44100, FLAC_ARGS), FLAC, LOOPSTART="0.5", LOOPLENGTH="1.5")
vorbis(encode("start-only.flac", 44100, FLAC_ARGS), FLAC, LOOPSTART="44100")
vorbis(encode("rate-48000.flac", 48000, FLAC_ARGS), FLAC, LOOPSTART="48000", LOOPLENGTH="96000")
vorbis(encode("out-of-range.flac", 44100, FLAC_ARGS), FLAC, LOOPSTART="44100", LOOPLENGTH="441000")

# Multi-loop JSON tag, with legacy tags that must be ignored when JSON is present
vorbis(encode("json.flac", 44100, FLAC_ARGS), FLAC, LOOPS=LOOPS_JSON, LOOPSTART="1", LOOPLENGTH="2")
mp4(encode("json.m4a", 44100, ["-c:a", "alac"]), LOOPS=LOOPS_JSON)
id3(encode("json.mp3", 44100, ["-c:a", "libmp3lame"]), LOOPS=LOOPS_JSON)

# JSON written for 44100 Hz on a 48000 Hz file (converted file): positions are rescaled
vorbis(encode("json-rate-mismatch.flac", 48000, FLAC_ARGS), FLAC, LOOPS=LOOPS_JSON)

# Invalid JSON: falls back to the legacy tags
vorbis(encode("json-invalid.flac", 44100, FLAC_ARGS), FLAC, LOOPS="{not json", LOOPSTART="44100", LOOPLENGTH="88200")

# Sidecar file wins over tags
p = encode("sidecar.flac", 44100, FLAC_ARGS)
vorbis(p, FLAC, LOOPSTART="1", LOOPLENGTH="2")
with open(os.path.join(OUT, "sidecar.loops.json"), "w", encoding="utf-8") as f:
    f.write(json.dumps({"version": 1, "loops": [{"name": "From sidecar", "start": 11025, "end": 99225}]}, indent=2))

# No loop metadata at all
encode("no-loop.flac", 44100, FLAC_ARGS)

print("\n".join(sorted(os.listdir(OUT))))
