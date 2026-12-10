"""Token-protected, read-only JSON endpoint for staff tooling (status checks, prompt tuning). Off unless OPS_TOKEN is set."""
import hmac
import json

from django.conf import settings
from django.http import Http404, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.market_data.models import AcquisitionRun
from apps.market_data.services.runner import queue_report_chain

from . import guard, presets

def outscraper_summary(request_id):
    """Re-read a finished Outscraper request (no new charge) and summarise what came back: counts, text vs empty, dates, shape."""
    from collections import Counter

    from apps.integrations.services.outscraper import get_request_result

    payload = get_request_result(str(request_id))
    data = payload.get("data") if isinstance(payload, dict) else payload
    groups = data if isinstance(data, list) else [data]
    out = []
    for group in groups:
        if isinstance(group, list):  # Outscraper nests one list per query
            group = {"reviews_data": group}
        reviews = (group or {}).get("reviews_data") or (group or {}).get("reviews") or []
        dates = sorted(str(r.get("review_datetime_utc") or r.get("review_timestamp") or "") for r in reviews if isinstance(r, dict))
        out.append({"group_keys": sorted((group or {}).keys())[:25], "reviews_total_field": (group or {}).get("reviews"), "returned": len(reviews),
                    "with_text": sum(1 for r in reviews if isinstance(r, dict) and str(r.get("review_text") or "").strip()),
                    "first_date": dates[0] if dates else None, "last_date": dates[-1] if dates else None,
                    "review_keys": sorted(reviews[0].keys())[:30] if reviews and isinstance(reviews[0], dict) else [],
                    "ratings": dict(Counter(str(r.get("review_rating")) for r in reviews if isinstance(r, dict)))})
    return {"status": payload.get("status") if isinstance(payload, dict) else None, "groups": out}


def synthesize(run_id):
    """Re-run the open-prompt standout findings for an owner run: one capped AI call, refused over the input cap or when this exact pack and prompt were already analyzed."""
    from apps.market_synthesis.services import dispatch, runner
    from apps.review_analysis.services import runner as review_runner

    run = AcquisitionRun.objects.select_related("subject", "restaurant").get(pk=run_id, owner_review=True)
    competitors = review_runner.competitors_for_restaurant(run.restaurant)
    info = runner.plan(run.subject, competitors, open_prompt=True)
    if not info["within_cap"]:
        return {"queued": False, "reason": "data pack is over the input limit"}
    if info["already_analyzed"]:
        return {"queued": False, "reason": "identical pack already analyzed with this prompt"}
    synthesis = runner.create_run(run.subject, competitors, organization=run.restaurant.organization, open_prompt=True)
    dispatch.start(synthesis)
    return {"queued": True, "synthesis": str(synthesis.pk), "ai_calls": info["planned_ai_calls"], "approx_input_tokens": info["approx_input_tokens"]}


INTERRUPTED = ("queued", "topup", "matching", "menu_ai", "reviews", "synthesis")


def resume_report_chain(run_id):
    """The only write the console allows: re-queue an interrupted owner run's chain (same as the admin action; the chain keeps its caps)."""
    run = AcquisitionRun.objects.get(pk=run_id, owner_review=True)
    if run.report_stage not in INTERRUPTED:
        return {"queued": False, "reason": f"stage is '{run.report_stage}', not interrupted"}
    queue_report_chain(run)
    return {"queued": True, "run": run.pk, "stage": run.report_stage}


@csrf_exempt
@require_POST
def query(request):
    token = getattr(settings, "OPS_TOKEN", "")
    if not token:
        raise Http404
    given = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(given.encode(), token.encode()):
        raise Http404
    try:
        body = json.loads(request.body or b"{}")
        if body.get("action") == "resume_report_chain":
            return JsonResponse({"result": resume_report_chain(body.get("run_id"))})
        if body.get("action") == "outscraper_summary":
            return JsonResponse({"result": outscraper_summary(body.get("request_id"))})
        if body.get("action") == "synthesize":
            return JsonResponse({"result": synthesize(body.get("run_id"))})
        if "preset" in body:
            fn = presets.PRESETS.get(body["preset"])
            if fn is None:
                return JsonResponse({"error": "unknown preset", "presets": sorted(presets.PRESETS)}, status=400)
            return JsonResponse({"result": fn(**(body.get("args") or {}))}, json_dumps_params={"default": str})
        return JsonResponse(guard.run_select(body.get("sql"), body.get("limit")), json_dumps_params={"default": str})
    except guard.Rejected as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except Exception as exc:  # report DB and lookup errors to the caller, never a stack trace
        return JsonResponse({"error": f"{type(exc).__name__}: {str(exc)[:400]}"}, status=400)
