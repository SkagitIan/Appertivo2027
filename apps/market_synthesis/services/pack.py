"""Builds the data pack: everything stored about the subject and its competitors, as plain text with stable row ids.

Reads stored data only (no provider calls). Menu and regional data come through apps.menu_analysis.api. Drinks are left out.
"""
import hashlib
import re
from datetime import timedelta

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from apps.market_data.models import VenueReview
from apps.market_synthesis.services import insights, signals
from apps.menu_analysis import api as menu_api

NUMBER = re.compile(r"(?<![\w.])\d+(?:,\d{3})*(?:\.\d+)?(?:(?=\W|$)|(?=(?:oz|lbs?|pcs?|ml|g)\b))")  # "14oz" counts; the 13 in "13moons" does not
CHARS_PER_TOKEN = 4  # rough estimate only; the provider's own count is saved after a call


def approx_tokens(text):
    return len(text) // CHARS_PER_TOKEN


def venue_label(venue):
    return f"V{venue.pk}"


def venue_label_by_id(pk):
    return f"V{pk}"


def row_numbers(text):
    """Every number printed on a row (price, stars, rating, counts, sizes in the name or text): a finding may repeat these."""
    return {float(n.replace(",", "")) for n in NUMBER.findall(text)}


def _clean(text, limit=None):
    text = " ".join(str(text or "").split())
    return text if not limit or len(text) <= limit else text[:limit].rstrip() + "…"


DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]


def hours_text(places):
    """Google's regular opening periods as 'Mon 11:00-21:00, Tue ...'; 'unknown' when not stored."""
    by_day = {}
    for p in (places.get("regular_opening_hours") or {}).get("periods") or []:
        o, c = p.get("open") or {}, p.get("close") or {}
        if "day" not in o:
            continue
        end = f"{c.get('hour', 0):02d}:{c.get('minute', 0):02d}" if c else "24h"
        by_day.setdefault(o["day"], []).append(f"{o.get('hour', 0):02d}:{o.get('minute', 0):02d}-{end}")
    if not by_day:
        return "unknown"
    return ", ".join(f"{DAYS[d % 7]} {'/'.join(by_day[d])}" if d in by_day else f"{DAYS[d % 7]} closed" for d in [1, 2, 3, 4, 5, 6, 0])


def _overview(subject, competitors, tiers):
    """Returns (text, {venue pk: numbers printed on its lines})."""
    lines, nums = ["Roles: peer = the same kind of place (same concept and price band), compare prices and menus against peers; adjacent = competes for the same guests another way (different cuisine, format or occasion), use for reviews, occasions and trends, not for price comparison.",
                   "Venues. Role | id | name | Google rating (count) | Google price level | type | city | regular hours | why this role"], {}
    for role, venue in [("SUBJECT", subject)] + [(tiers.get(v.pk, {}).get("tier", "peer"), v) for v in competitors]:
        p = venue.places_normalized or {}
        rating = f"{p.get('rating')} ({p.get('user_rating_count')})" if p.get("rating") else "unknown"
        level = str(p.get("price_level") or "unknown").replace("PRICE_LEVEL_", "").lower()
        why = tiers.get(venue.pk, {}).get("why", "")
        line = f"{role} | {venue_label(venue)} | {venue.name} | {rating} | {level} | {venue.primary_type or 'unknown'} | {venue.city or 'unknown'} | {hours_text(p)}" + (f" | {why}" if why else "")
        nums[venue.pk] = row_numbers(line)
        lines.append(line)
    return "\n".join(lines), nums


