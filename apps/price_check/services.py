"""Menu price check (staff experiment): collect competitor menus, then compare dishes. Thin: collection is market_data, comparison is menu_analysis."""
import re

from django.conf import settings

from apps.market_data.services.competitors import ADAPTIVE_SWEEP_VERSION, MENU_PROMPT_VERSION, SWEEP_VERSION, distance_meters
from apps.market_data.services.dish_search import DISH_VERSION
from apps.market_data.services.prices import comparison_price

from apps.market_data.models import AcquisitionRun, CompetitorChoice, CompetitorEntry, CompetitorSet
from apps.market_data.services import runner
from apps.menu_analysis import api as menu_api
from apps.workspace.services import claim_google_place


def prospect_restaurant(user, place_id, name):
    """A restaurant record for a place we are checking by hand (owned by the staff user's own organization). One Google Place Details call."""
    return claim_google_place(user, place_id.strip(), name.strip())


def competitors_for(restaurant):
    """The rivals to compare against: the newest resolved competitor set in rank order, minus the owner's exclusions, plus their additions, capped."""
    subject = restaurant.venue
    if subject is None:
        return []
    limit = settings.MARKET_DATA["PRICE_CHECK_MAX_COMPETITORS"]
    choices = {c.venue_id: c.choice for c in CompetitorChoice.objects.filter(restaurant=restaurant)}
    resolved = CompetitorSet.objects.filter(subject=subject, status=CompetitorSet.Status.RESOLVED)
    # The newest dish-lane AI set first, then the newest legacy/adaptive Google sweep; with neither, the occasion-based set from an earlier report.
    sets = [resolved.filter(prompt_version=version).order_by("-created_at").first() for version in (DISH_VERSION, MENU_PROMPT_VERSION)]
    sweep_set = resolved.filter(prompt_version__in=[ADAPTIVE_SWEEP_VERSION, SWEEP_VERSION]).order_by("-created_at").first()
    sets.append(sweep_set)
    sets = [s for s in sets if s] or [resolved.order_by("-created_at").first()]
    venues, seen_ids = [], set()
    for competitor_set in filter(None, sets):
        entries = competitor_set.entries.filter(match_status=CompetitorEntry.MatchStatus.MATCHED, venue__isnull=False).select_related("venue").order_by("rank")
        for e in entries:
            if (not e.venue.pricegap_site_blocked and choices.get(e.venue_id) != CompetitorChoice.Choice.EXCLUDE
                    and e.venue_id != subject.pk and e.venue_id not in seen_ids):
                seen_ids.add(e.venue_id)
                venues.append(e.venue)
    venues = _one_per_chain(venues)
    venues = [venue for index, venue in sorted(enumerate(venues), key=lambda pair: _relevance_key(subject, pair[1], pair[0]))][:limit]
    have = {v.pk for v in venues}
    for choice in CompetitorChoice.objects.filter(restaurant=restaurant, choice=CompetitorChoice.Choice.INCLUDE).select_related("venue").order_by("pk"):
        if not choice.venue.pricegap_site_blocked and choice.venue_id not in have and choice.venue_id != subject.pk:
            venues.append(choice.venue)
    return venues


def chain_key(venue):
    """Keep distinct restaurants like Portland Grill and Portland Bakery separate."""
    name = venue.name.casefold().replace("’", "'")
    name = re.split(r"\s+[|–-]\s+|,|\s+at\s+", name, maxsplit=1)[0]
    words = re.findall(r"[\w']+", name)
    if words and words[0] == "the":
        words.pop(0)
    if words and words[0].endswith("'s"):
        return words[0]
    return " ".join(words) or str(venue.pk)


def _one_per_chain(venues):
    """A chain's locations share one menu: count the chain once, using the location whose menu we read most fully (ties: the first, strongest-ranked)."""
    best, order = {}, []
    for venue in venues:
        key = chain_key(venue)
        size = len(menu_api.menu_items(venue) or [])
        if key not in best:
            order.append(key)
            best[key] = (size, venue)
        elif size > best[key][0]:
            best[key] = (size, venue)
    return [best[key][1] for key in order]


