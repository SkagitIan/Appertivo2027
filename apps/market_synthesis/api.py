"""What other apps may read from market synthesis: the saved findings of the newest complete run. Database reads only."""
import re

from apps.market_synthesis.models import SynthesisRun

KIND_LABELS = {"R": "reviews", "I": "menu items", "N": "numbers", "V": "venues", "T": "timeline", "A": "review analysis", "M": "dish mentions", "X": "rival mentions", "G": "local research"}
TONES = ("dark", "orange", "light", "green")
DETAILS_MAX, STEP_MAX = 230, 150


def shorten(text, limit):
    """Cut at the last full sentence inside the limit, else at a word, with an ellipsis."""
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    sentence = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    if sentence > limit * 0.4:
        return cut[:sentence + 1]
    return cut.rsplit(" ", 1)[0].rstrip(",;:") + "…"


def evidence_mix(ids):
    """[{label, count, pct}] by kind of data row behind a finding, biggest first."""
    counts = {}
    for i in ids or []:
        counts[i[:1]] = counts.get(i[:1], 0) + 1
    total = sum(counts.values()) or 1
    return [{"label": KIND_LABELS.get(k, k), "count": n, "pct": round(n * 100 / total)} for k, n in sorted(counts.items(), key=lambda kv: -kv[1])]


def headline_stat(numbers_used):
    """The first short figure the finding quotes, e.g. ("$36.50", "pooled median"); None when there is none."""
    for entry in numbers_used or []:
        value = str(entry.get("value", "")).strip()
        if value and len(value) <= 12 and re.search(r"\d", value):
            return {"value": value, "label": shorten(entry.get("label", ""), 40)}
    return None


def wow_moments(venue, limit=15):
    """Cards for one venue from its newest complete run. Empty list when there is no complete run.
    Older runs without headline/subtitle fall back to title and suggested test."""
    run = SynthesisRun.objects.filter(subject=venue, status=SynthesisRun.Status.COMPLETE).exclude(findings=[]).order_by("-finished_at", "-created_at").first()
    if run is None:
        return []
    findings = sorted(run.findings, key=lambda f: -(f.get("surprise_score") or 0))[:limit]
    return [{
        "headline": f.get("headline") or f.get("title", ""),
        "subtitle": shorten(f.get("subtitle") or f.get("why_surprising", ""), 110),
        "details": shorten(f.get("what_the_data_shows", ""), DETAILS_MAX),
        "next_step": shorten(f.get("next_step") or f.get("suggested_test", ""), STEP_MAX),
        "confidence": f.get("confidence_level", ""),
        "sources": len(f.get("evidence_ids") or []),
        "stat": headline_stat(f.get("numbers_used")),
        "mix": evidence_mix(f.get("evidence_ids")),
        "tone": TONES[n % len(TONES)],
    } for n, f in enumerate(findings)]
