"""Paid, saved menu-opportunity analysis over the stored local market."""

import hashlib
import re
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.ai_engine.services.gateway import AIGateway
from apps.market_data.models import VenueReview
from apps.market_synthesis.services.pack import approx_tokens
from apps.workspace.feedback import with_feedback

from . import opportunity_prompts, services
from .models import MenuOpportunityRun, SavedOpportunity


STOP_WORDS = {"a", "an", "and", "at", "for", "from", "in", "of", "on", "our", "the", "with"}
GENERIC_WORDS = {"cake", "dish", "item", "plate", "special", "style", "house", "served", "seasonal"}


class OpportunityRefused(ValueError):
    """A readable reason an owner cannot start this analysis."""


def _config():
    return getattr(settings, "MENU_OPPORTUNITIES", {})


def _clean(text, limit):
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def _tokens(text):
    from apps.menu_analysis.services.matcher import tokens

    return {word for word in tokens(text) if word not in STOP_WORDS and word not in GENERIC_WORDS}


def opportunity_key(name):
    """Stable storage key; simple plurals are folded by the shared menu matcher."""
    from apps.menu_analysis.services.matcher import tokens

    return " ".join(tokens(name))[:180]


def _same_idea(left, right):
    a, b = _tokens(left), _tokens(right)
    if not a or not b:
        return opportunity_key(left) == opportunity_key(right)
    return a == b or a.issubset(b) or b.issubset(a)


def _previous_names(restaurant):
    names = []
    for run in MenuOpportunityRun.objects.filter(restaurant=restaurant, status=MenuOpportunityRun.Status.COMPLETE).only("result")[:8]:
        for item in (run.result or {}).get("opportunities", []):
            name = _clean(item.get("name"), 160)
            if name and not any(_same_idea(name, old) for old in names):
                names.append(name)
    for item in SavedOpportunity.objects.filter(restaurant=restaurant).only("name")[:30]:
        if item.name and not any(_same_idea(item.name, old) for old in names):
            names.append(item.name)
    return names[:40]


def _compact_evidence(subject, competitors, subject_items, *, review_days=90):
    """Build only the evidence this decision needs, as compressed markdown."""
    lines = ["# APPERTIVO OPPORTUNITY EVIDENCE", "", "## REGIONAL PROFILE"]
    index = {}
    regional = services.menu_api.local_term_groups(subject) or []
    if regional:
        for number, group in enumerate(regional, 1):
            row_id = f"G{number}"
            terms = ", ".join(group.get("terms") or [])
            lines.append(f"- {row_id} | {group.get('section', '')} | {group.get('basis', '')} | {group.get('title', '')} | {terms}")
            index[row_id] = {"venue": None}
    else:
        lines.append("- No regional terms are stored.")

    lines.extend(["", "## SUBJECT MENU", f"### {subject.name} [SUBJECT]"])
    subject_names = []
    for item in subject_items:
        if item.get("drink"):
            continue
        subject_names.append(item.get("name", ""))
        row_id = f"I{item['id']}"
        price = f"${item['price']}" if item.get("price") else "price unknown"
        lines.append(f"- {row_id} | {item.get('section', '')} | {item.get('name', '')} | {price}")
        index[row_id] = {"venue": subject.pk, "drink": False}

    lines.extend(["", "## NEARBY FOOD MENUS"])
    items_by_venue = {}
    for venue in competitors:
        items = services.menu_api.menu_items(venue) or []
        items_by_venue[venue.pk] = items
        lines.append(f"### {venue.name} [V{venue.pk}]")
        if not items:
            lines.append("- No food menu stored.")
            continue
        for item in items:
            if item.get("drink"):
                continue
            row_id = f"I{item['id']}"
            price = f"${item['price']}" if item.get("price") else "price unknown"
            lines.append(f"- {row_id} | {item.get('section', '')} | {item.get('name', '')} | {price}")
            index[row_id] = {"venue": venue.pk, "drink": False}

    lines.extend(["", f"## RECENT NAMED-DISH REVIEWS ({review_days} DAYS)"])
    since = timezone.now() - timedelta(days=review_days)
    reviews = (VenueReview.objects.filter(venue__in=competitors, published_at__gte=since).select_related("venue").exclude(text="")
               .filter(Q(content_expires_at__isnull=True) | Q(content_expires_at__gt=timezone.now()))
               .order_by("-published_at", "pk"))
    review_rows = []
    for review in reviews:
        items = items_by_venue.get(review.venue_id) or []
        mentions = services.menu_api.dish_mentions([(item["id"], item["name"]) for item in items], [(review.pk, review.text)])
        if mentions:
            review_rows.append(review)
    for review in review_rows[:30]:
        row_id = f"R{review.pk}"
        date = review.published_at.date().isoformat() if review.published_at else "date unknown"
        text = _clean(review.text, 320)
        lines.append(f"- {row_id} | {review.venue.name} | {review.rating or '?'} stars | {date} | {text}")
        index[row_id] = {"venue": review.venue_id}
    if not review_rows:
        lines.append("- No recent review explicitly names a saved menu item.")
    return "\n".join(lines), index, subject_names


