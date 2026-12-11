"""Specials shown on the public product page: recent photos and dishes with no restaurant named.

Only finished specials with a ready photo that the owner has not deleted. A special is skipped when the restaurant's own name
appears in its text, and repeated names are shown once."""
from .models import SpecialRequest

LIMIT = 12


def _leaks(request, idea):
    name = (request.restaurant.name or "").strip().lower()
    text = f"{idea.get('name', '')} {idea.get('description', '')}".lower()
    return bool(name) and name in text


def eligible(request):
    return (request.status == "complete" and request.image_status == "ready" and not request.dismissed
            and bool(request.ideas) and not _leaks(request, request.ideas[0]))


def recent(limit=LIMIT):
    seen, out = set(), []
    qs = SpecialRequest.objects.defer("image").select_related("restaurant").filter(status="complete", image_status="ready", dismissed=False).order_by("-created_at")
    for req in qs[:limit * 5]:
        if not eligible(req):
            continue
        idea = req.ideas[0]
        key = idea["name"].strip().lower()
        if key in seen:
            continue
        seen.add(key)
        out.append({"id": req.pk, "name": idea["name"], "description": idea.get("description", ""), "price": idea.get("price", ""), "when": req.created_at})
        if len(out) >= limit:
            break
    return out
