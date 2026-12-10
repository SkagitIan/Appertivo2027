"""Checks the model's output against the pack in code. Anything not backed by the pack is dropped, with the reason kept."""
import re

from apps.ai_engine.services.guards import UNSUPPORTED_WORDS
from apps.market_synthesis.services.pack import NUMBER

DATE = re.compile(r"\b20\d\d(?:-\d\d(?:-\d\d)?)?\b")


def _floats(text):
    return {abs(float(n)) for n in NUMBER.findall(DATE.sub(" ", str(text or "")))}


def _close(value, allowed):
    return any(abs(value - a) <= max(0.051, a * 0.001) for a in allowed)


def validate_findings(output, pack):
    """Return (findings, dropped). Each kept finding has only ids from the pack and only numbers the pack supports."""
    index, section_numbers = pack["index"], _floats(pack["numbers_text"])
    kept, dropped = [], []
    for raw in output.get("findings") or []:
        ids = [i for i in dict.fromkeys(str(x).strip() for x in raw.get("evidence_ids") or []) if i in index]
        reasons = []
        if not ids:
            reasons.append("no evidence id exists in the pack")
        text = " ".join(str(raw.get(k, "")) for k in ("title", "what_the_data_shows", "why_it_matters", "suggested_test"))
        if UNSUPPORTED_WORDS.search(text):
            reasons.append("claims sales, revenue, profit or a guarantee")
        cited_numbers = set().union(*(index[i]["numbers"] for i in ids)) if ids else set()
        cited_venues = {index[i]["venue"] for i in ids if index[i]["venue"] is not None}
        counts = set(range(0, len(ids) + len(cited_venues) + 1))  # "6 of the cited reviews", "4 venues"
        allowed = section_numbers | cited_numbers | {float(c) for c in counts}
        stray = sorted(n for n in _floats(text) if not _close(n, allowed))
        if stray:
            reasons.append(f"numbers not in the pack or the cited rows: {stray}")
        used = []
        for entry in raw.get("numbers_used") or []:
            if all(_close(n, allowed) for n in _floats(entry.get("value"))):
                used.append(entry)
            else:
                reasons.append(f"numbers_used {entry.get('label')!r}={entry.get('value')!r} is not in the pack")
        (dropped if reasons else kept).append({"reason": "; ".join(reasons), "finding": raw} if reasons else {**raw, "evidence_ids": ids, "numbers_used": used})
    return kept, dropped