def _menus(subject, competitors):
    """Food first, then drinks, per venue. Returns (text, row ids, venues with a menu, items by venue)."""
    lines, ids, with_menu, items_by_venue = ["Menus. Rows under each venue header belong to that venue. Food: id | section | item | price (blank = none published) | ingredients not already in the description | description. Drinks: id | item | price"], {}, 0, {}
    for venue in [subject, *competitors]:
        items = menu_api.menu_items(venue, drinks=True)
        items_by_venue[venue.pk] = items
        if items is None:
            lines.append(f"{venue_label(venue)} {venue.name}: NO MENU FOUND")
            continue
        with_menu += 1
        food = [i for i in items if not i["drink"]]
        drinks = [i for i in items if i["drink"]]
        priced = sum(1 for i in food if i["price"])
        lines.append(f"{venue_label(venue)} {venue.name}: {len(food)} food items ({priced} with a published price), {len(drinks)} drink items")
        for i in [*food, *drinks]:
            row_id = f"I{i['id']}"
            price = i["price"] or ""
            if i["drink"]:
                line = f"{row_id} | [drink] {_clean(i['name'], 80)} | {price}"
            else:
                said = f"{i['name']} {i['description'] or ''}".lower()
                extra = [x for x in i["ingredients"] if x.lower() not in said]
                line = f"{row_id} | {_clean(i['section'], 40)} | {_clean(i['name'], 120)} | {price} | {', '.join(extra)} | {_clean(i['description'], 240)}"
            ids[row_id] = {"venue": venue.pk, "drink": bool(i["drink"]), "numbers": row_numbers(line)}
            lines.append(line)
    return "\n".join(lines), ids, with_menu, items_by_venue


def _reviews(subject, competitors, review_days=None):
    """Returns (text, row ids, {venue pk: [{id, text, stars, reply}]})."""
    lines, ids, data = ["Reviews with text, listed under each venue header. id | stars | date weekday | text | owner reply if any"], {}, {}
    limit = settings.MARKET_SYNTHESIS["REVIEW_MAX_CHARS"]
    now = timezone.now()
    for venue in [subject, *competitors]:
        query = VenueReview.objects.filter(venue=venue).exclude(text="").filter(Q(content_expires_at__isnull=True) | Q(content_expires_at__gt=now))
        if review_days:
            query = query.filter(published_at__gte=now - timedelta(days=review_days))
        rows = query.order_by("published_at", "pk")
        lines.append(f"{venue_label(venue)} {venue.name}: {len(rows)} reviews with text")
        data[venue.pk] = []
        for review in rows:
            row_id = f"R{review.pk}"
            stars = f"{review.rating:g}" if review.rating is not None else "?"
            when = f"{review.published_at.date().isoformat()} {review.published_at.strftime('%a')}" if review.published_at else "?"
            reply = f" | OWNER REPLY: {_clean(review.owner_response, 300)}" if review.owner_response else ""
            line = f"{row_id} | {stars} | {when} | {_clean(review.text, limit)}{reply}"
            ids[row_id] = {"venue": venue.pk, "numbers": row_numbers(line)}
            lines.append(line)
            data[venue.pk].append({"id": row_id, "text": review.text, "stars": stars, "reply": bool(review.owner_response)})
    return "\n".join(lines), ids, data


def _regional(subject):
    terms = menu_api.local_term_groups(subject)
    if not terms:
        return "Regional profile: none stored for this town.", {}
    where = ", ".join(x for x in (subject.city, getattr(subject, "region", "")) if x) or "this town"
    lines, ids = [f"Regional profile for {where}: what the area is known for and eats, so you know where the SUBJECT is (basis: sourced = backed by a source; inferred = a guess). id | section | basis | title | local terms | months"], {}
    for n, t in enumerate(terms, start=1):
        line = f"G{n} | {t['section']} | {t['basis']} | {_clean(t['title'], 120)} | {', '.join(t['terms'])} | {', '.join(map(str, t['months'])) or '-'}"
        ids[f"G{n}"] = {"venue": None, "numbers": row_numbers(line)}
        lines.append(line)
    return "\n".join(lines), ids


NUMBER_KEYS = ("subject_items", "subject_share", "competitor_median_share", "competitors_with", "competitors_compared",
               "subject_median_price", "competitor_median_price", "venues_with_price", "price_position")


