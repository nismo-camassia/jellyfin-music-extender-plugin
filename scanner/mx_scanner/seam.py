"""Moves the end of a loop by a few milliseconds, onto the exact repetition of its start.

PyMusicLooper works on frames of 512 samples, then moves each end of the loop separately to a zero crossing: the two
can be several milliseconds away from the same place in the music. When the music really repeats, comparing the audio
itself gives the right place to the sample. The values below were chosen on real tracks (see README.md).
"""

import numpy as np
from scipy import fft

MAX_SHIFT = 0.015  # seconds: the frame and the two zero crossings rarely add up to more
WINDOW = 1.0  # seconds compared, on each side of the seam
MIN_WINDOW = 0.25  # seconds: the least there must be, close to the start or to the end of the track
AROUND = 0.005  # seconds on each side of the seam where the result is checked

# Energy of the difference between two parts, compared with their own: 0 for a copy, about 2 for unrelated music
MAX_DIFFERENCE = 0.03
# The next best place must be that much worse. Otherwise it is a held note, which looks the same one period later.
MIN_CONTRAST = 4
NEGLIGIBLE = 0.01
# Bend added to the waveform by the jump, compared with the sharpest one of the music around. Beyond, it may click: the
# end is then moved only if the jump becomes twice as smooth as it was.
MAX_CLICK = 0.5


def exact_end(audio, mono, rate, start, end):
    """Returns where the loop should end, or end itself when nothing better is certain.

    audio: (samples, channels) array. mono: its mean, given apart since a track has many loops to check.
    """
    reach, window = round(MAX_SHIFT * rate), round(WINDOW * rate)
    if end - start <= reach:
        return end
    last = min(reach, len(mono) - end)
    before, after = min(window, start, end - reach), min(window, len(mono) - end - last)
    # The music may be the same on one side of the seam only: that is enough for a jump nobody hears.
    found = [_find(mono[first:first + length], mono[first + end - start - reach:first + end - start + last + length])
             for first, length in ((start - before, before), (start, after)) if length >= MIN_WINDOW * rate]
    found = [place for place in found if place]
    if not found:
        return end
    moved = end - reach + min(found)[1]
    return moved if moved != end and _is_better(audio, round(AROUND * rate), start, end, moved) else end


def _find(part, area):
    """Looks for part in area. Returns (difference, place), or None if it is not there or could be at several places."""
    places = len(area) - len(part) + 1
    size = fft.next_fast_len(len(area), real=True)
    products = fft.irfft(fft.rfft(area, size) * np.conj(fft.rfft(part, size)), size)[:places]
    total = np.concatenate([[0], np.cumsum(area.astype(np.float64) ** 2)])
    energy = total[len(part):] - total[:places] + np.sum(part.astype(np.float64) ** 2)
    if energy.min() < 1e-9 * len(part):  # silence
        return None
    difference = 2 - 4 * products / energy

    best = int(difference.argmin())
    if best in (0, places - 1) or difference[best] > MAX_DIFFERENCE:
        return None
    middle = difference[1:-1]
    minima = np.flatnonzero((middle <= difference[:-2]) & (middle < difference[2:])) + 1
    others = difference[minima[minima != best]]
    if len(others) and others.min() < MIN_CONTRAST * max(difference[best], NEGLIGIBLE):
        return None
    return float(difference[best]), best


def _is_better(audio, around, start, end, moved):
    """Checks the samples next to the seam, about which the comparison of a whole second says little."""
    around = min(around, start, len(audio) - max(end, moved))
    if around < 2:  # nothing to check against
        return False

    def near(position, samples=around):
        return audio[position - samples:position + samples].astype(np.float64)

    def error(position):
        return np.sum((near(position) - near(start)) ** 2)

    def bend_added(position):
        # At the jump, one hears what precedes the end then what follows the start. This differs from the music around
        # the start by the first part, and from the music around the end by the second part: take the smallest change.
        change = near(position, 2) - near(start, 2)
        return min(_bend(change * mask) for mask in ([[1], [1], [0], [0]], [[0], [0], [1], [1]]))

    natural = max(_bend(near(start)), _bend(near(moved)))
    return error(moved) < error(end) and bend_added(moved) <= max(MAX_CLICK * natural, bend_added(end) / 2)


def _bend(samples):
    return np.abs(np.diff(samples, 2, axis=0)).max()
