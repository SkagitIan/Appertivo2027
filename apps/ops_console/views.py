"""Token-protected JSON endpoint for staff tooling (status checks, prompt tuning). Off unless OPS_TOKEN is set."""
import hmac
import json

from django.conf import settings
from django.http import Http404, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.market_data.models import AcquisitionRun
from apps.market_data.services.runner import queue_report_chain

from . import guard, presets

def retry_blocked_crawls(run_id):
    """Re-queue the blocked website crawls of an owner run (they try the free fetch first), clear the provider block and let the run finish.
    Only for runs whose blocked tasks are all crawls. No paid call is made unless the free fetch fails and Firecrawl has credits again."""
    from apps.market_data.models import AcquisitionTask
    from apps.market_data.services import dispatch

    run = AcquisitionRun.objects.get(pk=run_id, owner_review=True)
    blocked = list(run.tasks.filter(status=AcquisitionTask.Status.BLOCKED))
    if not blocked or any(t.kind != AcquisitionTask.Kind.CRAWL for t in blocked):
        return {"queued": 0, "reason": "no blocked tasks, or some are not website crawls"}
    run.blocked_providers, run.blocked_reason, run.status, run.finished_at = [], "", AcquisitionRun.Status.RUNNING, None
    if not run.report_stage:
        run.notified_at = None  # the chain will email the owner when the cards are written
    run.save(update_fields=["blocked_providers", "blocked_reason", "status", "finished_at", "notified_at"])
    for task in blocked:
        task.status, task.error, task.detail, task.remote_job_id, task.attempts = AcquisitionTask.Status.QUEUED, "", "Retrying: free fetch first.", "", 0
        task.save(update_fields=["status", "error", "detail", "remote_job_id", "attempts"])
        dispatch.enqueue(task, 0)
    return {"queued": len(blocked), "run": run.pk}


def free_crawl_probe(url):
    """Run the free website fetch on one public URL and report the verdict (no provider, no cost, nothing stored)."""
    from apps.market_data.services import freecrawl

    result = freecrawl.crawl(str(url))
    return {"accepted": result["accepted"], "reason": result["reason"], "fetched": result["fetched"],
            "pages": [{"url": p["metadata"]["sourceURL"], "chars": len(p["markdown"]), "needs_javascript": p["metadata"].get("needs_javascript"),
                       "prices": freecrawl.PRICE and len(freecrawl.PRICE.findall(p["markdown"]))} for p in result["pages"]]}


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
    info = runner.plan(run.subject, competitors, open_prompt=True, organization=run.organization)
    if not info["within_cap"]:
        return {"queued": False, "reason": "data pack is over the input limit"}
    if info["already_analyzed"]:
        return {"queued": False, "reason": "identical pack already analyzed with this prompt"}
    synthesis = runner.create_run(run.subject, competitors, organization=run.restaurant.organization, open_prompt=True)
    dispatch.start(synthesis)
    return {"queued": True, "synthesis": str(synthesis.pk), "ai_calls": info["planned_ai_calls"], "approx_input_tokens": info["approx_input_tokens"]}


