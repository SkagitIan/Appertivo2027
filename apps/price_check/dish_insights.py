"""What the "Price a new dish" page shows around the prices: how common the dish is nearby, how each rival prints it, what guests wrote about
it, where it would fall among the owner's own main dishes, and the list of earlier searches. Stored data only: no provider calls."""
import re

from django.db.models import Q
from django.utils import timezone

from apps.market_data.models import Venue, VenueReview
from apps.menu_analysis import api as menus
from apps.price_check import dish_find, services
from apps.price_check.models import DishQuery

HISTORY_LIMIT = 12
PLATE_LIMIT = 3
QUOTE_LIMIT = 3
LADDER_EACH_SIDE = 3
COURSES = (("desserts", ("dessert", "sweet")), ("starters", ("starter", "appetizer", "small plate", "shareable")), ("sides", ("side",)), ("kids dishes", ("kid",)))
QUOTE_CHARS = 220
GROUPS = (("exact", "Same dish"), ("similar", "Similar"), ("related", "Related style"))


def _course(section):
    section = (section or "").lower()
    return next((name for name, words in COURSES if any(word in section for word in words)), "mains")


def _own_course(restaurant, places):
    """(course, the owner's priced dishes of that course, cheapest first). The course is the one most matched rival dishes are listed under,
    so a dessert is set among desserts, never among entrees."""
    if not places:
        return "mains", []
    courses = [_course(p["section"]) for p in places]
    course = max(courses, key=courses.count)
    items = menus.menu_items(restaurant.venue) or []
    priced = [{"name": i["name"], "price": float(i["price"])} for i in items if _course(i["section"]) == course and i["price"] and float(i["price"]) > 0]
    return course, sorted(priced, key=lambda i: i["price"])


def _already_listed(restaurant, text):
    wanted = menus.normalize_name(text)
    for item in menus.menu_items(restaurant.venue) or []:
        if menus.normalize_name(item["name"]) == wanted:
            return item
    return None


def _plate(places, text):
    """Ingredients that at least half of the matched dishes (and at least two) mention, leaving out what the dish name already says."""
    find = menus.ingredient_finder()
    said = set(find(text))
    counts = {}
    for p in places:
        for name in set(find(f"{p['dish']}. {p['description']}")) - said:
            counts[name] = counts.get(name, 0) + 1
    needed = max(2, (len(places) + 1) // 2)
    top = sorted((c for c in counts.items() if c[1] >= needed), key=lambda c: (-c[1], c[0]))[:PLATE_LIMIT]
    names = [name for name, _ in top]
    return [n for n in names if not any(n != other and n in other.split() for other in names)]  # "ice cream", not also "cream"


def _ladder(mains, name, price):
    """The owner's dishes closest to `price`, highest first, with the new dish in its place."""
    if price is None or not mains:
        return []
    below = [m for m in mains if m["price"] <= price][-LADDER_EACH_SIDE:]
    above = [m for m in mains if m["price"] > price][:LADDER_EACH_SIDE]
    return [*reversed(above), {"name": name, "price": price, "new": True}, *reversed(below)]


def _excerpt(text, phrase):
    """The sentence of a review that names the dish."""
    words = re.findall(r"\w+", phrase.lower())
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        if words and all(w in sentence.lower() for w in words):
            return sentence.strip()[:QUOTE_CHARS]
    return ""


def _quotes(places, text):
    """Recent review sentences, from the matched restaurants, that name the dish (the words typed or that restaurant's name for it)."""
    by_venue = {p["venue_id"]: p for p in places}
    reviews = (VenueReview.objects.filter(venue_id__in=by_venue).exclude(text="")
               .filter(Q(content_expires_at__isnull=True) | Q(content_expires_at__gt=timezone.now())).order_by("-published_at")[:2000])
    out, seen = [], set()
    for review in reviews:
        if review.venue_id in seen:
            continue
        place = by_venue[review.venue_id]
        for phrase in (text, place["dish"]):
            if menus.dish_mentions([(1, phrase)], [(review.pk, review.text)]):
                quote = _excerpt(review.text, phrase)
                if quote:
                    seen.add(review.venue_id)
                    out.append({"text": quote, "venue_id": review.venue_id, "rating": review.rating, "date": review.published_at})
                    break
        if len(out) >= QUOTE_LIMIT:
            break
    return out


def page(restaurant, record):
    """Everything the result partial needs for one finished search."""
    rows = services.menu_rows(restaurant)
    data = dish_find.result(restaurant, record.answer, exclude=record.removed, rows=rows)
    places = data["places"]
    ratings = {v.pk: (v.places_normalized or {}).get("rating") for v in Venue.objects.filter(pk__in=[p["venue_id"] for p in places])}
    for p in places:
        p["rating"] = ratings.get(p["venue_id"])
    menus_read = len(dish_find.near_groups(restaurant, rows))
    quotes = {q["venue_id"]: q for q in _quotes(places, record.text)}
    for p in places:
        p["quote"] = quotes.get(p["venue_id"])
    course, own = _own_course(restaurant, places)
    extra = {
        "course": course,
        "menus_read": menus_read,
        "groups": [{"name": label, "rows": [p for p in places if p["match"] == kind]} for kind, label in GROUPS if any(p["match"] == kind for p in places)],
        "listed": _already_listed(restaurant, record.text),
        "plate": _plate(places, record.text),
        "ladder": _ladder(own, record.text, float(data["median"]) if data["median"] else None),
    }
    return {"data": data, "extra": extra, "record": record, "max_miles": dish_find.max_miles()}


def history(restaurant):
    """Earlier searches, newest first, one per dish name, priced again from the menus as they are now."""
    latest, seen = [], set()
    for past in DishQuery.objects.filter(restaurant=restaurant, status=DishQuery.Status.COMPLETE).order_by("-created_at", "-pk")[:60]:
        if past.text.lower() not in seen:
            seen.add(past.text.lower())
            latest.append(past)
    latest = latest[:HISTORY_LIMIT]
    if not latest:
        return []
    rows = services.menu_rows(restaurant)
    out = []
    for past in latest:
        data = dish_find.result(restaurant, past.answer, exclude=past.removed, rows=rows)
        out.append({"record": past, "found": len(data["places"]), "data": data})
    return out
