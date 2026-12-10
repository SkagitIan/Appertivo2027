"""Checks the model's output against the pack in code. Anything not backed by the pack is dropped, with the reason kept."""
import re

from apps.ai_engine.services.guards import UNSUPPORTED_WORDS
from apps.market_synthesis.services.pack import NUMBER

BRACKET_IDS = re.compile(r"\s*\[(?:[A-Z]\d+(?:\s*,\s*[A-Z]\d+)*)\]")  # the model sometimes repeats its ids inside the text; they are shown separately
DATE = re.compile(r"\b20\d\d(?:-\d\d(?:-\d\d)?)?\b")


def _plain(text):
    return BRACKET_IDS.sub("", str(text or "")).strip()


def _floats(text):
    return {abs(float(n.replace(",", ""))) for n in NUMBER.findall(DATE.sub(" ", str(text or "")))}


def _close(value, allowed):
    return any(abs(value - a) <= max(0.051, a * 0.001) for a in allowed)


def _problems(text, ids, pack, section_numbers):
    """Reasons a piece of text is not backed by its cited rows; [] when it is."""
    index, reasons = pack["index"], []
    if not ids:
        reasons.append("no evidence id exists in the pack")
    if UNSUPPORTED_WORDS.search(text):
        reasons.append("claims sales, revenue, profit or a guarantee")
    cited_numbers = set().union(*(index[i]["numbers"] for i in ids)) if ids else set()
    cited_venues = {index[i]["venue"] for i in ids if index[i]["venue"] is not None}
    allowed = cited_numbers | {float(c) for c in range(0, len(ids) + len(cited_venues) + 1)}  # a number must be on a cited row, or be a count of them: "6 of the cited reviews"
    stray = sorted(n for n in _floats(text) if not _close(n, allowed))
    if stray:
        reasons.append(f"numbers not in the pack or the cited rows: {stray}")
    return reasons, allowed


def _known(ids, pack):
    return [i for i in dict.fromkeys(str(x).strip() for x in ids or []) if i in pack["index"]]


def validate_categories(output, pack):
    """Return (categories, dropped): every point must cite ids from the pack and use only supported numbers."""
    section_numbers, kept, dropped = _floats(pack["numbers_text"]), [], []
    for cat in output.get("category_reports") or []:
        out = {k: cat.get(k) for k in ("category", "verdict", "summary", "evidence_is_thin")}
        out["summary"] = _plain(out["summary"])
        for group in ("good", "bad", "versus_competitors"):
            out[group] = []
            for item in cat.get(group) or []:
                ids = _known(item.get("evidence_ids"), pack)
                point = _plain(item.get("point"))
                reasons, _ = _problems(point, ids, pack, section_numbers)
                if reasons:
                    dropped.append({"reason": f"[{cat.get('category')} / {group}] " + "; ".join(reasons), "finding": {"title": str(item.get("point", ""))[:120]}})
                else:
                    out[group].append({"point": point, "evidence_ids": ids})
        # The summary has no ids of its own: it may only use numbers the pack or the kept points support.
        pool = {i for g in ("good", "bad", "versus_competitors") for p in out[g] for i in p["evidence_ids"]}
        reasons, _ = _problems(str(out["summary"]), sorted(pool), pack, section_numbers) if pool else ([], None)
        if reasons:
            dropped.append({"reason": f"[{cat.get('category')} / summary] " + "; ".join(reasons), "finding": {"title": str(out["summary"])[:120]}})
            out["summary"] = ""
        if any(out[g] for g in ("good", "bad", "versus_competitors")) or out["verdict"] == "not_enough_data":
            kept.append(out)
    return kept, dropped


MIN_REVIEWS_FOR_CONFIDENCE = 3  # a finding that cites reviews needs at least this many to be rated above low


def validate_findings(output, pack):
    """Return (findings, dropped). Each kept finding has only ids from the pack and only numbers the pack supports."""
    index, section_numbers = pack["index"], _floats(pack["numbers_text"])
    kept, dropped = [], []
    for raw in output.get("findings") or []:
        ids = [i for i in dict.fromkeys(str(x).strip() for x in raw.get("evidence_ids") or []) if i in index]
        reasons = []
        if not ids:
            reasons.append("no evidence id exists in the pack")
        elif len({i[0] for i in ids}) < 2:
            reasons.append(f"cites only one kind of row ({ids[0][0]}..); a finding needs at least two kinds (review, menu item, number, venue, ...)")
        raw = {**raw, **{k: _plain(raw.get(k)) for k in ("title", "headline", "subtitle", "next_step", "what_the_data_shows", "why_it_matters", "suggested_test", "question_for_owner", "confidence_reason")}}
        text = " ".join(str(raw.get(k, "")) for k in ("title", "headline", "subtitle", "next_step", "what_the_data_shows", "why_it_matters", "suggested_test"))
        # A suggested test may say "track item sales"; only the claims about what the data shows must avoid money outcomes.
        if UNSUPPORTED_WORDS.search(" ".join(str(raw.get(k, "")) for k in ("title", "headline", "subtitle", "what_the_data_shows", "why_it_matters"))):
            reasons.append("claims sales, revenue, profit or a guarantee")
        cited_numbers = set().union(*(index[i]["numbers"] for i in ids)) if ids else set()
        cited_venues = {index[i]["venue"] for i in ids if index[i]["venue"] is not None}
        counts = set(range(0, len(ids) + len(cited_venues) + 1))  # "6 of the cited reviews", "4 venues"
        allowed = cited_numbers | {float(c) for c in counts}
        stray = sorted(n for n in _floats(text) if not _close(n, allowed))
        if stray:
            reasons.append(f"numbers not in the pack or the cited rows: {stray}")
        used = []
        for entry in raw.get("numbers_used") or []:
            if all(_close(n, allowed) for n in _floats(entry.get("value"))):
                used.append(entry)
            else:
                reasons.append(f"numbers_used {entry.get('label')!r}={entry.get('value')!r} is not in the pack")
        if reasons:
            dropped.append({"reason": "; ".join(reasons), "finding": raw})
            continue
        finding = {**raw, "evidence_ids": ids, "numbers_used": used}
        reviews = sum(1 for i in ids if i.startswith("R"))
        if 0 < reviews < MIN_REVIEWS_FOR_CONFIDENCE and finding.get("confidence_level") != "low":
            # One or two reviews are anecdotes: the model's own confidence is overruled in code
            finding.update(confidence_level="low", confidence_reason=f"Capped to low: only {reviews} review(s) cited. {finding.get('confidence_reason', '')}".strip(), confidence_capped=True)
        kept.append(finding)
    return kept, dropped


def validate_workings(output, pack):
    """Keep each working that still cites at least one real id; unknown ids are removed."""
    kept = []
    for w in output.get("workings") or []:
        ids = _known(w.get("evidence_ids"), pack)
        if ids and str(w.get("join", "")).strip():
            kept.append({"join": w["join"], "evidence_ids": ids})
    return kept
