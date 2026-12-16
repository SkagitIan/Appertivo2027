"""Build a prospect: the comparison of one restaurant's own menu against the nearby menus we already store (free, code only, no provider calls),
the hook for the email, and the draft text. Nothing here sends or publishes anything."""
import re
import secrets
from urllib.parse import urlparse

from django.conf import settings
from django.utils import timezone
from django.utils.text import slugify

from apps.market_data.models import ExtractedMenu, Venue, WebPage
from apps.market_data.services.competitors import distance_meters
from apps.menu_analysis import api as menu_api

from .models import DoNotContact, Prospect

# Places that do not sell comparable plated dishes. Cuisines are fine: a pizza place is compared with other pizza places.
SKIP_TYPES = {"fast_food_restaurant", "cafe", "coffee_shop", "bakery", "ice_cream_shop", "night_club", "donut_shop", "juice_shop", "dessert_shop", "catering_service", "meal_takeaway"}
CLOSED = {"CLOSED_PERMANENTLY", "CLOSED_TEMPORARILY"}
MILE = 1609.34


def _setting(name):
    return settings.PROSPECTS[name]


def eligible(venue):
    """Worth drafting: operating, has a website, not a quick-service type, has a usable menu, is not a customer's restaurant."""
    return bool(venue.website and venue.business_status not in CLOSED and venue.primary_type not in SKIP_TYPES and not venue.restaurants.exists()
                and ExtractedMenu.current_for(venue, usable_only=True) is not None)


def nearby_venues(subject):
    """Operating places within the radius that have a usable menu, nearest first."""
    if subject.latitude is None:
        return []
    with_menu = set(ExtractedMenu.objects.filter(status__in=[ExtractedMenu.Status.COMPLETE, ExtractedMenu.Status.PARTIAL]).values_list("venue_id", flat=True))
    found = []
    for venue in Venue.objects.filter(pk__in=with_menu).exclude(pk=subject.pk).exclude(latitude=None):
        if venue.business_status in CLOSED or venue.primary_type in SKIP_TYPES:
            continue
        meters = distance_meters(subject.latitude, subject.longitude, venue.latitude, venue.longitude)
        if meters is not None and meters <= _setting("RADIUS_KM") * 1000:
            found.append((meters, venue))
    found.sort(key=lambda pair: pair[0])
    return [v for _, v in found[: _setting("MAX_NEARBY")]]


JUNK_DOMAINS = ("sentry", "wixpress", "squarespace", "godaddy", "wordpress", "yourdomain", "cloudflare")
PLACEHOLDER_DOMAINS = {"example.com", "example.org", "domain.com", "email.com", "yourdomain.com", "mysite.com"}
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
PREFERRED = ("owner", "manager", "info", "hello", "contact", "reservations", "events", "catering", "dine")


def find_email(venue):
    """An address the restaurant published on its own website (pages we already stored). Returns (email, page url) or ("", "")."""
    host = (urlparse(venue.website).hostname or "").lower().removeprefix("www.")
    best = None
    for page in WebPage.objects.filter(venue=venue).order_by("-fetched_at")[:30]:
        found = set(EMAIL.findall(page.markdown or ""))
        for link in page.links or []:
            url = link if isinstance(link, str) else (link.get("url") or link.get("href") or "")
            if url.lower().startswith("mailto:"):
                found.update(EMAIL.findall(url[7:]))
        for address in found:
            address = address.lower().rstrip(".")
            domain = address.split("@", 1)[1]
            if domain in PLACEHOLDER_DOMAINS or any(j in domain for j in JUNK_DOMAINS) or address.endswith((".png", ".jpg", ".gif", ".webp")) or DoNotContact.objects.filter(email=address).exists():
                continue
            local = address.split("@", 1)[0]
            score = (domain.endswith(host) if host else False, -next((i for i, p in enumerate(PREFERRED) if local.startswith(p)), len(PREFERRED)))
            if best is None or score > best[0]:
                best = (score, address, page.url)
    return (best[1], best[2]) if best else ("", "")


def tidy(name):
    name = re.sub(r"\s+", " ", name or "").strip()
    return name.title() if name.isupper() else name


def money(value):
    text = f"{float(value):.2f}"
    return "$" + (text[:-3] if text.endswith(".00") else text)


def _row(dish, subject, venues_by_name):
    """One compared dish, kept small and anonymous: prices and distances of the nearby places, never their names."""
    peers = []
    seen = set()
    for match in dish["matches"]:
        venue = venues_by_name.get(match["venue"])
        if match["price"] is None or match["venue"] in seen:
            continue
        seen.add(match["venue"])
        meters = distance_meters(subject.latitude, subject.longitude, venue.latitude, venue.longitude) if venue is not None else None
        peers.append({"price": float(match["price"]), "miles": round(meters / MILE, 1) if meters is not None else None, "similar": match["strength"] != "exact"})
    peers.sort(key=lambda p: (p["miles"] is None, p["miles"] or 0))
    gap = float(dish["price"] - dish["median"])
    return {"name": tidy(dish["name"]), "price": float(dish["price"]), "median": float(dish["median"]), "low": float(dish["low"]), "high": float(dish["high"]),
            "position": dish["position"], "gap": round(gap, 2), "gap_pct": round(abs(gap) / float(dish["median"]) * 100, 1) if dish["median"] else 0.0,
            "peer_count": dish["peers_with_match"], "peers": peers[:6], "basis": dish.get("basis", "similar")}


