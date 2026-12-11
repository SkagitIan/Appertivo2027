"""Staff prompt lab pages. Views parse the request and check access; the work is in services/lab.py and presentation.py."""
import difflib
import json

from django.contrib import messages
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.ratelimit import rate_limit
from apps.market_synthesis.models import SynthesisRun
from apps.restaurants.models import Restaurant
from apps.staff_console.access import staff_only
from . import presentation
from .models import LabRun
from .services import lab


def _choices():
    restaurants = Restaurant.objects.exclude(venue__isnull=True).select_related("venue").order_by("name")
    runs = SynthesisRun.objects.exclude(pack_text="").select_related("subject").order_by("-created_at")[:15]
    return restaurants, runs


def _initial(request):
    """Form values: a copy of an earlier run (?from=), a built-in prompt (?start=), or empty."""
    source = request.GET.get("from")
    if source:
        run = get_object_or_404(LabRun, pk=source)
        return {"label": f"{run.label or 'Experiment'} (edit)", "system": run.system_prompt, "instruction": run.instruction, "schema_key": run.schema_key,
                "custom_schema": json.dumps(run.custom_schema, indent=2) if run.custom_schema else "", "provider": run.provider, "model": run.model,
                "max_output_tokens": run.max_output_tokens, "reasoning_effort": run.reasoning_effort, "context_source": "same", "parent": run}
    start = lab.starting_prompts().get(request.GET.get("start") or "open")
    return {"label": "", "system": start["system"], "instruction": "", "schema_key": start["schema_key"], "custom_schema": "", "provider": "", "model": "",
            "max_output_tokens": 16000, "reasoning_effort": "", "context_source": "restaurant", "parent": None, "restaurant_id": request.GET.get("restaurant", "")}


def _form_from_post(post, parent):
    return {"label": post.get("label", ""), "system": post.get("system", ""), "instruction": post.get("instruction", ""), "schema_key": post.get("schema_key", "none"),
            "custom_schema": post.get("custom_schema", ""), "provider": post.get("provider", ""), "model": post.get("model", "").strip(),
            "max_output_tokens": post.get("max_output_tokens") or 16000, "reasoning_effort": post.get("reasoning_effort", ""), "context_source": post.get("context_source", "restaurant"), "parent": parent,
            "restaurant_id": post.get("restaurant_id", ""), "synthesis_run_id": post.get("synthesis_run_id", ""), "context_text": post.get("context_text", ""), "note": post.get("note", "")}


def _context(form):
    if form["context_source"] == "same":
        parent = form["parent"]
        if parent is None:
            raise lab.LabBlocked("There is no earlier run to reuse the context from.")
        return {"text": parent.context_text, "source": parent.context_source, "venue": parent.venue, "competitor_ids": parent.competitor_ids}
    return lab.context_from(form["context_source"], restaurant_id=form.get("restaurant_id") or None, synthesis_run_id=form.get("synthesis_run_id") or None, text=form.get("context_text", ""))


def _custom_schema(form):
    if form["schema_key"] != "custom":
        return None
    try:
        value = json.loads(form["custom_schema"])
    except ValueError as exc:
        raise lab.LabBlocked(f"The custom schema is not valid JSON: {exc}")
    if not isinstance(value, dict):
        raise lab.LabBlocked("The custom schema must be a JSON object.")
    return value


@staff_only
@rate_limit("lab", 40, 3600)
def new(request):
    restaurants, runs = _choices()
    estimate = None
    if request.method == "POST":
        parent = LabRun.objects.filter(pk=request.POST.get("parent_id") or None).first()
        form = _form_from_post(request.POST, parent)
        try:
            context, schema = _context(form), _custom_schema(form)
            params = dict(system=form["system"], instruction=form["instruction"], schema_key=form["schema_key"], custom_schema=schema, provider=form["provider"], model=form["model"],
                          max_output_tokens=int(form["max_output_tokens"] or 16000), reasoning_effort=form["reasoning_effort"])
            if request.POST.get("action") == "run":
                run = lab.create_run(request.user, label=form["label"], note=form.get("note", ""), parent=parent, context=context, **params)
                info = lab.estimate(context_text=context["text"], **params)
                if not info["within_cap"]:
                    raise lab.LabBlocked(f"About {info['approx_input_tokens']:,} tokens; the limit is {info['token_cap']:,}.")
                if info["calls_left_today"] <= 0 and info["already_run"] is None:
                    raise lab.LabBlocked("Today's lab call limit is used up.")
                lab.start(run)
                return redirect("lab-detail", pk=run.pk)
            estimate = lab.estimate(context_text=context["text"], **params)
            estimate["context_source"] = context["source"]
            estimate["context_chars"] = len(context["text"])
        except (lab.LabBlocked, ValueError, Restaurant.DoesNotExist, SynthesisRun.DoesNotExist) as exc:
            messages.error(request, str(exc) or "Something about that form is wrong.")
    else:
        form = _initial(request)
    return render(request, "staff/lab_new.html", {"form": form, "estimate": estimate, "restaurants": restaurants, "synthesis_runs": runs,
                                                  "starting": lab.starting_prompts(), "nav": "lab"})


@staff_only
def home(request):
    runs = LabRun.objects.select_related("venue", "parent")[:40]
    return render(request, "staff/lab_home.html", {"runs": runs, "calls_today": lab.runs_today(), "calls_cap": lab.config()["MAX_RUNS_PER_DAY"], "nav": "lab"})


@staff_only
def detail(request, pk):
    run = get_object_or_404(LabRun, pk=pk)
    shown = presentation.present(run) if run.status == LabRun.Status.COMPLETE else None
    return render(request, "staff/lab_detail.html", {
        "run": run, "shown": shown, "children": run.children.all()[:10], "raw": json.dumps(run.output_json, indent=2) if run.output_json is not None else run.output_text,
        "working": run.status in (LabRun.Status.PENDING, LabRun.Status.RUNNING), "nav": "lab",
        "recent": LabRun.objects.exclude(pk=run.pk)[:15]})


@staff_only
def compare(request):
    a, b = get_object_or_404(LabRun, pk=request.GET.get("a")), get_object_or_404(LabRun, pk=request.GET.get("b"))
    diff = difflib.HtmlDiff(wrapcolumn=70).make_table((a.system_prompt + "\n\n" + a.instruction).splitlines(), (b.system_prompt + "\n\n" + b.instruction).splitlines(), "Prompt A", "Prompt B", context=True, numlines=2)
    return render(request, "staff/lab_compare.html", {
        "a": a, "b": b, "diff": diff, "shown_a": presentation.present(a) if a.status == "complete" else None, "shown_b": presentation.present(b) if b.status == "complete" else None,
        "same_context": a.context_hash == b.context_hash, "nav": "lab"})
