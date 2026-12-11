from django import template

from apps.workspace.feedback import current_votes
from apps.workspace.services import primary_restaurant

register = template.Library()


@register.inclusion_tag("workspace/_thumbs.html", takes_context=True)
def thumbs(context, tool, area, subject, ref=""):
    """Small thumbs up/down for one thing a tool produced. Shows the owner's earlier vote; saved by static/site/js/thumbs.js."""
    request = context.get("request")
    vote, show = "", False
    if request is not None and request.user.is_authenticated and not context.get("no_thumbs"):
        show = True
        cache = request.__dict__.setdefault("_thumb_votes", {})
        if tool not in cache:
            restaurant = primary_restaurant(request.user)
            cache[tool] = current_votes(restaurant.organization, tool) if restaurant else {}
        vote = cache[tool].get(" ".join(str(subject).split())[:200], "")
    return {"tool": tool, "area": area, "subject": subject, "ref": ref, "vote": vote, "show": show}
