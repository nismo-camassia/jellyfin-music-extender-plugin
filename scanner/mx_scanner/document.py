"""The loop document of the sidecar file and of the LOOPS tag (docs/loop-format.md)."""

import json
import math
import re

from . import NAME, __version__, rules

VERSION = 1


class UnreadableDocument(Exception):
    """An existing document that must not be overwritten, because it cannot be understood."""


def parse(text, rate):
    """Reads an existing document and converts its positions to the sample rate of the file."""
    try:
        doc = json.loads(text)
    except ValueError as e:
        raise UnreadableDocument(f"invalid JSON: {e}") from e
    if not isinstance(doc, dict) or not isinstance(doc.get("loops"), list):
        raise UnreadableDocument("not a loop document")
    if doc.get("version", VERSION) != VERSION:
        raise UnreadableDocument(f"unknown document version {doc['version']}")
    doc_rate = doc.get("sampleRate") or rate
    beats = doc.get("beats")
    try:
        doc["loops"] = [_normalize(loop, index, rate / doc_rate) for index, loop in enumerate(doc["loops"], 1)]
        if beats:
            beats["positions"] = [_rescale(p, rate / doc_rate) for p in beats["positions"]]
    except (KeyError, TypeError, AttributeError) as e:
        raise UnreadableDocument(f"unexpected loop or beats: {e!r}") from e
    doc["sampleRate"] = rate
    return doc


def _normalize(loop, index, scale):
    # The reader names a loop without id after its place in the list, which may change here: write that name down.
    return {**loop, "id": loop.get("id") or f"loop-{index}",
            "start": _rescale(loop["start"], scale), "end": _rescale(loop["end"], scale)}


def _rescale(position, scale):
    if type(position) is not int:
        raise TypeError(f"position {position!r} is not an integer")
    return position if scale == 1 else round(position * scale)


def protected(doc):
    """The loops a scan must not touch: everything a person made, chose or dismissed."""
    return [loop for loop in doc["loops"]
            if str(loop.get("source", "manual")).lower() != "auto" or loop.get("status") == "rejected"]


def default_loop(loops):
    """The loop played by default: the marked one, otherwise the first one. Only accepted loops can be played."""
    accepted = [loop for loop in loops if loop.get("status", "accepted") == "accepted"]
    return next((loop for loop in accepted if loop.get("default")), accepted[0] if accepted else None)


def merge(existing, inherited, candidates, beats, rate, settings):
    """Builds the document to write.

    existing: the parsed document found at the same place, or None.
    inherited: loops of a source the new document would hide (e.g. tags hidden by a sidecar), used when the
    existing document has no protected loop.
    beats: the new beat grid, or None to keep the existing one.
    """
    old = existing or {"loops": []}
    own = protected(old)
    kept = own or inherited
    # A protected loop that is the default, marked as such or by being the first one, stays the default.
    chosen = default_loop(kept)
    keep_default = chosen is not None and (
        bool(chosen.get("default")) or not own or default_loop(old["loops"]) is chosen)

    found = rules.select(candidates, rate, kept, settings.min_score, settings.suggest_score, settings.max_loops)
    detected = []
    for number, loop in enumerate(found, 1):
        detected.append({
            "id": rules.loop_id(loop["start"], loop["end"]),
            "name": f"Auto #{number}",
            "start": loop["start"],
            "end": loop["end"],
            "source": "auto",
            "score": loop["score"],
            "status": loop["status"],
        })
    if not keep_default:
        best = default_loop(detected)
        if best:
            kept = [{k: v for k, v in loop.items() if k != "default"} for loop in kept]
            best["default"] = True

    doc = {
        "version": VERSION,
        "sampleRate": rate,
        "generator": {"name": NAME, "version": __version__},
        "loops": kept + detected,
    }
    beats = beats or old.get("beats")
    if beats:
        doc["beats"] = beats
    doc.update((key, value) for key, value in old.items() if key not in doc)
    return doc


def is_empty(doc):
    return not doc["loops"] and not doc.get("beats")


def dumps(doc, indent=2):
    text = json.dumps(doc, indent=indent, ensure_ascii=False, allow_nan=False)
    # Lists of numbers on one line: a beat grid has hundreds of positions. (A line break is never part of a string.)
    return re.sub(r"\[\s*\n[\d,\s]+\]", lambda m: re.sub(r"\s+", " ", m[0]).replace("[ ", "[").replace(" ]", "]"), text)


def legacy_loop(tags, rate, total_samples):
    """The loop of the LOOPSTART / LOOPLENGTH / LOOPEND tags, read exactly like the plugin does, or None."""
    def position(*names):
        for name in names:
            if tags.get(name, "").strip():
                return _parse_position(tags[name], rate)
        return None

    start = position("LOOPSTART", "LOOP_START")
    if start is None:
        return None
    length, end = position("LOOPLENGTH", "LOOP_LENGTH"), position("LOOPEND", "LOOP_END")
    end = start + length if length is not None else end if end is not None else total_samples
    if end <= start or end > total_samples + rate // 10:
        return None  # rejected by the plugin too, often left from a converted file
    return {"id": "loop-1", "start": start, "end": end, "source": "manual", "default": True}


def _parse_position(text, rate):
    """An integer is a number of samples, a decimal number is a duration in seconds."""
    try:
        value = float(text) * rate if "." in text else int(text)
    except ValueError:
        return None
    return round(value) if math.isfinite(value) and value >= 0 else None
