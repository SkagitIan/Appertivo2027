"""Canned read-only views of run status, so a check is one call. Each returns JSON-friendly data."""
from django.db.models import Count

from apps.ai_engine.models import AIRequest
from apps.market_data.models import AcquisitionRun, AcquisitionTask, Venue, VenueReview
from apps.market_synthesis.models import SynthesisRun


def _time(value):
    return value.isoformat(timespec="seconds") if value else None


def runs(limit=8, **_):
    out = []
    for r in AcquisitionRun.objects.select_related("subject").order_by("-started_at")[: int(limit)]:
        out.append({"id": r.pk, "venue": r.subject.name, "kind": r.kind, "status": r.status, "owner_review": r.owner_review,
                    "confirmed": _time(r.confirmed_at), "started": _time(r.started_at), "finished": _time(r.finished_at),
                    "report_stage": r.report_stage, "stage_at": _time(r.report_stage_at), "report_note": r.report_note,
                    "blocked": r.blocked_reason, "notified": _time(r.notified_at)})
    return out


def run(run_id, **_):
    r = AcquisitionRun.objects.select_related("subject").get(pk=run_id)
    tasks = AcquisitionTask.objects.filter(run=r).select_related("venue").order_by("created_at")
    return {"run": {"id": r.pk, "status": r.status, "stage": r.report_stage, "note": r.report_note, "blocked": r.blocked_reason},
            "task_counts": dict(tasks.values_list("status").annotate(n=Count("id"))),
            "tasks": [{"kind": t.kind, "venue": t.venue.name if t.venue else None, "status": t.status, "attempts": t.attempts,
                       "detail": t.detail, "error": t.error} for t in tasks]}


def syntheses(limit=6, **_):
    return [{"id": str(s.pk), "venue": s.subject.name, "status": s.status, "model": s.model, "prompt": s.prompt_version,
             "tokens_in": s.estimated_input_tokens, "findings": len(s.findings), "dropped": len(s.dropped), "created": _time(s.created_at),
             "notes": s.notes[-5:]} for s in SynthesisRun.objects.select_related("subject").order_by("-created_at")[: int(limit)]]


def synthesis(synthesis_id, **_):
    s = SynthesisRun.objects.get(pk=synthesis_id)
    return {"status": s.status, "notes": s.notes, "data_gaps": s.data_gaps, "findings": s.findings,
            "dropped": [{"reason": d.get("reason"), "headline": (d.get("finding") or {}).get("headline") or (d.get("finding") or {}).get("title")} for d in s.dropped]}


def ai_calls(limit=15, **_):
    return [{"id": a.pk, "provider": a.provider, "model": a.model, "category": a.task_category, "status": a.status,
             "tokens": a.total_tokens, "cost": str(a.estimated_cost_usd) if a.estimated_cost_usd is not None else None,
             "ms": a.duration_ms, "error": a.error_message[:300], "at": _time(a.created_at)}
            for a in AIRequest.objects.order_by("-created_at")[: int(limit)]]


def venue(place_id, **_):
    v = Venue.objects.get(google_place_id=place_id)
    reviews = VenueReview.objects.filter(venue=v)
    return {"name": v.name, "google_total": (v.places_normalized or {}).get("user_rating_count"),
            "reviews_stored": reviews.count(), "reviews_with_text": reviews.exclude(text="").count(),
            "newest": _time(reviews.order_by("-published_at").values_list("published_at", flat=True).first())}


PRESETS = {"runs": runs, "run": run, "syntheses": syntheses, "synthesis": synthesis, "ai_calls": ai_calls, "venue": venue}
