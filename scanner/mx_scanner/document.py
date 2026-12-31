"""The loop document of the sidecar file and of the LOOPS tag (docs/loop-format.md)."""

import json
import math
import re

from . import NAME, __version__, rules

VERSION = 1

_FIELDS = ["version", "sampleRate", "generator", "loops", "beats",
           "id", "name", "start", "end", "xfadeMs", "source", "score", "default", "status"]


class UnreadableDocument(Exception):
    """An existing document that must not be overwritten, because it cannot be understood."""


def parse(text, rate):
    """Reads an existing document and converts its positions to the sample rate of the file."""
    try:
        doc = json.loads(text)
    except ValueError as e:
        raise UnreadableDocument(f"invalid JSON: {e}") from e
    doc = _with_usual_names(doc)
    if not isinstance(doc, dict) or not isinstance(doc.get("loops"), list):
        raise UnreadableDocument("not a loop document")
    if doc.get("version", VERSION) != VERSION:
        raise UnreadableDocument(f"unknown document version {doc['version']}")
    doc_rate = doc.get("sampleRate") or rate
    if type(doc_rate) is not int or doc_rate < 0:
        raise UnreadableDocument(f"unexpected sample rate {doc_rate!r}")
    beats = doc.get("beats")
    try:
        doc["loops"] = _with_ids([_rescale_loop(loop, rate / doc_rate) for loop in doc["loops"]])
        if beats:
            beats["positions"] = [_rescale(p, rate / doc_rate) for p in beats["positions"]]
    except (KeyError, TypeError, AttributeError) as e:
        raise UnreadableDocument(f"unexpected loop or beats: {e!r}") from e
    doc.update(version=VERSION, sampleRate=rate)
    return doc


def _with_usual_names(fields):
    """The plugin accepts the names of the fields in any case, e.g. "Start"."""
    usual = {name.lower(): name for name in _FIELDS}
    return {usual.get(name.lower(), name): value for name, value in fields.items()} if isinstance(fields, dict) else fields


def _rescale_loop(loop, scale):
    loop = _with_usual_names(loop)
    return {**loop, "start": _rescale(loop["start"], scale), "end": _rescale(loop["end"], scale)}


def _with_ids(loops):
    """Writes down the ids the plugin generates for the loops whose own id is missing, invalid or used twice.

    They depend on the place of the loop in the list, which may change here, and edits made in Jellyfin refer to them.
    """
    def is_valid(loop_id):
        return bool(re.fullmatch(r"[A-Za-z0-9_-]{1,64}", loop_id or ""))

    written = {loop.get("id") for loop in loops if is_valid(loop.get("id"))}
    used, result = set(), []
    for number, loop in enumerate(loops, 1):
        loop_id = loop.get("id")
        if not is_valid(loop_id) or loop_id in used:
            while f"loop-{number}" in written | used:
                number += 1
            loop_id = f"loop-{number}"
        used.add(loop_id)
        result.append({**loop, "id": loop_id})
    return result


def _rescale(position, scale):
    if type(position) is not int:
        raise TypeError(f"position {position!r} is not an integer")
    return position if scale == 1 else round(position * scale)


def protected(doc):
    """The loops a scan must not touch: everything a person made, chose or dismissed."""
    return [loop for loop in doc["loops"]
            if str(loop.get("source", "manual")).lower() != "auto" or rules.status(loop) == "rejected"]


def default_loop(loops):
    """The loop played by default: the marked one, otherwise the first one. Only accepted loops can be played."""
    accepted = [loop for loop in loops if rules.status(loop) == "accepted"]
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


def same_content(doc, other):
    """True if writing doc in place of other would only change the name or version of the tool that wrote it."""
    return other is not None and {**doc, "generator": None} == {**other, "generator": None}


def is_empty(doc):
    return not doc["loops"] and not doc.get("beats")


def dumps(doc, indent=2):
    text = json.dumps(doc, indent=indent, ensure_ascii=False, allow_nan=False)
    # Lists of numbers on one line: a beat grid has hundreds of positions. (A line break is never part of a string.)
    return re.sub(r"\[\s*\n[\d,\s]+\]", lambda m: re.sub(r"\s+", " ", m[0]).replace("[ ", "[").replace(" ]", "]"), text)


def parse_tags(tags, rate, total_samples):
    """Returns (LOOPS tag document, loop of the legacy tags), each of them possibly None."""
    tag = parse(tags["LOOPS"], rate) if tags.get("LOOPS", "").strip() else None
    return tag, legacy_loop(tags, rate, total_samples)


def protected_in_tags(tag, legacy):
    """Like protected, for the tags. The plugin only looks at the legacy ones when there is no loop in the LOOPS tag."""
    return protected(tag) if tag and tag["loops"] else [legacy] if legacy else []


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
