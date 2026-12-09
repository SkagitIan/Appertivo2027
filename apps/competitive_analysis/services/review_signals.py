"""Stage 1 of review analysis: extract per-review signals with a strict schema.

The model only extracts mentions. Every count and rate is calculated later in code
from the validated ReviewSignal rows saved here.
"""
import hashlib
import json
import re

from django.conf import settings
from django.db import transaction

from apps.competitive_analysis.models import ReviewExtraction, ReviewSignal
from apps.competitive_analysis.services.costs import reserve_ai_budget
from apps.competitive_analysis.services.prompts import PROMPT_VERSIONS, REVIEW_SIGNALS_SYSTEM

SCHEMA_VERSION = "1.0"
PROMPT_VERSION = PROMPT_VERSIONS["review_signals"]
MAX_REVIEW_CHARS = 3000
MAX_MENU_NAMES = 400


class ReviewExtractionError(ValueError):
    """The model response failed structural validation; nothing is saved for the batch."""


def _enum(choices):
    return [value for value, _ in choices.choices]


def _string_or_null():
    return {"type": ["string", "null"]}


SIGNAL_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "topic": {"type": "string", "enum": _enum(ReviewSignal.Topic)},
        "target": {"type": "string"},
        "normalized_target": _string_or_null(),
        "sentiment": {"type": "string", "enum": _enum(ReviewSignal.Sentiment)},
        "stance": {"type": "string", "enum": _enum(ReviewSignal.Stance)},
        "occasion": {"type": "string", "enum": _enum(ReviewSignal.Occasion)},
        "evidence": {"type": "string"},
    },
    "required": ["topic", "target", "normalized_target", "sentiment", "stance", "occasion", "evidence"],
}

REVIEW_SIGNALS_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "reviews": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "schema_version": {"type": "string", "enum": [SCHEMA_VERSION]},
                    "restaurant_id": {"type": "string"},
                    "review_id": {"type": "string"},
                    "review_date": _string_or_null(),
                    "rating": {"type": ["number", "null"]},
                    "signals": {"type": "array", "items": SIGNAL_SCHEMA},
                },
                "required": ["schema_version", "restaurant_id", "review_id", "review_date", "rating", "signals"],
            },
        }
    },
    "required": ["reviews"],
}


def _fold(text):
    """Whitespace- and quote-insensitive form used to check that evidence is verbatim."""
    text = str(text or "").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", text).strip().casefold()


def _menu_lookup(menu_names):
    lookup = {}
    for name in menu_names:
        key = _fold(name)
        if key:
            lookup.setdefault(key, str(name).strip())
    return lookup


def input_hash(review, menu_names):
    digest = hashlib.sha256()
    digest.update(f"{PROMPT_VERSION}|{SCHEMA_VERSION}|".encode())
    digest.update((review.text or "").strip().encode())
    digest.update("|".join(sorted(_menu_lookup(menu_names).values())).encode())
    return digest.hexdigest()