def comparison(venue):
    """(rows, nearby count) for a venue, from stored menus only."""
    competitors = nearby_venues(venue)
    if len(competitors) < _setting("MIN_PEERS"):
        return [], len(competitors)
    menu_api.ensure_matched([venue, *competitors])
    result = menu_api.dish_price_check(venue, competitors)
    by_name = {v.name: v for v in competitors}
    rows = [_row(d, venue, by_name) for d in result["dishes"] if d["status"] == "compared" and d["peers_with_match"] >= _setting("MIN_PEERS")]
    return rows, len(competitors)


def hook_rows(rows):
    """Dishes safe to build a subject line on: a real dollar gap, not so big it is probably a bad match."""
    return sorted([r for r in rows if abs(r["gap"]) >= _setting("MIN_GAP_DOLLARS") and _setting("MIN_GAP_PCT") <= r["gap_pct"] <= _setting("MAX_GAP_PCT")], key=lambda r: -abs(r["gap"]))


def _unique_slug(venue):
    base = slugify(venue.name)[:40] or "restaurant"
    while True:
        slug = f"{base}-{secrets.token_hex(3)}"
        if not Prospect.objects.filter(slug=slug).exists():
            return slug


def build(venue, *, force=False):
    """Create or refresh the prospect for a venue. Prospects already approved, sent, signed up or blocked are left alone unless `force`.
    Returns the Prospect, or None when the venue has nothing to compare."""
    menu = ExtractedMenu.current_for(venue, usable_only=True)
    if menu is None:
        return None
    prospect = Prospect.objects.filter(venue=venue).first()
    if prospect and prospect.status not in (Prospect.Status.DRAFT, Prospect.Status.NO_HOOK) and not force:
        return prospect
    rows, nearby = comparison(venue)
    if prospect is None:
        prospect = Prospect(venue=venue, slug=_unique_slug(venue))
    counts = {"below": sum(1 for r in rows if r["position"] == "below"), "in_line": sum(1 for r in rows if r["position"] == "in_line"), "above": sum(1 for r in rows if r["position"] == "above")}
    prospect.findings = {"dishes": rows, "nearby": nearby, "counts": counts, "menu_read_at": menu.extracted_at.isoformat()}
    prospect.menu_id, prospect.built_at = menu.pk, timezone.now()
    if not prospect.email:
        prospect.email, prospect.email_source = find_email(venue)
    hooks = hook_rows(rows)
    if not hooks:
        prospect.status = Prospect.Status.NO_HOOK
        prospect.note = f"Only {nearby} nearby menus." if nearby < _setting("MIN_PEERS") else "No dish with a solid gap against 3 or more nearby places."
        prospect.selected, prospect.hook, prospect.subject, prospect.body = [], "", "", ""
    else:
        prospect.status = Prospect.Status.DRAFT
        prospect.note = ""
        prospect.hook = hooks[0]["name"]
        ranked = hooks + [r for r in sorted(rows, key=lambda r: -abs(r["gap"])) if r not in hooks]
        prospect.selected = [r["name"] for r in ranked[: _setting("PREVIEW_DISHES")]]
        prospect.subject, prospect.body = compose(prospect)
    prospect.save()
    return prospect


def public_url(prospect):
    return f"{settings.SITE_URL.rstrip('/')}/p/{prospect.slug}/"


def selected_rows(prospect):
    by_name = {r["name"]: r for r in prospect.findings.get("dishes", [])}
    return [by_name[n] for n in prospect.selected if n in by_name]


def _phrase(row):
    return f"{money(abs(round(row['gap'])))} {'below' if row['gap'] < 0 else 'above'}"


def compose(prospect):
    """(subject, body) from the dishes staff have selected. Every number comes from the stored comparison, so the text is always true to the page."""
    rows = selected_rows(prospect)
    if not rows:
        return "", ""
    hook = next((r for r in rows if r["name"] == prospect.hook), rows[0])
    lead = [hook] + [r for r in rows if r is not hook]
    subject = f"Your {hook['name']} is {_phrase(hook)} the median of {hook['peer_count']} nearby places"
    bullets = "\n".join(f"- {r['name']}: you charge {money(r['price'])}. The median of {r['peer_count']} nearby places is {money(r['median'])} ({_phrase(r)})." for r in lead[:3])
    sender = _setting("SENDER_NAME")
    body = (f"Hi,\n\nI'm {sender}. I built PriceGap, which lines up each dish on a menu against the same dish at nearby restaurants.\n\n"
            f"I ran it on {prospect.venue.name} using the menu on your website. A few things stood out:\n\n{bullets}\n\n"
            f"I put your top {len(rows)} on a page, no signup needed:\n{public_url(prospect)}\n\n"
            f"The full list is $39 for 30 days, or $29 a month if you want it watched every week. No contract.\n\n{sender}\nAppertivo")
    return subject[:200], body