def lab_run(params):
    """Start one prompt-lab experiment from the terminal (same caps and cache as the staff page). `params`: label, note, system or
    start (open/full/blank), instruction, schema_key, provider, model, max_output_tokens, reasoning_effort (low/medium/high), and one context: restaurant_id,
    synthesis_run_id, text, or parent (a lab run id whose exact context is reused); `append` adds extra text after the context."""
    from apps.prompt_lab.models import LabRun
    from apps.prompt_lab.services import lab

    parent = LabRun.objects.get(pk=params["parent"]) if params.get("parent") else None
    if parent and not (params.get("restaurant_id") or params.get("price_menus_restaurant_id") or params.get("synthesis_run_id") or params.get("text")):
        context = {"text": parent.context_text, "source": parent.context_source, "venue": parent.venue, "competitor_ids": parent.competitor_ids}
    elif params.get("price_menus_restaurant_id"):  # the price check's stored menus as plain text (no calls)
        from apps.price_check import services as price_services
        from apps.restaurants.models import Restaurant

        context = lab.context_from("text", text=price_services.menus_text(Restaurant.objects.get(pk=params["price_menus_restaurant_id"])))
    elif params.get("restaurant_id"):
        context = lab.context_from("restaurant", restaurant_id=params["restaurant_id"])
    elif params.get("synthesis_run_id"):
        context = lab.context_from("run", synthesis_run_id=params["synthesis_run_id"])
    else:
        context = lab.context_from("text", text=params.get("text", ""))
    if params.get("append"):  # extra rows (e.g. synthetic test data) added after the real pack; the saved context keeps them
        context = {**context, "text": context["text"].rstrip() + "\n\n" + params["append"], "source": context["source"] + " + appended test rows"}
    start = lab.starting_prompts().get(params.get("start") or "")
    system = params["system"] if "system" in params else (start["system"] if start else (parent.system_prompt if parent else ""))
    schema_key = params.get("schema_key") or (start["schema_key"] if start else (parent.schema_key if parent else "none"))
    common = dict(system=system, instruction=params.get("instruction", parent.instruction if parent else ""), schema_key=schema_key, custom_schema=params.get("custom_schema"),
                  provider=params.get("provider", ""), model=params.get("model", ""), max_output_tokens=int(params.get("max_output_tokens") or 16000),
                  reasoning_effort=params.get("reasoning_effort", ""))
    info = lab.estimate(context_text=context["text"], **common)
    if not info["within_cap"]:
        return {"queued": False, "reason": f"about {info['approx_input_tokens']} tokens; limit {info['token_cap']}"}
    if info["calls_left_today"] <= 0 and info["already_run"] is None:
        return {"queued": False, "reason": "daily lab call limit reached"}
    run = lab.create_run(None, label=params.get("label", ""), note=params.get("note", ""), parent=parent, context=context, **common)
    lab.start(run)
    return {"queued": True, "id": str(run.pk), "approx_input_tokens": info["approx_input_tokens"], "identical_run_exists": info["already_run"] is not None}


def delivery_build(params):
    """Preview (default) or queue the delivery menu builder for a restaurant, with the same caps and cache as the owner page."""
    from apps.delivery_builder.services import build as service
    from apps.restaurants.models import Restaurant

    restaurant = Restaurant.objects.get(pk=params["restaurant_id"])
    try:
        info = service.estimate(restaurant)
    except service.BuildRefused as refusal:
        return {"queued": False, "reason": str(refusal)}
    summary = {"approx_input_tokens": info["approx_input_tokens"], "competitors": info["competitors"], "menu_source": info["menu_source"],
               "builds_left_today": info["builds_left_today"], "planned_ai_calls": info["planned_ai_calls"]}
    if not params.get("run"):
        return {"queued": False, "preview": summary}
    try:
        record = service.create_build(restaurant)
    except service.BuildRefused as refusal:
        return {"queued": False, "reason": str(refusal), "preview": summary}
    service.start(record)
    return {"queued": True, "id": record.pk, "status": record.status, **summary}


def trends_refresh(params):
    """Preview (default) or queue the national food-trends refresh (one capped web-search call; skipped while fresh unless `force`)."""
    from apps.market_data.services import trends

    info = trends.plan()
    summary = {"period": info["period"], "fresh": info["fresh"], "planned_ai_calls": 0 if info["fresh"] and not params.get("force") else 1}
    if not params.get("run"):
        return {"queued": False, "preview": summary}
    if info["fresh"] and not params.get("force"):
        return {"queued": False, "reason": "A fresh brief exists; pass force to refresh it.", "preview": summary}
    from apps.market_data.tasks import refresh_food_trends

    refresh_food_trends.defer(force=bool(params.get("force")))
    return {"queued": True, **summary}


