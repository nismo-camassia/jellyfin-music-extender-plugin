"""Refine approximate loop points by harmonic similarity only.

Unlike PyMusicLooper, loudness is ignored: useful for tracks that build up
(each repetition louder than the previous one), where a crossfade is planned.

For each "start:end" pair (in seconds), every combination within +/- WINDOW
seconds is scored by comparing the chroma (notes played) during the 4 seconds
before and after both points. The best points are moved to the nearest zero
crossing to avoid clicks.

Usage (inside the pymusiclooper container):
    docker compose run --rm -T --entrypoint python pymusiclooper \
        /opt/tools/refine.py "/music/path/track.flac" 21:81 52:112

Output: start/end in seconds, loop length, similarity (0-1), and the
LOOPSTART / LOOPLENGTH values in samples.
"""

import sys

import librosa
import numpy as np

WINDOW = 2.0      # search window around each point, in seconds
CONTEXT = 4.0     # seconds of music compared before and after each point
HOP = 512


def nearest_zero_crossing(y, sample, radius=200):
    lo = max(0, sample - radius)
    zc = librosa.zero_crossings(y[lo:sample + radius]).nonzero()[0]
    if zc.size == 0:
        return sample
    return lo + int(zc[np.argmin(abs(zc - (sample - lo)))])


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    path = sys.argv[1]
    pairs = [tuple(float(v) for v in p.split(":")) for p in sys.argv[2:]]

    y, sr = librosa.load(path, sr=None, mono=True)
    chroma = librosa.feature.chroma_cqt(y=y, sr=sr, hop_length=HOP)
    chroma = chroma / (np.linalg.norm(chroma, axis=0, keepdims=True) + 1e-9)
    n_frames = chroma.shape[1]

    def frame(seconds):
        return int(round(seconds * sr / HOP))

    ctx = frame(CONTEXT)
    for a, b in pairs:
        lo_a, hi_a = max(ctx, frame(a - WINDOW)), frame(a + WINDOW)
        lo_b, hi_b = frame(b - WINDOW), min(n_frames - ctx, frame(b + WINDOW))
        results = []
        for fa in range(lo_a, hi_a + 1):
            for fb in range(lo_b, hi_b + 1):
                post = np.mean(np.sum(chroma[:, fa:fa + ctx] * chroma[:, fb:fb + ctx], axis=0))
                pre = np.mean(np.sum(chroma[:, fa - ctx:fa] * chroma[:, fb - ctx:fb], axis=0))
                results.append(((post + pre) / 2, fa, fb))
        results.sort(reverse=True)

        print(f"== around {a}s -> {b}s")
        for score, fa, fb in results[:3]:
            start = nearest_zero_crossing(y, fa * HOP)
            end = nearest_zero_crossing(y, fb * HOP)
            print(f"  start {start / sr:8.3f}s  end {end / sr:8.3f}s  loop {(end - start) / sr:7.3f}s"
                  f"  similarity {score:.3f}  LOOPSTART={start} LOOPLENGTH={end - start}")
        _, fa, fb = results[0]
        if fa in (lo_a, hi_a) or fb in (lo_b, hi_b):
            print("  WARNING: best match is on the edge of the search window;"
                  " the real optimum is probably further away. Re-run with adjusted points.")


if __name__ == "__main__":
    main()