def _relevance_key(subject, venue, original_order):
    """Prefer competitors with usable priced menus, then the closest evidence."""
    items = menu_api.menu_items(venue) or []
    priced = sum(1 for item in items if item.get("main") and item.get("price"))
    distance = distance_meters(subject.latitude, subject.longitude, venue.latitude, venue.longitude)
    quality = 0 if priced >= 3 else 1 if items else 2
    return quality, distance is None, distance if distance is not None else 10**12, -priced, original_order


def competitor_relevance(subject, venue):
    """Small, JSON-safe evidence summary used by staff and prospect previews."""
    items = menu_api.menu_items(venue) or []
    priced = sum(1 for item in items if item.get("main") and item.get("price"))
    distance = distance_meters(subject.latitude, subject.longitude, venue.latitude, venue.longitude)
    return {"has_menu": bool(items), "priced_main_dishes": priced, "distance_meters": distance,
            "quality": "strong" if priced >= 3 else "thin" if items else "missing"}


def comparison(restaurant):
    """{competitors, tiers, peers, result} from stored data only (no provider calls), or None when the restaurant has no venue yet."""
    subject = restaurant.venue
    if subject is None:
        return None
    competitors = competitors_for(restaurant)
    menu_api.ensure_matched([subject, *competitors])  # a price check collects menus only; matching them to ingredients is free code
    tiers = menu_api.peer_tiers(subject, competitors)
    peers = menu_api.peers_of(subject, competitors, tiers)
    # Each dish is compared wherever a matching dish exists: burgers at pubs, pasta at Italian places, steaks at steakhouses. Roles below are for display.
    result = menu_api.dish_price_check(subject, competitors)
    from apps.price_check import llm_match

    rows = menu_rows(restaurant)
    saved, legacy = llm_match.display_match(restaurant, rows)
    matching = {"method": "model" if saved else "code", "state": "saved" if saved else ""}
    if saved:  # the model picked the matching dishes; code priced them
        from .review import assess

        answer, choices, skipped = assess(saved, rows)
        matching.update(choices=choices, skipped=skipped, match_id=saved.pk, legacy=legacy)
        result = llm_match.as_result(restaurant, answer, result, rows)
    else:
        from .review import extend_fallback

        result = extend_fallback(restaurant, rows, result)
        pending = restaurant.price_matches.order_by("-id").first()
        matching["state"] = pending.status if pending else "none"
        matching["error"] = pending.error if pending and pending.status == "failed" else ""
    by_name = {row["venue"]: row for row in result["peers"]}
    roster = []
    for venue in competitors:
        tier = tiers.get(venue.pk, {})
        peer_row = by_name.get(venue.name)
        relevance = competitor_relevance(subject, venue)
        roster.append({"name": venue.name, "tier": tier.get("tier", ""), "why": tier.get("why", ""), "website": venue.website,
                       "has_menu": peer_row["has_menu"] if peer_row else relevance["has_menu"],
                       "priced_main_dishes": peer_row["priced_main_dishes"] if peer_row else relevance["priced_main_dishes"],
                       "distance_meters": relevance["distance_meters"], "menu_quality": relevance["quality"]})
    roster.sort(key=lambda r: (r["tier"] != "peer", r["name"]))
    return {"competitors": competitors, "tiers": tiers, "peers": peers, "roster": roster, "result": result, "matching": matching}


DRINK_WORDS = ("wine", "beer", "cocktail", "drink", "beverage", "spirit", "liquor", "whiskey", "bourbon", "coffee", "soda", "draft", "cider", "mocktail")


def excluded(item):
    section = (item.category or "").lower()
    return (any(re.search(rf"\b{word}s?\b", section) for word in DRINK_WORDS)
            or section.strip() in {"modifiers", "add-ons", "add ons", "extras & add-ons"}
            or item.name.lower().strip() in DRINK_WORDS)


def base_price(item):
    """Choose the displayed base/full price, never a smaller portion or add-on."""
    return comparison_price(item)