def specials_photo(params):
    """Retry the photo for one Generate Specials request whose photo failed (one image call; the request must be complete)."""
    from apps.specials.models import SpecialRequest
    from apps.specials import services

    record = SpecialRequest.objects.defer("image").get(pk=params["request_id"])
    if record.status != "complete" or record.image_status not in ("failed", "") or not record.image_prompt:
        return {"queued": False, "reason": "Only a completed request without a photo (and with an image prompt) can be retried.", "image_status": record.image_status}
    if not params.get("run"):
        return {"queued": False, "preview": {"image_calls": 1, "model": services._limit("IMAGE_MODEL", "")}}
    record.image_status = "pending"
    record.save(update_fields=["image_status"])
    services.start_image(record, model=(params.get("model") or "")[:60] or None)
    return {"queued": True, "id": record.pk}


def specials_run(params):
    """Preview (default) or queue one Generate Specials search for a restaurant, with the same caps and cache as the owner page."""
    from apps.restaurants.models import Restaurant
    from apps.specials import services

    restaurant = Restaurant.objects.get(pk=params["restaurant_id"])
    ingredients = params.get("ingredients", "")
    info = services.preview(restaurant, ingredients, params.get("notes", ""))
    if not params.get("run"):
        return {"queued": False, "preview": info}
    try:
        record, reused = services.create_request(restaurant, ingredients, params.get("notes", ""))
    except services.SpecialsRefused as refusal:
        return {"queued": False, "reason": str(refusal), "preview": info}
    services.start(record)
    return {"queued": not reused, "id": record.pk, "status": record.status, "reused": reused, "preview": info}


INTERRUPTED = ("queued", "topup", "matching", "menu_ai", "reviews", "synthesis")


def resume_report_chain(run_id):
    """The only write the console allows: re-queue an interrupted owner run's chain (same as the admin action; the chain keeps its caps)."""
    run = AcquisitionRun.objects.get(pk=run_id, owner_review=True)
    if run.report_stage not in INTERRUPTED:
        return {"queued": False, "reason": f"stage is '{run.report_stage}', not interrupted"}
    queue_report_chain(run)
    return {"queued": True, "run": run.pk, "stage": run.report_stage}


def price_dish(params):
    """Preview (default), queue (`run`) or read (`show` = query id) a "what do rivals charge for X?" search. Same caps as the owner tool."""
    from apps.price_check import dish_find
    from apps.price_check.models import DishQuery
    from apps.restaurants.models import Restaurant

    restaurant = Restaurant.objects.get(pk=params["restaurant_id"])
    price = params.get("price") or None
    if params.get("show"):
        record = DishQuery.objects.get(pk=params["show"], restaurant=restaurant)
        data = dish_find.result(restaurant, record.answer, price)
        return {"query": record.text, "status": record.status, "error": record.error, "cost": str(record.estimated_cost_usd), "lines": dish_find.summary(record, price), "median": str(data["median"]) if data["median"] else None}
    query, notes = params.get("query", ""), params.get("notes", "")
    info = dish_find.plan(restaurant, query, notes)
    if not params.get("run"):
        return {"plan": info, "dry_run": True}
    record, reason = dish_find.start(restaurant, query, notes)
    return {"plan": info, "queued": bool(record), "reason": reason, "query_id": record.pk if record else None, "status": record.status if record else None}