def context_for(restaurant, mode="first"):
    subject = restaurant.venue
    if subject is None:
        raise OpportunityRefused("Finish setting up your restaurant first.")
    subject_items = services.menu_api.menu_items(subject) or []
    if not subject_items:
        raise OpportunityRefused("Add your menu first so we can find a gap that fits what you already serve.")
    competitors = services.competitors_for(restaurant)
    if not competitors:
        raise OpportunityRefused("We need nearby menus before we can find local opportunities.")

    evidence, index, subject_names = _compact_evidence(subject, competitors, subject_items)
    avoid = _previous_names(restaurant)
    avoid_text = ", ".join(avoid) if avoid else "none yet"
    mode_text = "This is a first read." if mode == MenuOpportunityRun.Mode.FIRST else "This is a request for more ideas; do not repeat the ideas listed in AVOID."
    text = (
        f"## READ MODE\n{mode_text}\n\n"
        f"## AVOID\n{avoid_text}\n\n"
        "Use the regional profile, every nearby food menu and the named-dish review evidence. The SUBJECT menu is the menu to improve.\n\n"
        + evidence
    )
    text = with_feedback(text, restaurant.organization)
    return {"text": text, "index": index, "hash": hashlib.sha256(text.encode()).hexdigest(),
            "competitors": len(competitors), "subject_pk": subject.pk, "subject": subject,
            "subject_names": subject_names, "avoid_names": avoid, "subject_items": len(subject_names)}


def _input_hash(context, mode):
    return hashlib.sha256(f"{opportunity_prompts.PROMPT_VERSION}|{mode}|{context['text']}".encode()).hexdigest()


def estimate(restaurant, mode=MenuOpportunityRun.Mode.FIRST):
    context = context_for(restaurant, mode)
    tokens = (approx_tokens(context["text"]) + approx_tokens(opportunity_prompts.SYSTEM)
              + approx_tokens(opportunity_prompts.INSTRUCTION))
    key = _input_hash(context, mode)
    earlier = MenuOpportunityRun.objects.filter(restaurant=restaurant, input_hash=key, status=MenuOpportunityRun.Status.COMPLETE).order_by("-created_at").first()
    return {"approx_input_tokens": tokens, "token_cap": _config().get("MAX_INPUT_TOKENS", 120000),
            "within_cap": tokens <= _config().get("MAX_INPUT_TOKENS", 120000), "input_hash": key, "already_run": earlier,
            "competitors": context["competitors"]}


def runs_today(restaurant):
    since = timezone.now() - timedelta(days=1)
    return MenuOpportunityRun.objects.filter(restaurant__organization=restaurant.organization, created_at__gte=since, ai_calls__gt=0).count()


