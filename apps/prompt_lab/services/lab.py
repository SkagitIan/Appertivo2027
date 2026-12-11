"""Prompt lab: build a context (free), preview its size, and run one capped call with a prompt you can edit and rerun.

Never collects data. The only paid step is `execute`, which runs as a job, checks the daily and token caps first and
answers from an earlier identical run instead of calling again. Everything goes through AIGateway.
"""
import hashlib
import json
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from apps.ai_engine.services.gateway import AIGateway
from apps.market_synthesis import prompts
from apps.market_synthesis.services.pack import approx_tokens, build_pack
from apps.market_synthesis.models import SynthesisRun
from apps.prompt_lab.models import LabRun

PLACEHOLDER = "{context}"


class LabBlocked(RuntimeError):
    pass


def config():
    return settings.PROMPT_LAB


def starting_prompts():
    """Built-in prompts to start from: {key: {label, system, schema_key}}."""
    return {
        "open": {"label": f"Report cards: {prompts.OPEN_PROMPT_VERSION} (what owners see)", "system": prompts.OPEN_SYSTEM, "schema_key": "open"},
        "full": {"label": f"Full analysis: {prompts.PROMPT_VERSION}", "system": prompts.SYSTEM, "schema_key": "full"},
        "blank": {"label": "Blank (write your own)", "system": "", "schema_key": "none"},
    }


def schema_for(schema_key, custom=None):
    return {"open": prompts.OPEN_SCHEMA, "full": prompts.SCHEMA, "custom": custom}.get(schema_key)


def message_for(instruction, context_text):
    """The text sent as the user message: the instruction with the context placed at {context}, or after it."""
    instruction = (instruction or "").strip()
    if PLACEHOLDER in instruction:
        return instruction.replace(PLACEHOLDER, context_text)
    return f"{instruction}\n\n{context_text}".strip() if instruction else context_text


def _pack_for(venue, competitor_ids):
    from apps.market_data.models import Venue

    competitors = list(Venue.objects.filter(pk__in=competitor_ids))
    return build_pack(venue, competitors)


def context_from(source, *, restaurant_id=None, synthesis_run_id=None, text=""):
    """Returns dict(text, source, venue, competitor_ids). Reads stored data only."""
    if source == "restaurant":
        from apps.restaurants.models import Restaurant
        from apps.review_analysis.services.runner import competitors_for_restaurant

        restaurant = Restaurant.objects.select_related("venue").get(pk=restaurant_id)
        if restaurant.venue is None:
            raise LabBlocked("That restaurant has no linked venue yet, so there is no data pack to build.")
        competitors = competitors_for_restaurant(restaurant)
        pack = build_pack(restaurant.venue, competitors)
        from apps.workspace.feedback import with_feedback

        text = with_feedback(pack["text"], restaurant.organization)
        return {"text": text, "source": f"data pack for {restaurant.name} ({len(competitors)} competitors, built now)", "venue": restaurant.venue, "competitor_ids": [v.pk for v in competitors]}
    if source == "run":
        run = SynthesisRun.objects.select_related("subject").get(pk=synthesis_run_id)
        if not run.pack_text:
            raise LabBlocked("That synthesis run has no saved pack text.")
        return {"text": run.pack_text, "source": f"saved pack of synthesis run {str(run.pk)[:8]} ({run.subject.name})", "venue": run.subject, "competitor_ids": [v.pk for v in run.competitors.all()]}
    if not (text or "").strip():
        raise LabBlocked("Paste some context text, or pick a restaurant.")
    return {"text": text, "source": "pasted text", "venue": None, "competitor_ids": []}


