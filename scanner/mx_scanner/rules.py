"""Which of the candidates found by PyMusicLooper are kept, and with which status."""

# The best candidates must agree on the loop length: the sign of a track that really repeats (issue #2)
CONSISTENT_CANDIDATES = 3
LENGTH_TOLERANCE = 0.050  # seconds

# Two candidates closer than this at both ends are the same choice for a listener, about one bar apart
DUPLICATE_DISTANCE = 2.0  # seconds


def loop_length(candidates, rate):
    """The length, in samples, the best candidates agree on, or None. candidates: [(start, end, score)], best first."""
    lengths = [end - start for start, end, _ in candidates[:CONSISTENT_CANDIDATES]]
    if len(lengths) < CONSISTENT_CANDIDATES or max(lengths) - min(lengths) > LENGTH_TOLERANCE * rate:
        return None
    return lengths[0]


def select(candidates, rate, kept, min_score, suggest_score, max_loops):
    """Returns the loops to write, best first: [{"start", "end", "score", "status"}].

    kept: the loops already in the file that must stay there. They use some of the max_loops slots, and candidates
    similar to one of them are not offered again, except around a rejected loop: a better one may be right next to it.
    """
    reference = loop_length(candidates, rate)
    taken = [(loop["start"], loop["end"]) for loop in kept if loop.get("status") != "rejected"]
    kept_ids = {loop.get("id") for loop in kept}
    slots = max_loops - len(kept)
    selected = []
    for start, end, score in candidates:
        if len(selected) >= slots:
            break
        score = round(score, 4)  # as written in the file, so that a "0.95" loop is never below 0.95
        if score < min(suggest_score, min_score) or loop_id(start, end) in kept_ids:
            continue
        if any(abs(start - s) <= DUPLICATE_DISTANCE * rate and abs(end - e) <= DUPLICATE_DISTANCE * rate for s, e in taken):
            continue
        accepted = (score >= min_score and reference is not None
                    and abs(end - start - reference) <= LENGTH_TOLERANCE * rate)
        if not accepted and score < suggest_score:
            continue
        taken.append((start, end))
        selected.append({"start": start, "end": end, "score": score, "status": "accepted" if accepted else "suggested"})
    return selected


def loop_id(start, end):
    """The id of a detected loop: another scan finding another loop never collides with this one."""
    return f"auto-{start}-{end}"