def _numbers(subject, competitors, reviews_data, peers=()):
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
    if peers and len(peers) < len(competitors):  # same numbers against like-for-like peers only
        peer_market = menu_api.menu_market_numbers(subject, peers)
        peer_cov = peer_market.get("price_coverage") or {}
        peer_overall = peer_market.get("overall_price") or {}
        add(f"LIKE-FOR-LIKE PEERS ONLY ({len(peers)} peers): overall food menu price, main-course items only", subject_median=peer_overall.get("subject_median"),
            peer_median=peer_overall.get("competitor_median"), peers_with_prices=peer_cov.get("competitors_with_prices"), peers_total=peer_cov.get("competitors_total"))
        for r in peer_market.get("proteins", []):
            if r.get("subject_median_price") or r.get("competitor_median_price"):
                add(f"LIKE-FOR-LIKE PEERS ONLY: protein price: {r['name']}", **{k: r[k] for k in NUMBER_KEYS if k in r and r[k] is not None})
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
    venues = [subject, *competitors]
    topology = menu_api.price_topology(subject, competitors)
    for v in topology["venues"]:
        if v["enough"]:
            add(f"main-course price ladder: {venue_label_by_id(v['venue_id'])} {v['venue']}", priced_main_items=v["priced_main_items"], min=v["min"], median=v["median"], max=v["max"],
                items_within_15_percent_of_max=v["items_within_15_percent_of_max"])
        else:
            add(f"main-course price ladder: {venue_label_by_id(v['venue_id'])} {v['venue']}", priced_main_items=v["priced_main_items"], note="too few published prices to build a ladder")
    for b in topology["bands"]:
        add(f"main-course items priced ${b['from']}-{b['to'] - 0.01:.2f} (across venues with a ladder)", subject_items=b["subject_items"], competitor_items=b["competitor_items"], competitor_venues_with_items=b["competitor_venues"],
            competitors_with_ladder=topology["competitors_with_ladder"])
    counts = signals.keyword_counts(reviews_data)
    for label, per_venue in counts.items():
        add(f"reviews matching keywords ({label}); rough keyword count, not a sentiment judgment", **{f"{venue_label_by_id(pk)}": f"{hit}/{total}" for pk, (hit, total) in per_venue.items()})
    replies = signals.owner_reply_counts(reviews_data)
    add("reviews that have an owner reply (reviews with text)", **{f"{venue_label_by_id(pk)}": f"{hit}/{total}" for pk, (hit, total) in replies.items()})

    def show(key, value):
        return f"{key}={value * 100:.1f}%" if key.endswith("_share") and isinstance(value, (int, float)) else f"{key}={value}"

    lines = ["Code-calculated numbers. id | what | values (shares are percentages of food items; prices are starting prices)"]
    rendered = [f"{rid} | {label} | " + ", ".join(show(k, v) for k, v in values.items()) for rid, label, values in rows]
    return "\n".join(lines + rendered), {rid: {"venue": None, "numbers": row_numbers(text)} for (rid, _, _), text in zip(rows, rendered)}


def _dish_mentions(items_by_venue, reviews_data):
    """Rows pairing a dish with the reviews (same venue) that name it. Ids M1...; evidence ids are the dish and review ids."""
    lines, ids = ["Dish mentions: reviews that name a dish on the same venue's menu (code-matched on the dish name; distinctive names only; rough). id | venue | dish | reviews | average stars"], {}
    n = 0
    for venue_pk, items in items_by_venue.items():
        if not items or not reviews_data.get(venue_pk):
            continue
        food = [i for i in items if not i["drink"]]
        found = menu_api.dish_mentions([(i["id"], i["name"]) for i in food], [(r["id"], r["text"]) for r in reviews_data[venue_pk]])
        stars = {r["id"]: r["stars"] for r in reviews_data[venue_pk]}
        by_id = {i["id"]: i for i in food}
        for dish_id, review_ids in sorted(found.items(), key=lambda kv: -len(kv[1])):
            n += 1
            rated = [float(stars[r]) for r in review_ids if stars[r] != "?"]
            avg = f"{sum(rated) / len(rated):.1f}" if rated else "?"
            line = f"M{n} | {venue_label_by_id(venue_pk)} | I{dish_id} {_clean(by_id[dish_id]['name'], 80)} | {len(review_ids)} review(s): {', '.join(review_ids)} | {avg}"
            ids[f"M{n}"] = {"venue": venue_pk, "numbers": row_numbers(line)}
            lines.append(line)
    if not ids:
        return "Dish mentions: none found.", {}
    return "\n".join(lines), ids


