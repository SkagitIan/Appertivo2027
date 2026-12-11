import hashlib
"""Plan (free) and run (one paid call) a full-context synthesis. Cap checked before the call; identical packs are never re-sent."""
from django.conf import settings
from django.utils import timezone

from apps.ai_engine.services.gateway import AIGateway
from apps.market_synthesis.models import SynthesisRun
from apps.market_synthesis.prompts import OPEN_PROMPT_VERSION, PROMPT_VERSION, for_version
from apps.market_synthesis.services.pack import approx_tokens, build_pack
from apps.workspace.feedback import with_feedback
from apps.market_synthesis.services.validate import validate_categories, validate_findings, validate_workings


class SynthesisBlocked(RuntimeError):
    pass


def config():
    return settings.MARKET_SYNTHESIS


def estimate(pack, version=PROMPT_VERSION):
    return approx_tokens(pack["text"]) + approx_tokens(for_version(version)[0])


def plan(subject, competitors, *, provider=None, model=None, open_prompt=False, organization=None):
    """Free preview: section sizes, token estimate against the cap, and whether an identical pack was already analyzed."""
    pack = build_pack(subject, competitors)
    if organization is not None:
        pack = {**pack, "text": with_feedback(pack["text"], organization)}
        pack["hash"] = hashlib.sha256(pack["text"].encode()).hexdigest()
    version = OPEN_PROMPT_VERSION if open_prompt else PROMPT_VERSION
    tokens = estimate(pack, version)
    provider, model = provider or config()["PROVIDER"], model if model is not None else config()["MODEL"]
    cached = SynthesisRun.objects.filter(pack_hash=pack["hash"], prompt_version=version, provider=provider, model=model, status=SynthesisRun.Status.COMPLETE).order_by("-created_at").first()
    return {"sections": pack["sections"], "approx_input_tokens": tokens, "token_cap": config()["MAX_INPUT_TOKENS"], "within_cap": tokens <= config()["MAX_INPUT_TOKENS"],
            "planned_ai_calls": 0 if cached else 1, "already_analyzed": cached is not None, "provider": provider, "model": model or "(provider default)",
            "pack_hash": pack["hash"]}


def compare_settings():
    """The second model used for side-by-side tests: (provider, model)."""
    return config()["COMPARE_PROVIDER"], config()["COMPARE_MODEL"]


def create_run(subject, competitors, *, organization=None, user=None, provider=None, model=None, open_prompt=False):
    provider, model = provider or config()["PROVIDER"], model if model is not None else config()["MODEL"]
    run = SynthesisRun.objects.create(subject=subject, organization=organization, initiated_by=user, provider=provider, model=model, prompt_version=OPEN_PROMPT_VERSION if open_prompt else PROMPT_VERSION)
    run.competitors.set([v for v in competitors if v.pk != subject.pk])
    return run


def _note(run, message):
    run.notes = [*run.notes, message]


def _apply(run, output, pack):
    findings, dropped = validate_findings(output, pack)
    findings.sort(key=lambda f: -(f.get("surprise_score") or 0))  # open-prompt runs: the model's own surprise rating, highest first (stable for the rest)
    categories, dropped_points = validate_categories(output, pack)
    run.workings = validate_workings(output, pack)
    run.categories, run.findings, run.dropped = categories, findings, [*dropped, *dropped_points]
    run.numbers_needed, run.data_gaps = output.get("numbers_needed") or [], output.get("data_gaps") or []


def run_synthesis(run, *, caller=None):
    """Build the pack, check the cap, reuse an identical earlier result or make exactly one call, validate, save."""
    run.status, run.started_at = SynthesisRun.Status.RUNNING, timezone.now()
    run.save()
    pack = build_pack(run.subject, list(run.competitors.all()))
    if run.organization_id:  # the owner's thumbs ride along, and change the hash so new feedback is never answered from an old result
        pack = {**pack, "text": with_feedback(pack["text"], run.organization)}
        pack["hash"] = hashlib.sha256(pack["text"].encode()).hexdigest()
    run.pack_text, run.pack_sections, run.pack_hash = pack["text"], pack["sections"], pack["hash"]
    run.estimated_input_tokens = estimate(pack, run.prompt_version)
    run.save()
    if run.estimated_input_tokens > config()["MAX_INPUT_TOKENS"]:
        raise SynthesisBlocked(f"The pack is about {run.estimated_input_tokens} tokens; the limit is {config()['MAX_INPUT_TOKENS']} (MARKET_SYNTHESIS_MAX_INPUT_TOKENS).")
    earlier = SynthesisRun.objects.filter(pack_hash=run.pack_hash, prompt_version=run.prompt_version, provider=run.provider, model=run.model, status=SynthesisRun.Status.COMPLETE).exclude(pk=run.pk).order_by("-created_at").first()
    if earlier is not None:
        run.raw_output, run.cached_from = earlier.raw_output, earlier
        _note(run, "Identical pack already analyzed: reused that result, no AI call.")
    else:
        run.ai_calls = 1  # counted before the call, so a failure still shows the attempt
        run.save()
        call = caller or _gateway_call
        run.raw_output, run.usage = call(pack["text"], run)
        run.save()  # keep the paid answer before any checking, so a bug in the checks can never lose it
    _apply(run, run.raw_output or {}, pack)
    run.status, run.finished_at = SynthesisRun.Status.COMPLETE, timezone.now()
    run.save()
    return run


def max_output_tokens(run):
    """The output cap for this run's provider: the main provider's limit, or the larger one for the comparison provider."""
    cfg = config()
    return cfg["MAX_OUTPUT_TOKENS"] if run.provider == cfg["PROVIDER"] else cfg["COMPARE_MAX_OUTPUT_TOKENS"]


def _gateway_call(prompt, run):
    cfg = config()
    limit = max_output_tokens(run)
    system, schema = for_version(run.prompt_version)
    result = AIGateway().generate(
        prompt, task_category="structured", system_instruction=system, response_schema=schema, provider=run.provider, model=run.model or None,
        organization=run.organization, user=run.initiated_by, max_output_tokens=limit, timeout=cfg["TIMEOUT"])
    output = result.get("structured_output")
    if not isinstance(output, dict):
        text, usage, meta = result.get("text") or "", result.get("usage") or {}, result.get("metadata") or {}
        run.raw_output, run.usage = {"unparsed_text": text}, {**usage, "model": result.get("model"), "request_id": result.get("request_id"), **meta}
        run.save()  # keep the paid answer so it can be read
        reason = meta.get("finish_reason") or meta.get("status") or "unknown"
        raise SynthesisBlocked(f"{result.get('provider')} returned no valid JSON. Finish reason: {reason}; output tokens: {usage.get('output_tokens')} (limit {limit}); "
                               f"{len(text)} characters received, ending with: {text[-200:]!r}. The raw text is saved on this run.")
    return output, {**(result.get("usage") or {}), "model": result.get("model"), "estimated_cost_usd": result.get("estimated_cost_usd"), "request_id": result.get("request_id")}