def create_run(restaurant, user=None, mode=MenuOpportunityRun.Mode.FIRST):
    if MenuOpportunityRun.objects.filter(restaurant=restaurant, status__in=[MenuOpportunityRun.Status.PENDING, MenuOpportunityRun.Status.RUNNING]).exists():
        raise OpportunityRefused("An opportunity read is already running.")
    info = estimate(restaurant, mode)
    if not info["within_cap"]:
        raise OpportunityRefused(f"The saved menus are about {info['approx_input_tokens']} tokens; that is more than this analysis can read at once.")
    if runs_today(restaurant) >= _config().get("MAX_PER_DAY", 3):
        raise OpportunityRefused("You've reached today's opportunity reads. Try again tomorrow.")
    run = MenuOpportunityRun.objects.create(restaurant=restaurant, created_by=user, mode=mode,
                                            prompt_version=opportunity_prompts.PROMPT_VERSION,
                                            input_hash=info["input_hash"], estimated_input_tokens=info["approx_input_tokens"])
    if info["already_run"] is not None:
        run.result, run.usage, run.reused_from = info["already_run"].result, info["already_run"].usage, info["already_run"]
        run.status, run.finished_at = MenuOpportunityRun.Status.COMPLETE, timezone.now()
        run.save(update_fields=["result", "usage", "reused_from", "status", "finished_at"])
    return run


def start(run):
    if run.status != MenuOpportunityRun.Status.PENDING:
        return run
    if _config().get("DISPATCH", "queue") == "inline":
        return execute(run.pk)

    def defer():
        from .tasks import run_opportunity_job

        run_opportunity_job.defer(run_id=run.pk)

    transaction.on_commit(defer)
    return run


def parse_markdown(text):
    """Turn the model's small markdown contract into the internal result shape."""
    if isinstance(text, dict):  # compatibility for old queued/caller results
        return text
    if not isinstance(text, str) or not text.strip():
        raise ValueError("The model returned no usable opportunity markdown.")
    result = {"opportunities": [], "data_notes": []}
    headings = list(re.finditer(r"(?im)^#{2,3}\s*(?:IDEA|OPPORTUNITY)\s*:\s*(.+?)\s*$", text))
    notes_match = re.search(r"(?ims)^#{2,3}\s*NOTES\s*$([\s\S]*)$", text)
    if notes_match:
        result["data_notes"] = [_clean(line, 260) for line in re.findall(r"(?m)^\s*[-*]\s+(.+?)\s*$", notes_match.group(1))[:4]]
    for number, heading in enumerate(headings):
        block_end = headings[number + 1].start() if number + 1 < len(headings) else (notes_match.start() if notes_match else len(text))
        block = text[heading.end():block_end]
        fields = {key: value.strip() for key, value in re.findall(r"(?im)^\s*[-*]\s*(?:\*\*)?([a-z_]+)(?:\*\*)?\s*:\s*(.+?)\s*$", block)}
        evidence = re.findall(r"\b[IRG]\d+\b", fields.get("evidence", ""))
        result["opportunities"].append({
            "name": heading.group(1).strip(" #:-*"),
            "kind": fields.get("kind", "menu_gap"),
            "category": fields.get("category", ""),
            "confidence": fields.get("confidence", "medium"),
            "evidence_ids": evidence,
            "marketing_angle": fields.get("angle", ""),
            "summary": fields.get("summary", ""),
            "why_fit": fields.get("why_fit", ""),
            "next_step": fields.get("next_step", ""),
        })
    if not result["opportunities"]:
        raise ValueError("The model returned no markdown ideas.")
    return result


def _good_ids(values, known):
    return [str(value).strip() for value in values or [] if str(value).strip() in known][:12]


def _evidence_counts(ids, context):
    menu_venues = {context["index"][row]["venue"] for row in ids
                   if row.startswith("I") and not context["index"][row].get("drink")
                   and context["index"][row].get("venue") not in (None, context["subject_pk"])}
    regional = any(row.startswith("G") for row in ids)
    reviews = sum(1 for row in ids if row.startswith("R"))
    return len(menu_venues), regional, reviews


