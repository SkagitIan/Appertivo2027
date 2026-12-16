"""Small, review-first social content packs for staff."""

import json

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.ai_engine.services.gateway import AIGateway

from .models import SocialContent


PLATFORMS = (
    ("facebook", "Facebook", 5000),
    ("instagram", "Instagram", 2200),
    ("twitter", "X / Twitter", 280),
)


def _setting(name, default=None):
    return settings.SOCIAL_CONTENT.get(name, default)


def requests_today():
    start = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    return SocialContent.objects.filter(created_at__gte=start).count()


def remaining_today():
    return max(0, _setting("MAX_PER_DAY", 10) - requests_today())


def _schema():
    channel = {
        "type": "object",
        "properties": {
            "text": {"type": "string"},
            "hashtags": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["text", "hashtags"],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {
            "facebook": channel,
            "instagram": channel,
            "twitter": channel,
            "image_prompt": {"type": "string"},
        },
        "required": ["facebook", "instagram", "twitter", "image_prompt"],
        "additionalProperties": False,
    }


def _prompt(record):
    destination = record.destination_url or settings.SITE_URL
    return f"""Create a social media post pack for Appertivo / PriceGap.

PRODUCT FACTS YOU MAY USE:
- PriceGap helps independent restaurant owners compare menu prices with nearby restaurants and notice changes over time.
- Appertivo is the company behind PriceGap.
- Product link: {destination}

STAFF BRIEF:
{record.brief}

AUDIENCE: {record.audience or 'independent restaurant owners'}
TONE: {record.tone}
CALL TO ACTION: {record.call_to_action or 'See how PriceGap works.'}

Write three distinct but consistent posts:
- Facebook: conversational and useful, up to 5,000 characters.
- Instagram: vivid and skimmable, with a strong first line, up to 2,200 characters.
- X / Twitter: one crisp idea, up to 280 characters including hashtags.

Use the product link where it helps. Return 2 to 4 relevant hashtags per channel, with # included. Do not invent customer results, statistics, testimonials, prices, urgency, guarantees, or features not listed above. Do not claim that a post will increase revenue. Do not put text, logos, or fake UI inside the image. The image prompt should describe one appealing, brand-safe, crop-safe visual for a square, portrait, or landscape crop, with the subject centered and clear.
"""


def _clean_hashtags(values, limit):
    tags = []
    for raw in values or []:
        tag = str(raw).strip().replace(" ", "")
        if not tag:
            continue
        if not tag.startswith("#"):
            tag = "#" + tag
        if tag not in tags:
            tags.append(tag[:40])
    return tags[:limit]


def clean_channels(payload):
    if not isinstance(payload, dict):
        raise ValueError("The response was not a social post pack.")
    cleaned = {}
    for key, label, limit in PLATFORMS:
        item = payload.get(key) or {}
        text = str(item.get("text", "")).strip()
        hashtags = _clean_hashtags(item.get("hashtags"), 4 if key != "twitter" else 2)
        if not text:
            raise ValueError(f"The {label} draft was empty.")
        copy = (text + ("\n\n" + " ".join(hashtags) if hashtags else "")).strip()
        if len(copy) > limit:
            raise ValueError(f"The {label} draft is over its {limit}-character limit.")
        cleaned[key] = {"text": text, "hashtags": hashtags, "copy": copy, "length": len(copy)}
    image_prompt = str(payload.get("image_prompt", "")).strip()[:1800]
    if not image_prompt:
        raise ValueError("The image prompt was empty.")
    cleaned["image_prompt"] = image_prompt
    return cleaned


def create_request(*, brief, audience="", tone="warm and direct", call_to_action="", destination_url="", user=None):
    brief = (brief or "").strip()[:1800]
    if not brief:
        raise ValueError("Tell the creator what you want to promote.")
    if requests_today() >= _setting("MAX_PER_DAY", 10):
        raise ValueError(f"The daily limit of {_setting('MAX_PER_DAY', 10)} content packs is used up.")
    return SocialContent.objects.create(
        created_by=user,
        brief=brief,
        audience=(audience or "").strip()[:200],
        tone=(tone or "warm and direct").strip()[:40],
        call_to_action=(call_to_action or "").strip()[:240],
        destination_url=(destination_url or "").strip()[:500],
    )


def start(record):
    if _setting("DISPATCH", "queue") == "inline":
        return execute(record.pk)

    def defer():
        from .tasks import generate_social_content

        generate_social_content.defer(content_id=record.pk)

    transaction.on_commit(defer)
    return record


def execute(content_id, *, gateway=None):
    record = SocialContent.objects.get(pk=content_id)
    if record.status == SocialContent.Status.COMPLETE:
        return record
    record.status, record.error, record.ai_calls = SocialContent.Status.RUNNING, "", 1
    record.save(update_fields=["status", "error", "ai_calls"])
    try:
        result = (gateway or AIGateway()).generate(
            _prompt(record),
            task_category="structured",
            response_schema=_schema(),
            system_instruction=(
                "You are a careful social editor. Make the writing compelling, useful, and specific, "
                "but use only the supplied product facts and staff brief."
            ),
            max_output_tokens=_setting("MAX_OUTPUT_TOKENS", 2400),
            user=record.created_by,
        )
        payload = result.get("structured_output")
        if payload is None:
            payload = json.loads(result.get("text") or "{}")
        cleaned = clean_channels(payload)
        record.channels = {key: cleaned[key] for key, _, _ in PLATFORMS}
        record.image_prompt = cleaned["image_prompt"]
        record.usage = {"copy": {"provider": result.get("provider"), "model": result.get("model"), "request_id": result.get("request_id"), "estimated_cost_usd": result.get("estimated_cost_usd"), **(result.get("usage") or {})}}
        record.status = SocialContent.Status.COMPLETE
        if _setting("IMAGES", True):
            record.image_status = "pending"
    except Exception as error:
        record.status = SocialContent.Status.FAILED
        record.error = f"{type(error).__name__}: {error}"[:500]
    record.finished_at = timezone.now()
    record.save(update_fields=["status", "channels", "image_prompt", "image_status", "usage", "error", "finished_at"])
    if record.image_status == "pending":
        start_image(record)
    return record


def start_image(record):
    if _setting("DISPATCH", "queue") == "inline":
        return make_image(record.pk)

    def defer():
        from .tasks import generate_social_image

        generate_social_image.defer(content_id=record.pk)

    transaction.on_commit(defer)
    return record


def make_image(content_id, *, gateway=None):
    record = SocialContent.objects.get(pk=content_id)
    if record.image_status != "pending" or not record.image_prompt:
        return record
    record.image_status = "generating"
    record.save(update_fields=["image_status"])
    try:
        result = (gateway or AIGateway()).generate_image(
            record.image_prompt,
            model=_setting("IMAGE_MODEL", "gpt-image-2"),
            size=_setting("IMAGE_SIZE", "1536x1024"),
            quality=_setting("IMAGE_QUALITY", "medium"),
            user=record.created_by,
            task_category="social_image",
        )
        if not result.get("bytes"):
            raise ValueError("No image data returned.")
        record.image = bytes(result["bytes"])
        record.image_content_type = result.get("content_type", "image/jpeg")[:40]
        record.image_status = "ready"
    except Exception as error:
        record.image_status = "failed"
        record.error = (record.error + f" Image failed ({type(error).__name__}: {error}).").strip()[:500]
    record.save(update_fields=["image", "image_content_type", "image_status", "error"])
    return record
