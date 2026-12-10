"""Builds the data pack: everything stored about the subject and its competitors, as plain text with stable row ids.

Reads stored data only (no provider calls). Menu and regional data come through apps.menu_analysis.api. Drinks are left out.
"""
import hashlib
import re

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from apps.market_data.models import VenueReview
from apps.menu_analysis import api as menu_api

NUMBER = re.compile(r"(?<![\w.])\d+(?:,\d{3})*(?:\.\d+)?(?:(?=\W|$)|(?=(?:oz|lbs?|pcs?|ml|g)\b))")  # "14oz" counts; the 13 in "13moons" does not
CHARS_PER_TOKEN = 4  # rough estimate only; the provider's own count is saved after a call


def approx_tokens(text):
    return len(text) // CHARS_PER_TOKEN


def venue_label(venue):
    return f"V{venue.pk}"


def row_numbers(text):
    """Every number printed on a row (price, stars, rating, counts, sizes in the name or text): a finding may repeat these."""
    return {float(n.replace(",", "")) for n in NUMBER.findall(text)}


def _clean(text, limit=None):
    text = " ".join(str(text or "").split())
    return text if not limit or len(text) <= limit else text[:limit].rstrip() + "…"


def _overview(subject, competitors):
    lines = ["Venues. Role | id | name | Google rating (count) | Google price level | type | city"]
    for role, venue in [("SUBJECT", subject)] + [("competitor", v) for v in competitors]:
        p = venue.places_normalized or {}
        rating = f"{p.get('rating')} ({p.get('user_rating_count')})" if p.get("rating") else "unknown"
        level = str(p.get("price_level") or "unknown").replace("PRICE_LEVEL_", "").lower()
        lines.append(f"{role} | {venue_label(venue)} | {venue.name} | {rating} | {level} | {venue.primary_type or 'unknown'} | {venue.city or 'unknown'}")
    return "\n".join(lines)


def _menus(subject, competitors):
    lines, ids, with_menu = ["Food menus (drinks left out). id | venue | section | item | price | ingredients | description"], {}, 0
    for venue in [subject, *competitors]:
        items = menu_api.food_items(venue)
        if items is None:
            lines.append(f"{venue_label(venue)} {venue.name}: NO MENU FOUND")
            continue
        with_menu += 1
        priced = sum(1 for i in items if i["price"])
        lines.append(f"{venue_label(venue)} {venue.name}: {len(items)} food items, {priced} with a published price")
        for i in items:
            row_id = f"I{i['id']}"
            line = f"{row_id} | {venue_label(venue)} | {_clean(i['section'], 40) or '-'} | {_clean(i['name'], 120)} | {i['price'] or 'no price'} | {', '.join(i['ingredients']) or '-'} | {_clean(i['description'], 240) or '-'}"
            ids[row_id] = {"venue": venue.pk, "numbers": row_numbers(line)}
            lines.append(line)
    return "\n".join(lines), ids, with_menu


def _reviews(subject, competitors):
    lines, ids, limit = ["Reviews with text (all stored, unexpired). id | venue | stars | date | text"], {}, settings.MARKET_SYNTHESIS["REVIEW_MAX_CHARS"]
    now = timezone.now()
    for venue in [subject, *competitors]:
        rows = (VenueReview.objects.filter(venue=venue).exclude(text="").filter(Q(content_expires_at__isnull=True) | Q(content_expires_at__gt=now))
                .order_by("published_at", "pk"))
        lines.append(f"{venue_label(venue)} {venue.name}: {len(rows)} reviews with text")
        for review in rows:
            row_id = f"R{review.pk}"
            stars = f"{review.rating:g}" if review.rating is not None else "?"
            line = f"{row_id} | {venue_label(venue)} | {stars} | {review.published_at.date().isoformat() if review.published_at else '?'} | {_clean(review.text, limit)}"
            ids[row_id] = {"venue": venue.pk, "numbers": row_numbers(line)}
            lines.append(line)
    return "\n".join(lines), ids


def _regional(subject):
    terms = menu_api.local_term_groups(subject)
    if not terms:
        return "Regional profile: none stored for this town.", {}
    lines, ids = ["Regional profile (basis: sourced = backed by a source; inferred = a guess). id | section | basis | title | local terms | months"], {}
    for n, t in enumerate(terms, start=1):
        line = f"G{n} | {t['section']} | {t['basis']} | {_clean(t['title'], 120)} | {', '.join(t['terms'])} | {', '.join(map(str, t['months'])) or '-'}"
        ids[f"G{n}"] = {"venue": None, "numbers": row_numbers(line)}
        lines.append(line)
    return "\n".join(lines), ids