def clean(output, context):
    if isinstance(output, str):
        output = parse_markdown(output)
    if not isinstance(output, dict):
        raise ValueError("The model returned no usable opportunity list.")
    known = set(context["index"])
    opportunities, dropped = [], 0
    for raw in output.get("opportunities") or []:
        name = _clean(raw.get("name"), 160)
        if (not name or any(_same_idea(name, old["name"]) for old in opportunities)
                or any(_same_idea(name, old) for old in context.get("avoid_names", []))
                or any(_same_idea(name, old) for old in context.get("subject_names", []))):
            dropped += 1
            continue
        ids = _good_ids(raw.get("evidence_ids"), known)
        menu_count, regional, reviews = _evidence_counts(ids, context)
        if not any(row.startswith("I") and not context["index"][row].get("drink")
                   and context["index"][row].get("venue") not in (None, context["subject_pk"]) for row in ids):
            dropped += 1
            continue
        kind = str(raw.get("kind") or "menu_gap")
        if kind not in {"menu_gap", "regional_fit", "hot_dish", "price_space"}:
            kind = "menu_gap"
        if kind == "regional_fit" and not regional:
            kind = "menu_gap"
        if kind == "hot_dish" and not reviews:
            kind = "menu_gap"
        confidence = str(raw.get("confidence") or "medium")
        if confidence not in {"high", "medium", "low"}:
            confidence = "medium"
        key = opportunity_key(name)
        if not key:
            dropped += 1
            continue
        opportunities.append({
            "key": key,
            "name": name,
            "kind": kind,
            "kind_label": kind.replace("_", " "),
            "category": _clean(raw.get("category"), 80),
            "marketing_angle": _clean(raw.get("marketing_angle") or raw.get("angle"), 260),
            "summary": _clean(raw.get("summary"), 260),
            "why_fit": _clean(raw.get("why_fit"), 320),
            "next_step": _clean(raw.get("next_step"), 240),
            "confidence": confidence,
            "menu_count": menu_count,
            "regional": regional,
            "review_count": reviews,
            "evidence_ids": ids,
        })
    if dropped:
        output_notes = [f"{dropped} repeated or unsupported idea(s) were left out."]
    else:
        output_notes = []
    output_notes.extend(_clean(note, 260) for note in (output.get("data_notes") or [])[:4] if _clean(note, 260))
    confidence_order = {"high": 0, "medium": 1, "low": 2}
    opportunities.sort(key=lambda item: (confidence_order.get(item["confidence"], 1), -item["menu_count"], item["name"].casefold()))
    for rank, item in enumerate(opportunities[:8], 1):
        item["rank"] = rank
    return {"opportunities": opportunities[:8], "notes": output_notes, "competitors": context["competitors"], "subject_items": context.get("subject_items", len(context.get("subject_names", [])))}


def execute(run_id, *, caller=None):
    run = MenuOpportunityRun.objects.select_related("restaurant", "created_by", "restaurant__organization", "restaurant__venue").get(pk=run_id)
    if run.status != MenuOpportunityRun.Status.PENDING:
        return run
    run.status = MenuOpportunityRun.Status.RUNNING
    run.save(update_fields=["status"])
    try:
        context = context_for(run.restaurant, run.mode)
        run.input_hash = _input_hash(context, run.mode)
        run.ai_calls = 1
        run.save(update_fields=["input_hash", "ai_calls"])
        if caller:
            output, usage = caller(context["text"]), {}
        else:
            result = AIGateway().generate(
                context["text"] + "\n\n" + opportunity_prompts.INSTRUCTION,
                task_category="structured", system_instruction=opportunity_prompts.SYSTEM,
                provider=_config().get("PROVIDER", "openai"), model=_config().get("MODEL", "gpt-5"),
                organization=run.restaurant.organization, restaurant=run.restaurant, user=run.created_by,
                max_output_tokens=_config().get("MAX_OUTPUT_TOKENS", 8000), timeout=_config().get("TIMEOUT", 600),
            )
            output = result.get("text") or ""
            usage = {**(result.get("usage") or {}), "model": result.get("model"), "estimated_cost_usd": result.get("estimated_cost_usd"), "request_id": result.get("request_id")}
        run.result, run.usage = clean(output, context), usage
        run.status = MenuOpportunityRun.Status.COMPLETE
    except Exception as exc:
        run.error = f"{type(exc).__name__}: {exc}"[:500]
        run.status = MenuOpportunityRun.Status.FAILED
    run.finished_at = timezone.now()
    run.save()
    return run