def _named_venues(venues, reviews_data):
    lines, ids = ["Guests naming another venue in the set (code-matched on distinctive name words; rough). id | review | at venue | names venue"], {}
    for n, (review_id, at, named, phrase) in enumerate(signals.venue_mentions(venues, reviews_data), start=1):
        line = f"X{n} | {review_id} | {venue_label_by_id(at)} | {venue_label_by_id(named)} (matched '{phrase}')"
        ids[f"X{n}"] = {"venue": at, "numbers": row_numbers(line)}
        lines.append(line)
    return ("\n".join(lines), ids) if ids else ("Guests naming another venue: none found.", {})


def build_pack(subject, competitors, review_days=None):
    """Return {text, sections, index, hash}. `index` maps every row id to its venue and the numbers printed on the row.

    ``review_days`` is optional so existing synthesis callers retain their
    historical window; paid opportunity reads can deliberately use a recent
    review window for hot-dish evidence.
    """
    competitors = [v for v in competitors if v.pk != subject.pk]
    venues = [subject, *competitors]
    tiers = menu_api.peer_tiers(subject, competitors)
    overview, venue_numbers = _overview(subject, competitors, tiers)
    menus, menu_ids, with_menu, items_by_venue = _menus(subject, competitors)
    reviews, review_ids, reviews_data = _reviews(subject, competitors, review_days=review_days)
    regional, regional_ids = _regional(subject)
    numbers, number_ids = _numbers(subject, competitors, reviews_data, menu_api.peers_of(subject, competitors, tiers))
    mentions, mention_ids = _dish_mentions(items_by_venue, reviews_data)
    named, named_ids = _named_venues(venues, reviews_data)
    timeline, timeline_ids = insights.timeline(venues, venue_label_by_id, row_numbers, review_days=review_days)
    read, read_ids = insights.read_reviews(subject, competitors, venue_label_by_id, _clean, row_numbers, review_days=review_days)
    review_window = f"the most recent {review_days} days" if review_days else "the stored review window"
    limits = ("Data limits: venues listed as NO MENU FOUND have no menu to compare; menu prices are often not published (normal, especially for finer dining); "
              f"{with_menu} of {len(venues)} venues have a menu; review text is limited to {review_window} and may be a partial set for busy venues; keyword, dish-mention and venue-name matches are rough code matches; the timeline counts reviews we hold, not true review volume; the review-analysis tables exist only if that analysis was run; "
              "with about a dozen venues, patterns are descriptive of this set, not statistics.")
    parts = {"1 venues": overview, "2 menus": menus, "3 reviews": reviews, "4 regional profile": regional, "5 numbers": numbers,
             "6 dish mentions": mentions, "7 venues named by guests": named, "8 review timeline": timeline, "9 what the review analysis read": read, "10 data limits": limits}
    text = "\n\n".join(f"=== {name.upper()} ===\n{body}" for name, body in parts.items())
    index = {venue_label(v): {"venue": v.pk, "numbers": venue_numbers[v.pk]} for v in venues}
    for extra in (menu_ids, review_ids, number_ids, regional_ids, mention_ids, named_ids, timeline_ids, read_ids):
        index.update(extra)
    sections = {name: {"chars": len(body), "approx_tokens": approx_tokens(body), "rows": body.count("\n")} for name, body in parts.items()}
    return {"text": text, "sections": sections, "index": index, "numbers_text": numbers,
            "hash": hashlib.sha256(text.encode()).hexdigest()}