def input_hash(*, system, instruction, context_hash, schema_key, custom_schema, provider, model, max_output_tokens, reasoning_effort=""):
    parts = [system, instruction, context_hash, schema_key, custom_schema, provider, model, max_output_tokens]
    if reasoning_effort:
        parts.append(reasoning_effort)  # only when set, so earlier runs keep matching
    blob = json.dumps(parts, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


def resolved_model(provider, model):
    return provider or settings.MARKET_SYNTHESIS["PROVIDER"], model or ""


def estimate(*, system, instruction, context_text, schema_key="none", custom_schema=None, provider="", model="", max_output_tokens=16000, reasoning_effort=""):
    """Free preview: size against the cap, calls left today, and whether an identical run already exists."""
    message = message_for(instruction, context_text)
    tokens = approx_tokens(message) + approx_tokens(system or "")
    provider, model = resolved_model(provider, model)
    context_hash = hashlib.sha256(context_text.encode()).hexdigest()
    key = input_hash(system=system, instruction=instruction, context_hash=context_hash, schema_key=schema_key, custom_schema=custom_schema, provider=provider, model=model, max_output_tokens=max_output_tokens, reasoning_effort=reasoning_effort)
    cached = LabRun.objects.filter(input_hash=key, status=LabRun.Status.COMPLETE).order_by("-created_at").first()
    used = runs_today()
    return {"approx_input_tokens": tokens, "token_cap": config()["MAX_INPUT_TOKENS"], "within_cap": tokens <= config()["MAX_INPUT_TOKENS"],
            "calls_left_today": max(0, config()["MAX_RUNS_PER_DAY"] - used), "already_run": cached, "provider": provider, "model": model or "(provider default)",
            "input_hash": key, "context_hash": context_hash}


def runs_today():
    return LabRun.objects.filter(ai_calls__gt=0, created_at__gte=timezone.now() - timedelta(days=1)).count()


def create_run(user, *, label="", note="", parent=None, context, system, instruction, schema_key="none", custom_schema=None, provider="", model="", max_output_tokens=16000, reasoning_effort=""):
    provider, model = resolved_model(provider, model)
    max_output_tokens = max(500, min(int(max_output_tokens or 16000), config()["MAX_OUTPUT_TOKENS"]))
    info = estimate(system=system, instruction=instruction, context_text=context["text"], schema_key=schema_key, custom_schema=custom_schema, provider=provider, model=model, max_output_tokens=max_output_tokens, reasoning_effort=reasoning_effort)
    return LabRun.objects.create(
        created_by=user, parent=parent, label=label[:120], note=note, context_source=context["source"], venue=context["venue"], competitor_ids=context["competitor_ids"],
        context_text=context["text"], context_hash=info["context_hash"], system_prompt=system, instruction=instruction, schema_key=schema_key, custom_schema=custom_schema,
        provider=provider, model=model, max_output_tokens=max_output_tokens, reasoning_effort=reasoning_effort, input_hash=info["input_hash"], estimated_input_tokens=info["approx_input_tokens"])


def _check(run, output):
    """For the findings schemas on a data pack: drop what the production checks would drop (unknown ids, numbers not in the pack)."""
    if run.schema_key not in ("open", "full") or run.venue is None or not isinstance(output, dict):
        return None
    from apps.market_synthesis.services.validate import validate_findings

    pack = _pack_for(run.venue, run.competitor_ids)
    if pack["hash"] != hashlib.sha256(run.context_text.encode()).hexdigest() and not run.context_text.startswith(pack["text"]):
        return {"skipped": "The stored data changed since this context was built, so row ids cannot be checked."}
    kept, dropped = validate_findings(output, pack)
    return {"kept": kept, "dropped": dropped}


def execute(run_id, *, caller=None):
    """Run one experiment (job body). Caps are checked before the call; an identical finished run is reused."""
    run = LabRun.objects.get(pk=run_id)
    if run.status != LabRun.Status.PENDING:
        return run  # never start a second paid call for the same row
    run.status = LabRun.Status.RUNNING
    run.save(update_fields=["status"])
    try:
        if run.estimated_input_tokens > config()["MAX_INPUT_TOKENS"]:
            raise LabBlocked(f"About {run.estimated_input_tokens:,} tokens; the limit is {config()['MAX_INPUT_TOKENS']:,} (PROMPT_LAB_MAX_INPUT_TOKENS).")
        earlier = LabRun.objects.filter(input_hash=run.input_hash, status=LabRun.Status.COMPLETE).exclude(pk=run.pk).order_by("-created_at").first()
        if earlier:
            run.output_text, run.output_json, run.usage, run.cached_from = earlier.output_text, earlier.output_json, earlier.usage, earlier
            run.note = (run.note + "\n" if run.note else "") + "Identical to an earlier run: reused its answer, no AI call."
        else:
            if runs_today() >= config()["MAX_RUNS_PER_DAY"]:
                raise LabBlocked(f"Daily limit of {config()['MAX_RUNS_PER_DAY']} lab calls reached (PROMPT_LAB_MAX_RUNS_PER_DAY).")
            run.ai_calls = 1  # counted before the call so a failure still shows the attempt
            run.save(update_fields=["ai_calls"])
            _call(run, caller)
        run.checked = _check(run, run.output_json)
        run.status, run.finished_at = LabRun.Status.COMPLETE, timezone.now()
    except Exception as exc:
        run.error = f"{type(exc).__name__}: {exc}"[:2000]
        run.status, run.finished_at = LabRun.Status.FAILED, timezone.now()
    run.save()
    return run


def _call(run, caller):
    schema = schema_for(run.schema_key, run.custom_schema)
    message = message_for(run.instruction, run.context_text)
    if caller:
        text, output, usage = caller(message, run)
    else:
        result = AIGateway().generate(
            message, task_category="structured" if schema else "fast_precise", system_instruction=run.system_prompt, response_schema=schema,
            provider=run.provider or None, model=run.model or None, user=run.created_by, max_output_tokens=run.max_output_tokens, reasoning_effort=run.reasoning_effort or None, timeout=config()["TIMEOUT"])
        text, output = result.get("text") or "", result.get("structured_output")
        usage = {**(result.get("usage") or {}), "model": result.get("model"), "estimated_cost_usd": result.get("estimated_cost_usd"), "request_id": result.get("request_id"),
                 "finish_reason": (result.get("metadata") or {}).get("finish_reason")}
    run.output_text, run.usage = text, usage
    if isinstance(output, dict) or isinstance(output, list):
        run.output_json = output
    elif text.strip().startswith(("{", "[")):
        try:
            run.output_json = json.loads(text)
        except ValueError:
            pass
    run.save()
    if schema and run.output_json is None:
        raise LabBlocked(f"The model returned no valid JSON (finish reason: {usage.get('finish_reason') or 'unknown'}; output tokens: {usage.get('output_tokens')}, limit {run.max_output_tokens}). The raw text is kept below.")


def start(run):
    """Queue the run; the paid call never happens inside a web request."""
    from django.db import transaction

    if config()["DISPATCH"] == "inline":
        return execute(run.pk)

    def defer():
        from apps.prompt_lab.tasks import run_lab_job

        run_lab_job.defer(run_id=str(run.pk))

    transaction.on_commit(defer)