def price_check(params):
    """Preview (default), queue (`run`) or read (`show`) a menu price check for a restaurant. Same caps as the staff page."""
    from apps.price_check import services
    from apps.restaurants.models import Restaurant

    restaurant = Restaurant.objects.get(pk=params["restaurant_id"])
    if params.get("show"):
        data = services.comparison(restaurant)
        if data is None:
            return {"error": "no venue yet"}
        result = data["result"]
        rows = [{k: r[k] for k in ("name", "price", "status", "basis", "low", "median", "high", "position", "peers_with_match")} for r in result["dishes"]]
        return {"compared": result["compared"], "not_compared": result["not_compared"], "roster": data["roster"], "dishes": rows,
                "matches": {r["name"]: r["matches"] for r in result["dishes"] if r["status"] == "compared"}}
    if params.get("match"):  # queue the model matching pass for the current menus (one capped call; identical menus reuse the saved answer)
        from apps.price_check import llm_match

        record, reason = llm_match.start(restaurant)
        return {"queued": bool(record), "reason": reason, "match_id": record.pk if record else None, "status": record.status if record else None, "plan": llm_match.plan(restaurant)}
    if params.get("llm_lab_id"):  # side by side: the code-only comparison and the model-picked matches priced by code
        import json as _json
        from apps.price_check import llm_match
        from apps.prompt_lab.models import LabRun

        answer = _json.loads(LabRun.objects.get(pk=params["llm_lab_id"]).output_text)
        mine = llm_match.compare(restaurant, answer)
        code = {r["name"]: r for r in services.comparison(restaurant)["result"]["dishes"]}
        table = []
        for row in mine["dishes"]:
            c = code.get(row["name"]) or {}
            llm_venues = {m["venue"] for m in row["matches"]}
            code_venues = {m["venue"] for m in c.get("matches", [])} if c else set()
            table.append({"dish": row["name"], "price": str(row["price"]), "llm": {"peers": row["peers"], "basis": row["basis"], "low": str(row["low"]), "median": str(row["median"]), "high": str(row["high"]), "position": row["position"]},
                          "code": {"peers": c.get("peers_with_match"), "basis": c.get("basis"), "low": str(c.get("low")), "median": str(c.get("median")), "high": str(c.get("high")), "position": c.get("position")},
                          "only_llm": sorted(llm_venues - code_venues), "only_code": sorted(code_venues - llm_venues),
                          "llm_matches": [f"{m['match'][:3]} {m['venue']}: {m['dish']} ${m['price']}" for m in row["matches"]]})
        return {"table": table, "dropped": mine["dropped"]}
    if params.get("menus_text"):
        return {"text": services.menus_text(restaurant)}
    if params.get("stop"):
        from apps.market_data.models import AcquisitionRun, AcquisitionTask

        run = services.runner.active_price_run(restaurant)
        if run is None:
            return {"stopped": None}
        unfinished = run.tasks.exclude(status__in=AcquisitionTask.TERMINAL)
        count = unfinished.update(status=AcquisitionTask.Status.FAILED, error="Stopped by staff.")
        run.status = AcquisitionRun.Status.FAILED
        run.save(update_fields=["status"])
        return {"stopped": run.pk, "tasks_closed": count}
    if params.get("extract_now"):
        # Recovery for a menu task claimed by an older shared worker.  Reset and
        # enqueue it; provider calls must stay out of this HTTP request or a
        # slow model response can make Gunicorn abort the worker (SystemExit).
        from apps.market_data.models import AcquisitionTask
        from apps.market_data.services import dispatch

        task = AcquisitionTask.objects.select_related("run").get(pk=params["extract_now"])
        if task.kind != AcquisitionTask.Kind.MENU or task.run.kind != task.run.Kind.PRICE:
            raise ValueError("extract_now accepts only a PriceGap menu task")
        if not task.is_terminal:
            return {"task_id": task.pk, "queued": False, "status": task.status, "detail": "Task is already active; no duplicate recovery job was queued."}
        task.status = AcquisitionTask.Status.QUEUED
        task.error = ""
        task.detail = "Queued for the current extractor (staff recovery)."
        task.finished_at = None
        task.next_check_at = None
        task.save(update_fields=["status", "error", "detail", "finished_at", "next_check_at"])
        dispatch.enqueue(task, 0)
        return {"task_id": task.pk, "queued": True, "status": task.status, "detail": task.detail}
    if params.get("reset_task"):
        from apps.market_data.models import AcquisitionTask
        from apps.market_data.services.runner import refresh_run

        task = AcquisitionTask.objects.select_related("run").get(pk=params["reset_task"])
        if task.status == AcquisitionTask.Status.RUNNING:
            task.status = AcquisitionTask.Status.FAILED
            task.error = "Synchronous staff recovery timed out; no menu was written."
            task.detail = "Failed safely after the recovery request timed out."
            task.finished_at = timezone.now()
            task.save(update_fields=["status", "error", "detail", "finished_at"])
            refresh_run(task.run)
        return {"task_id": task.pk, "status": task.status, "detail": task.detail, "error": task.error}
    if params.get("quarantine_menu"):
        from apps.market_data.models import ExtractedMenu

        menu = ExtractedMenu.objects.get(pk=params["quarantine_menu"])
        if menu.items.exists():
            raise ValueError("Only an empty menu artifact can be quarantined")
        menu.status = ExtractedMenu.Status.FAILED
        menu.coverage_notes = list(menu.coverage_notes or []) + ["Quarantined by staff: extraction completed without any menu items."]
        menu.save(update_fields=["status", "coverage_notes"])
        return {"menu_id": menu.pk, "status": menu.status}
    if params.get("add"):
        venue = services.add_competitor(restaurant, params["add"])
        return {"added": venue.name, "place_id": venue.google_place_id, "address": venue.address}
    plan = services.plan(restaurant)
    if not params.get("run"):
        return {"queued": False, "plan": plan}
    run = services.start(restaurant, user=None, force_refresh=bool(params.get("force_refresh")))
    return {"queued": True, "run_id": run.pk, "status": run.status, "plan": plan}