NUMBER_KEYS = ("subject_items", "subject_share", "competitor_median_share", "competitors_with", "competitors_compared",
               "subject_median_price", "competitor_median_price", "venues_with_price", "price_position")


def _numbers(subject, competitors):
    """Code-calculated numbers, one id per row (N1...). The model may quote these but never calculate its own."""
    market = menu_api.menu_market_numbers(subject, competitors)
    rows = []

    def add(label, **values):
        rows.append((f"N{len(rows) + 1}", label, values))

    cov = market.get("price_coverage") or {}
    add("price coverage", subject_priced_items=cov.get("subject_priced_items"), subject_items=cov.get("subject_items"),
        competitors_with_prices=cov.get("competitors_with_prices"), competitors_total=cov.get("competitors_total"),
        competitors_without_prices=", ".join(cov.get("competitors_without_prices") or []) or "none")
    overall = market.get("overall_price") or {}
    add("overall food menu price (starting prices, main-course items only: starters, sides, desserts and kids items left out)", subject_median=overall.get("subject_median"), competitor_median=overall.get("competitor_median"))
    tier = market.get("price_tier") or {}
    if tier.get("available"):
        add("Google price level (1-4)", subject_level=tier["subject_level"], competitor_median_level=tier["competitor_median_level"], competitors_with_level=tier["competitors_with_tier"])
    for kind in ("categories", "proteins"):
        for r in market.get(kind, []):
            if r.get("subject_median_price") or r.get("competitor_median_price"):
                add(f"{kind[:-1]} price: {r['name']}", **{k: r[k] for k in NUMBER_KEYS if k in r and r[k] is not None})
    ingredients = sorted(market.get("ingredients", []), key=lambda r: -abs((r.get("subject_share") or 0) - (r.get("competitor_median_share") or 0)))
    for r in ingredients[:settings.MARKET_SYNTHESIS["MAX_INGREDIENT_ROWS"]]:
        add(f"ingredient share of food items: {r['name']}", **{k: r[k] for k in NUMBER_KEYS if k in r and r[k] is not None})
    regional = menu_api.regional_fit(subject, competitors)
    if regional.get("available"):
        add("local share of dishes", **{k: v for k, v in regional["identity"].items() if isinstance(v, (int, float, str)) and k != "partly_inferred"})
    def show(key, value):
        return f"{key}={value * 100:.1f}%" if key.endswith("_share") and isinstance(value, (int, float)) else f"{key}={value}"

    lines = ["Code-calculated numbers. id | what | values (shares are percentages of food items; prices are starting prices)"]
    rendered = [f"{rid} | {label} | " + ", ".join(show(k, v) for k, v in values.items()) for rid, label, values in rows]
    return "\n".join(lines + rendered), {rid: {"venue": None, "numbers": row_numbers(text)} for (rid, _, _), text in zip(rows, rendered)}


def build_pack(subject, competitors):
    """Return {text, sections, index, hash}. `index` maps every row id to its venue and the numbers printed on the row."""
    competitors = [v for v in competitors if v.pk != subject.pk]
    overview = _overview(subject, competitors)
    menus, menu_ids, with_menu = _menus(subject, competitors)
    reviews, review_ids = _reviews(subject, competitors)
    regional, regional_ids = _regional(subject)
    numbers, number_ids = _numbers(subject, competitors)
    limits = ("Data limits: venues listed as NO MENU FOUND have no menu to compare; menu prices are often not published (normal, especially for finer dining); "
              f"{with_menu} of {len(competitors) + 1} venues have a menu; review text is as stored and may be a partial set for busy venues.")
    parts = {"1 venues": overview, "2 menus": menus, "3 reviews": reviews, "4 regional profile": regional, "5 numbers": numbers, "6 data limits": limits}
    text = "\n\n".join(f"=== {name.upper()} ===\n{body}" for name, body in parts.items())
    overview_lines = overview.splitlines()[1:]
    index = {venue_label(v): {"venue": v.pk, "numbers": row_numbers(overview_lines[n])} for n, v in enumerate([subject, *competitors])}
    index.update(menu_ids)
    index.update(review_ids)
    index.update(number_ids)
    index.update(regional_ids)
    sections = {name: {"chars": len(body), "approx_tokens": approx_tokens(body), "rows": body.count("\n")} for name, body in parts.items()}
    return {"text": text, "sections": sections, "index": index, "numbers_text": numbers,
            "hash": hashlib.sha256(text.encode()).hexdigest()}