def menu_rows(restaurant, *, legacy=False):
    """[(tag, venue, item)] for the rows `menus_text` shows: the restaurant's own rows (S.n) and each rival's priced food rows (Vk.n). No calls.
    The number is the item's position in its menu, so a row id always names one stored MenuItem."""
    from apps.market_data.models import ExtractedMenu

    subject = restaurant.venue
    if subject is None:
        return []

    def rows(venue, tag, priced_only):
        menu = ExtractedMenu.current_for(venue, usable_only=True)
        if menu is None:
            return []
        out = []
        for number, item in enumerate(menu.items.order_by("category", "name", "pk"), start=1):
            if legacy:
                if any(word in item.category.lower() or word in item.name.lower() for word in DRINK_WORDS):
                    continue
            elif excluded(item):
                continue
            if priced_only and base_price(item) is None:
                continue
            out.append((f"{tag}.{number}", venue, item))
        return out

    result = rows(subject, "S", False)
    for index, venue in enumerate(competitors_for(restaurant), start=1):
        result += rows(venue, f"V{index}", True)
    return result


def menus_text(restaurant, rows=None):
    """The stored menus of the restaurant and its rivals as one plain-text block with row ids, ready to send to a model (no calls).
    Rival rows without a price and drink sections are left out; the restaurant's own rows are all kept. Used by the prompt lab test."""
    subject = restaurant.venue
    if subject is None:
        return ""
    blocks, last = [], None
    for tag, venue, item in (menu_rows(restaurant) if rows is None else rows):
        owner = tag.startswith("S.")
        group = "S" if owner else tag.split(".")[0]
        if group != last:
            blocks += [f"YOUR RESTAURANT S: {subject.name}, {subject.city}"] if owner else ["", f"RIVAL {group}: {venue.name}, {venue.city} (row | section | dish | price | description)"]
            last = group
        price = item.price_text or (f"${item.price_min}" if item.price_min else "no price")
        description = " ".join((item.description or "").split())[:110]
        blocks.append(f"{tag} | {(item.category or '')[:30]} | {item.name} | {price} | {description}")
    return "\n".join(blocks)


def add_competitor(restaurant, name, user=None):
    """Add a rival by name: one Google text search near the restaurant, best name match, remembered as an owner-added competitor (always included in later runs)."""
    from difflib import SequenceMatcher

    from apps.integrations.services.places import search_text_near
    from apps.market_data.services.venues import upsert_from_search

    subject = restaurant.venue
    if subject is None:
        raise ValueError("This restaurant has no venue yet.")
    places, _ = search_text_near(f"{name} {subject.city}".strip(), latitude=subject.latitude, longitude=subject.longitude, radius_meters=50000, max_results=5)
    scored = []
    for place in places:
        found = (place.get("displayName") or {}).get("text", "")
        if place.get("businessStatus") == "OPERATIONAL" and place.get("id") != subject.google_place_id:
            scored.append((max(SequenceMatcher(None, name.lower(), found.lower()).ratio(), 0.9 if name.lower().strip() in found.lower() else 0), place))
    if not scored or max(scored, key=lambda x: x[0])[0] < 0.45:
        raise ValueError(f"No open Google place close to the name \"{name}\" near {subject.city or 'the restaurant'}.")
    place = max(scored, key=lambda x: x[0])[1]
    venue = upsert_from_search(place)
    CompetitorChoice.objects.update_or_create(restaurant=restaurant, venue=venue, defaults={"choice": CompetitorChoice.Choice.INCLUDE, "created_by": user})
    return venue


def latest_run(restaurant):
    return restaurant.acquisition_runs.filter(kind=AcquisitionRun.Kind.PRICE).order_by("-id").first()


def run_progress(run):
    """Task counts for the status line: {kind: {status: count}} plus whether anything is still going."""
    counts = {}
    for task in run.tasks.all():
        counts.setdefault(task.get_kind_display(), {}).setdefault(task.status, 0)
        counts[task.get_kind_display()][task.status] += 1
    return counts


plan = runner.price_check_plan
start = runner.start_price_check