def share_price_check(params):
    """Create the owner-approved public preview without sending any email."""
    from apps.prospects.build import build_pricegap_preview, public_url
    from apps.restaurants.models import Restaurant

    prospect = build_pricegap_preview(Restaurant.objects.get(pk=params["restaurant_id"]))
    return {"id": prospect.pk, "status": prospect.status, "url": public_url(prospect), "dishes": len(prospect.selected)}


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
        if body.get("action") == "beta":
            from .beta import prepare
            result = prepare(body.get("args") or {})
            if isinstance(result, dict) and "path" in result:
                result["url"] = request.build_absolute_uri(result.pop("path"))
            response = JsonResponse({"result": result})
            response["Cache-Control"] = "no-store"
            return response
        if body.get("action") == "resume_report_chain":
            return JsonResponse({"result": resume_report_chain(body.get("run_id"))})
        if body.get("action") == "retry_blocked_crawls":
            return JsonResponse({"result": retry_blocked_crawls(body.get("run_id"))})
        if body.get("action") == "free_crawl_probe":
            return JsonResponse({"result": free_crawl_probe(body.get("url"))})
        if body.get("action") == "outscraper_summary":
            return JsonResponse({"result": outscraper_summary(body.get("request_id"))})
        if body.get("action") == "delivery_build":
            return JsonResponse({"result": delivery_build(body.get("params") or {})})
        if body.get("action") == "trends_refresh":
            return JsonResponse({"result": trends_refresh(body.get("params") or {})}, json_dumps_params={"default": str})
        if body.get("action") == "specials_photo":
            return JsonResponse({"result": specials_photo(body.get("params") or {})}, json_dumps_params={"default": str})
        if body.get("action") == "specials_run":
            return JsonResponse({"result": specials_run(body.get("params") or {})}, json_dumps_params={"default": str})
        if body.get("action") == "lab_run":
            return JsonResponse({"result": lab_run(body.get("params") or {})})
        if body.get("action") == "price_dish":
            return JsonResponse({"result": price_dish(body.get("params") or {})}, json_dumps_params={"default": str})
        if body.get("action") == "price_check":
            return JsonResponse({"result": price_check(body.get("params") or {})}, json_dumps_params={"default": str})
        if body.get("action") == "share_price_check":
            return JsonResponse({"result": share_price_check(body.get("params") or {})}, json_dumps_params={"default": str})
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
