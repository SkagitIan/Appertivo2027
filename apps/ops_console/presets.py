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


def quality_score(run_id, **_):
    """Score a stored acquisition run without making provider calls or changing data."""
    from apps.market_data.models import AcquisitionRun
    from apps.market_data.services.quality import score_run as build_scorecard

    return build_scorecard(AcquisitionRun.objects.select_related("subject").get(pk=run_id))


def pricegap_state(restaurant_id, **_):
    """Read the customer-facing PriceGap state without rendering the page."""
    from apps.price_check import owner
    from apps.restaurants.models import Restaurant

    report = owner.report(Restaurant.objects.get(pk=restaurant_id))
    return {
        "run_id": report["run"].pk if report["run"] else None,
        "run_status": report["run"].status if report["run"] else None,
        "working": report["working"],
        "subject_menu_ready": report["subject_menu_ready"],
        "subject_menu_problem": report["subject_menu_problem"],
        "has_results": report["has_results"],
        "compared": len(report["rows"]),
        "searched": report["searched"],
        "stale": report["stale"],
    }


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


def api_calls(limit=20, provider="", problems=False, **_):
    """Recent provider requests (Outscraper, Firecrawl, SerpAPI, Places): status, cost, a summary of what came back, and whether the raw response was kept."""
    from apps.integrations.models import IntegrationRequest

    qs = IntegrationRequest.objects.order_by("-id")
    if provider:
        qs = qs.filter(provider=provider)
    if problems:
        qs = qs.exclude(status__in=["succeeded", "cached"])
    return [{"id": r.pk, "at": _time(r.started_at), "provider": r.provider, "operation": r.operation, "status": r.status,
             "cost": str(r.estimated_cost_usd) if r.estimated_cost_usd is not None else None, "summary": r.response_metadata,
             "error": (r.error_message or "")[:300], "raw_kept": len(str(r.raw_response or "")) > 2, "request": r.request_metadata}
            for r in qs[: int(limit)]]


def api_response(request_pk, max_chars=15000, **_):
    """The stored raw response of one provider request (bounded)."""
    from apps.integrations.models import IntegrationRequest

    r = IntegrationRequest.objects.get(pk=request_pk)
    import json

    text = json.dumps(r.raw_response, default=str)
    return {"id": r.pk, "provider": r.provider, "operation": r.operation, "status": r.status, "summary": r.response_metadata,
            "chars": len(text), "raw": json.loads(text) if len(text) <= int(max_chars) else text[: int(max_chars)] + "...[cut]"}


def ai_response(request_pk, max_chars=15000, **_):
    """One AI request with its stored response (structured output or text) and any error."""
    a = AIRequest.objects.get(pk=request_pk)
    resp = getattr(a, "response", None)
    import json

    out = json.dumps(resp.structured_output, default=str) if resp and resp.structured_output is not None else (resp.text if resp else "")
    return {"id": a.pk, "provider": a.provider, "model": a.model, "category": a.task_category, "status": a.status, "tokens": a.total_tokens,
            "error": a.error_message[:1000], "input_summary": a.input_summary, "output": out[: int(max_chars)], "output_chars": len(out)}


def lab_list(limit=10, **_):
    from apps.prompt_lab.models import LabRun

    return [{"id": str(r.pk), "label": r.label, "status": r.status, "context": r.context_source, "model": f"{r.provider}/{r.model}", "created": _time(r.created_at),
             "parent": str(r.parent_id) if r.parent_id else None} for r in LabRun.objects.all()[: int(limit)]]


def lab_show(lab_id, **_):
    """A prompt-lab run: status, usage, and the answer read as plain text (findings are listed, dropped ones with the reason)."""
    from apps.prompt_lab import presentation
    from apps.prompt_lab.models import LabRun

    r = LabRun.objects.get(pk=lab_id)
    return {"id": str(r.pk), "label": r.label, "status": r.status, "error": r.error, "context": r.context_source, "model": f"{r.provider}/{r.model}",
            "usage": r.usage, "reused_identical_run": r.cached_from_id is not None, "answer": presentation.plain_text(r) if r.status == "complete" else None}


def delivery_show(build_id, **_):
    """A delivery menu build: status, usage, and the checked result."""
    from apps.delivery_builder.models import DeliveryBuild

    b = DeliveryBuild.objects.get(pk=build_id)
    return {"id": b.pk, "restaurant": b.restaurant.name, "status": b.status, "error": b.error, "ai_calls": b.ai_calls, "reused": b.reused_from_id is not None, "usage": b.usage, "result": b.result}


def specials_show(request_id, **_):
    """A Generate Specials search: status, usage, candidates best first, and the judge's note."""
    from apps.specials.models import SpecialRequest

    r = SpecialRequest.objects.get(pk=request_id)
    return {"id": r.pk, "restaurant": r.restaurant.name, "status": r.status, "error": r.error, "ai_calls": r.ai_calls, "trend_period": r.trend_period,
            "usage": r.usage, "judge": r.judge, "ideas": r.ideas}


def trends_show(**_):
    """The newest national food-trends brief."""
    from apps.market_data.models import FoodTrendProfile

    p = FoodTrendProfile.objects.first()
    return None if p is None else {"period": p.period, "created": p.created_at, "expires": p.expires_at, "model": p.model, "summary": p.summary, "trends": p.findings}


PRESETS = {"specials_show": specials_show, "trends_show": trends_show, "delivery_show": delivery_show, "lab_list": lab_list, "lab_show": lab_show, "api_calls": api_calls, "api_response": api_response, "ai_response": ai_response, "runs": runs, "run": run, "quality_score": quality_score, "pricegap_state": pricegap_state, "syntheses": syntheses, "synthesis": synthesis, "ai_calls": ai_calls, "venue": venue}
