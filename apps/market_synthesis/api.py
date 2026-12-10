"""What other apps may read from market synthesis: the saved findings of the newest complete run. Database reads only."""
from apps.market_synthesis.models import SynthesisRun


def wow_moments(venue, limit=15):
    """Cards for one venue from its newest complete run: [{headline, subtitle, details, next_step, confidence, sources}].
    Empty list when there is no complete run. Older runs without headline/subtitle fall back to title and suggested test."""
    run = SynthesisRun.objects.filter(subject=venue, status=SynthesisRun.Status.COMPLETE).exclude(findings=[]).order_by("-finished_at", "-created_at").first()
    if run is None:
        return []
    findings = sorted(run.findings, key=lambda f: -(f.get("surprise_score") or 0))[:limit]
    return [{
        "headline": f.get("headline") or f.get("title", ""),
        "subtitle": f.get("subtitle") or f.get("why_surprising", ""),
        "details": f.get("what_the_data_shows", ""),
        "why": f.get("why_it_matters", ""),
        "next_step": f.get("next_step") or f.get("suggested_test", ""),
        "confidence": f.get("confidence_level", ""),
        "sources": len(f.get("evidence_ids") or []),
    } for f in findings]