def validate_batch(payload, reviews, restaurant_id, menu_names):
    """Return ({review_pk: [signal dicts]}, dropped_by_review_pk) or raise ReviewExtractionError.

    Structural problems reject the whole batch. A signal whose evidence is not a
    verbatim quote of its review is dropped, never repaired.
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("reviews"), list):
        raise ReviewExtractionError("Response is missing the reviews array.")
    by_id = {str(review.pk): review for review in reviews}
    menu = _menu_lookup(menu_names)
    seen = {}
    for record in payload["reviews"]:
        if not isinstance(record, dict):
            raise ReviewExtractionError("A review record is not an object.")
        review_id = record.get("review_id")
        if review_id not in by_id:
            raise ReviewExtractionError(f"Response contains an unknown review_id: {str(review_id)[:40]}.")
        if review_id in seen:
            raise ReviewExtractionError(f"Response contains review_id {review_id} more than once.")
        if record.get("schema_version") != SCHEMA_VERSION:
            raise ReviewExtractionError("Unexpected schema_version.")
        if record.get("restaurant_id") != str(restaurant_id):
            raise ReviewExtractionError("restaurant_id does not match the batch.")
        if not isinstance(record.get("signals"), list):
            raise ReviewExtractionError("signals must be an array.")
        seen[review_id] = record
    missing = set(by_id) - set(seen)
    if missing:
        raise ReviewExtractionError(f"Response is missing {len(missing)} of {len(by_id)} reviews.")
    clean, dropped = {}, {}
    for review_id, record in seen.items():
        review = by_id[review_id]
        text = _fold(review.text)
        kept, drop_count = [], 0
        for signal in record["signals"]:
            if not isinstance(signal, dict):
                raise ReviewExtractionError("A signal is not an object.")
            for field, choices in (("topic", ReviewSignal.Topic), ("sentiment", ReviewSignal.Sentiment), ("stance", ReviewSignal.Stance), ("occasion", ReviewSignal.Occasion)):
                if signal.get(field) not in _enum(choices):
                    raise ReviewExtractionError(f"Invalid {field} value: {str(signal.get(field))[:40]}.")
            evidence = str(signal.get("evidence") or "").strip()
            if not evidence or _fold(evidence) not in text:
                drop_count += 1
                continue
            normalized = signal.get("normalized_target")
            normalized = menu.get(_fold(normalized)) if normalized else None
            kept.append({
                "topic": signal["topic"], "target": str(signal.get("target") or "")[:240],
                "normalized_target": (normalized or "")[:240], "sentiment": signal["sentiment"],
                "stance": signal["stance"], "occasion": signal["occasion"], "evidence": evidence,
            })
        clean[review.pk], dropped[review.pk] = kept, drop_count
    return clean, dropped


def _save(run, review, digest, signals, dropped):
    with transaction.atomic():
        ReviewSignal.objects.filter(run=run, review=review).delete()
        ReviewSignal.objects.bulk_create([ReviewSignal(run=run, review=review, **signal) for signal in signals])
        ReviewExtraction.objects.update_or_create(
            run=run, review=review,
            defaults={"schema_version": SCHEMA_VERSION, "prompt_version": PROMPT_VERSION, "input_hash": digest,
                      "signal_count": len(signals), "dropped_signal_count": dropped},
        )


_SIGNAL_FIELDS = ("topic", "target", "normalized_target", "sentiment", "stance", "occasion", "evidence")


def _reuse_prior_extraction(run, review, digest):
    """Copy a same-input extraction from an earlier run so identical reviews are never sent twice."""
    prior = ReviewExtraction.objects.filter(review=review, input_hash=digest).exclude(run=run).order_by("-created_at").first()
    if not prior:
        return False
    signals = list(ReviewSignal.objects.filter(run=prior.run, review=review).values(*_SIGNAL_FIELDS))
    _save(run, review, digest, signals, prior.dropped_signal_count)
    return True


def _prompt(restaurant, batch, menu_names):
    items = [{"review_id": str(review.pk), "review_date": review.published_at.date().isoformat() if review.published_at else None,
              "rating": float(review.rating) if review.rating is not None else None,
              "text": review.text.strip()[:MAX_REVIEW_CHARS]} for review in batch]
    return json.dumps({"restaurant_id": str(restaurant.pk), "schema_version": SCHEMA_VERSION,
                       "menu_items": sorted(set(menu_names))[:MAX_MENU_NAMES], "reviews": items}, ensure_ascii=False)


def _gateway_extractor(run, restaurant):
    def call(prompt):
        from apps.ai_engine.services.gateway import AIGateway
        reserve_ai_budget(run.research_job, prompt)
        result = AIGateway().generate(
            prompt, task_category="structured", system_instruction=REVIEW_SIGNALS_SYSTEM,
            response_schema=REVIEW_SIGNALS_SCHEMA, provider=run.configuration.get("review_provider", "openai"),
            restaurant=restaurant, max_output_tokens=settings.REVIEW_EXTRACTION_MAX_OUTPUT_TOKENS,
        )
        output = result.get("structured_output")
        if not isinstance(output, dict):
            raise ReviewExtractionError("Provider returned no valid JSON (the response may have been cut off).")
        return output
    return call


def extract_for_reviews(run, restaurant, reviews, menu_names, *, extractor=None, batch_size=None):
    """Extract and save signals for text-bearing reviews. Returns counts.

    Reviews already extracted in this run (same input) are skipped, and identical
    inputs from earlier runs are copied, so reruns resume without new AI calls.
    extractor is injectable: a callable taking the prompt string and returning the parsed response.
    """
    batch_size = max(1, min(int(batch_size or settings.REVIEW_EXTRACTION_BATCH_SIZE), 50))
    menu_names = [name for name in menu_names if str(name).strip()]
    totals = {"requested": 0, "reused": 0, "extracted": 0, "signals": 0, "dropped_signals": 0}
    pending = []
    for review in reviews:
        if not review.text.strip():
            continue
        digest = input_hash(review, menu_names)
        if ReviewExtraction.objects.filter(run=run, review=review, input_hash=digest).exists() or _reuse_prior_extraction(run, review, digest):
            totals["reused"] += 1
            continue
        pending.append((review, digest))
    if not pending:
        return totals
    call = extractor or _gateway_extractor(run, restaurant)
    for start in range(0, len(pending), batch_size):
        chunk = pending[start:start + batch_size]
        batch = [review for review, _ in chunk]
        payload = call(_prompt(restaurant, batch, menu_names))
        clean, dropped = validate_batch(payload, batch, restaurant.pk, menu_names)
        for review, digest in chunk:
            _save(run, review, digest, clean[review.pk], dropped[review.pk])
            totals["signals"] += len(clean[review.pk])
            totals["dropped_signals"] += dropped[review.pk]
        totals["requested"] += 1
        totals["extracted"] += len(batch)
    return totals
