"""Turns the raw beat times of the tracker into the precise grid of the document. No audio here."""

import numpy as np

# The tracker works on 20 ms frames, and marks beats late: measured on real tracks with clear attacks (see README.md)
LATENCY = 0.008       # seconds
SMOOTHING_BEATS = 4   # beats used on each side
OUTLIER = 0.040       # seconds: beyond this, a neighbour does not follow the local tempo
MAX_CORRECTION = 0.025  # seconds

MIN_BEATS = 8  # fewer than that is noise (ambient tracks), not a grid


def smooth(times):
    """Moves each beat onto the line that fits its neighbours, which removes the 20 ms steps but follows the tempo."""
    times = np.asarray(times, dtype=float)
    result = times.copy()
    for i, time in enumerate(times):
        low, high = max(0, i - SMOOTHING_BEATS), min(len(times), i + SMOOTHING_BEATS + 1)
        near, steps = times[low:high], np.arange(low, high) - i
        if len(near) < 5:
            continue
        residual = near - steps * np.median(np.diff(near))
        fits = np.abs(residual - np.median(residual)) < OUTLIER
        if fits.sum() < 5:
            continue
        predicted = np.polyfit(steps[fits], near[fits], 1)[1]
        if abs(predicted - time) <= MAX_CORRECTION:
            result[i] = predicted
    return result


def to_document(beats, downbeats, rate, total_samples):
    """beats, downbeats: times in seconds. Returns the "beats" object of the document, or None without a usable grid."""
    beats = np.asarray(beats, dtype=float)
    if len(beats) < MIN_BEATS:
        return None
    grid = smooth(beats) - LATENCY
    first_of_bar = np.isin(beats, downbeats)
    positions, bars = [], []
    for time, downbeat in zip(grid, first_of_bar):
        position = round(float(time) * rate)
        if not 0 <= position < total_samples or (positions and position <= positions[-1]):
            continue
        if downbeat:
            bars.append(len(positions))
        positions.append(position)
    if len(positions) < MIN_BEATS:
        return None
    result = {"tempo": round(60 * rate / _beat_length(np.array(positions)), 2), "positions": positions}
    if bars:
        result["downbeats"] = bars
    return result


def _beat_length(positions):
    """The usual distance between two beats. Measured over several beats, which divides the imprecision of the ends."""
    span = min(16, len(positions) // 2)
    return float(np.median(positions[span:] - positions[:-span])) / span
