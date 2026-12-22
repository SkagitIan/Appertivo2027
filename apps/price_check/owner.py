"""The owner-facing "Am I priced right?" tool: start a check, read the report, add a restaurant they know of, upload a menu for it.

Everything here reads stored data or queues capped background jobs; nothing calls a provider inside a request.
The comparison itself comes from `services.comparison` (the model picks matching dishes, code prices them).
"""
from datetime import datetime, timedelta
from decimal import Decimal
import random

from django.conf import settings
from django.db import transaction
from django.db.models import OuterRef, Subquery
from django.utils import timezone

from apps.market_data.models import AcquisitionRun, AcquisitionTask, CompetitorChoice, ExtractedMenu, MenuItem, MenuUpload, Venue
from apps.market_data.services import menu_upload as uploads
from apps.market_data.services.competitors import _queue_competitor_lanes, distance_meters
from apps.market_data.services.runner import ensure_subject_venue
from apps.price_check import llm_match, services
from apps.price_check.models import WatchedDish

METERS_PER_MILE = 1609.344


class Refused(ValueError):
    """A reason the owner can read."""


def _setting(name, default):
    return settings.MARKET_DATA.get(name, default)


def local_miles():
    return _setting("PRICE_CHECK_LOCAL_MILES", 5)


def runs_left(restaurant):
    """Full price checks an owner can still start this month (staff runs do not count)."""
    since = timezone.now() - timedelta(days=30)
    used = AcquisitionRun.objects.filter(organization=restaurant.organization, kind=AcquisitionRun.Kind.PRICE, started_at__gte=since,
                                         tasks__kind=AcquisitionTask.Kind.DISCOVER, initiated_by__is_staff=False).distinct().count()
    return max(0, _setting("PRICE_CHECK_OWNER_RUNS_PER_30_DAYS", 3) - used)


NO_ACCESS = "PriceGap needs a plan. Pick the 30-day pass or monitoring on the Subscription page."


def can_use(restaurant, user):
    """Has this restaurant's organization paid (or is billing switched off, or is the user staff)? Gates every action that costs us money."""
    from apps.billing import access

    return access.has_access(restaurant.organization, user)


def start_check(restaurant, user):
    """Start a full price check for the owner. Refused without a plan, without a Google place, while one is running, or over the monthly limit."""
    if not can_use(restaurant, user):
        raise Refused(NO_ACCESS)
    if services.runner.active_price_run(restaurant):
        raise Refused("A price check is already running.")
    if not user.is_staff and runs_left(restaurant) <= 0:
        raise Refused("You've used this month's price checks. Add a restaurant or a menu to refine the one you have.")
    try:
        return services.start(restaurant, user=user)
    except ValueError as exc:
        raise Refused(str(exc)) from exc


def added_places(restaurant):
    return [c.venue for c in CompetitorChoice.objects.filter(restaurant=restaurant, choice=CompetitorChoice.Choice.INCLUDE).select_related("venue").order_by("created_at")]


def add_place(restaurant, user, place_id, name, address):
    if not can_use(restaurant, user):
        raise Refused(NO_ACCESS)
    """Add a restaurant the owner knows of and read its menu in the background (website fetch, then one menu read). Capped per restaurant."""
    subject = ensure_subject_venue(restaurant)
    if place_id == subject.google_place_id:
        raise Refused("That's your own restaurant.")
    known = {v.google_place_id for v in added_places(restaurant)}
    if place_id not in known and len(known) >= _setting("PRICE_CHECK_MAX_OWNER_PLACES", 10):
        raise Refused(f"You can add up to {_setting('PRICE_CHECK_MAX_OWNER_PLACES', 10)} restaurants.")
    venue, _ = Venue.objects.get_or_create(google_place_id=place_id, defaults={"name": (name or "Restaurant")[:200], "address": (address or "")[:300]})
    with transaction.atomic():
        CompetitorChoice.objects.update_or_create(restaurant=restaurant, venue=venue, defaults={"choice": CompetitorChoice.Choice.INCLUDE, "created_by": user})
        run = AcquisitionRun.objects.create(organization=restaurant.organization, restaurant=restaurant, subject=subject, initiated_by=user, kind=AcquisitionRun.Kind.PRICE,
                                            budget_usd=Decimal("2.00"))
        _queue_competitor_lanes(run, venue, 1)
    return venue


def place_states(restaurant):
    """[{venue, state, miles}] for the restaurants the owner added: ready (menu read), reading (working on it) or needs_menu (could not find one)."""
    subject = restaurant.venue
    out = []
    for venue in added_places(restaurant):
        working = AcquisitionTask.objects.filter(venue=venue, run__restaurant=restaurant).exclude(status__in=AcquisitionTask.TERMINAL).exists() or \
            MenuUpload.objects.filter(venue=venue, status=MenuUpload.Status.PENDING).exists()
        if working:
            state = "reading"
        elif uploads.menu_is_weak(venue):
            state = "needs_menu"
        else:
            state = "ready"
        out.append({"venue": venue, "state": state, "miles": miles_between(subject, venue)})
    return out


def miles_between(a, b):
    if a is None or a.latitude is None or b is None or b.latitude is None:
        return None
    meters = distance_meters(a.latitude, a.longitude, b.latitude, b.longitude)
    return round(meters / METERS_PER_MILE, 1) if meters is not None else None


def save_place_menu(restaurant, user, venue_id, files, text):
    """Save a menu the owner gives for a restaurant they added and queue the background read. Returns the number of items saved."""
    venue = next((v for v in added_places(restaurant) if v.pk == venue_id), None)
    if venue is None:
        raise Refused("That restaurant isn't on your list.")
    run = AcquisitionRun.objects.create(organization=restaurant.organization, restaurant=restaurant, subject=venue, initiated_by=user, kind=AcquisitionRun.Kind.PREP,
                                        status=AcquisitionRun.Status.COMPLETE, finished_at=timezone.now(), budget_usd=Decimal("1.00"))
    try:
        saved = uploads.save_uploads(run, files, text)
    except uploads.UploadProblem as problem:
        run.delete()
        raise Refused(str(problem)) from problem

    def defer():
        from apps.market_data.tasks import process_menu_upload

        process_menu_upload.defer(run_id=run.pk)

    if _setting("DISPATCH", "queue") == "inline":
        from apps.market_data.services.runner import finish_menu_upload

        finish_menu_upload(run.pk)
    else:
        transaction.on_commit(defer)
    return len(saved)


MIN_PEERS = 1  # one rival's price on a rare dish is still worth showing; the card says how few places it rests on
FEW_PEERS = 3  # below this the nearby count is treated as a small sample
BAR_PEERS = 5  # nearest peers drawn as bars; the median still uses all of them


def _bars(dish, peers):
    """Bars for one card: you plus the nearest peers, highest price first, each as a share of the longest."""
    items = [{"label": "You", "price": dish["price"], "kind": "you", "sub": dish["name"]}]
    for p in peers[:BAR_PEERS]:
        if p["price"] is not None:
            items.append({"label": p["venue"] + ("" if p["kind"] == "same dish" else " (similar)"), "price": p["price"], "kind": "local" if p["local"] else "far",
                          "sub": p["dish"] + (f" · {p['miles']} mi" if p["miles"] is not None else "")})
    items.sort(key=lambda i: -i["price"])
    you = dish["price"]
    near = Decimal("0.50")
    below = [i for i in items if i["kind"] != "you" and i["price"] < you - near]
    above = [i for i in items if i["kind"] != "you" and i["price"] > you + near]
    next_cheaper = max(below, key=lambda i: i["price"]) if below else None  # the rivals either side of you: where your price sits among them
    next_pricier = min(above, key=lambda i: i["price"]) if above else None
    for i in items:
        i["tag"] = ""
        if i["kind"] == "you":
            i["rel"] = "you"
            continue
        diff = i["price"] - you
        i["rel"] = "same" if abs(diff) <= near else "cheaper" if diff < 0 else "pricier"
        i["diff"] = "about the same" if i["rel"] == "same" else ("−" if diff < 0 else "+") + "$" + f"{abs(diff):.2f}".rstrip("0").rstrip(".") + (" cheaper" if diff < 0 else " pricier")
        if i is next_cheaper:
            i["tag"] = "Next cheaper"
        elif i is next_pricier:
            i["tag"] = "Next pricier"
    top = max([i["price"] for i in items] + [dish["median"]]) * Decimal("1.05")
    for i in items:
        i["pct"] = float(i["price"] / top * 100)
    return items, top


def _row(dish, subject, venues_by_name, menu_order=0):
    median, low, high, price = dish["median"], dish["low"], dish["high"], dish["price"]
    gap = price - median
    lo, hi = min(price, low) * Decimal("0.94"), max(price, high) * Decimal("1.04")
    span = (hi - lo) or Decimal(1)

    def pos(value):
        return float(max(Decimal(0), min(Decimal(100), (value - lo) / span * 100)))

    peers = []
    for match in dish["matches"]:
        venue = venues_by_name.get(match["venue"])
        miles = miles_between(subject, venue) if venue is not None else None
        peers.append({"venue": match["venue"], "dish": match["name"], "price": match["price"], "kind": "Direct" if match["strength"] == "exact" else "Comparable",
                      "miles": miles, "local": miles is not None and miles <= local_miles(), "why": " ".join(match.get("shared") or [])})
    peers.sort(key=lambda p: (not p["local"], p["miles"] if p["miles"] is not None else 999, p["price"] or 0))
    position = dish["position"]
    bars, max_price = _bars(dish, peers)
    cheaper = sum(1 for p in peers if p["price"] is not None and p["price"] < price)
    rank = "cheapest" if cheaper == 0 else "priciest" if cheaper == len(peers) else f"#{len(peers) - cheaper + 1} priciest"
    word = {"above": f"${abs(gap):.2f} above", "below": f"${abs(gap):.2f} below", "in_line": "In line"}[position]
    return {"name": dish["name"], "category": (dish.get("section") or "Other").strip() or "Other", "menu_order": menu_order,
            "price": price, "median": median, "low": low, "high": high, "position": position, "pill": word, "peers": peers,
            "peer_count": len(peers), "few": len(peers) < FEW_PEERS, "local_count": sum(1 for p in peers if p["local"]), "gap_pct": abs(float(gap / median)) if median else 0.0,
            "bars": bars, "gap_text": ("+" if gap > 0 else "-" if gap < 0 else "") + "$" + f"{abs(gap):.2f}", "bar_median_pct": float(median / max_price * 100) if max_price else 0.0, "rank": rank, "total": len(peers) + 1,
            "farther": max(0, len(peers) - BAR_PEERS), "seg_left": min(pos(price), pos(median)), "seg_width": abs(pos(price) - pos(median)), "low_pct": pos(low), "band_pct": max(1.0, pos(high) - pos(low)), "median_pct": pos(median), "you_pct": pos(price)}


def menu_groups(rows):
    """Group displayed dishes by their original menu section, keeping menu order."""
    groups = []
    by_key = {}
    ordered = sorted(enumerate(rows), key=lambda pair: pair[1].get("menu_order", pair[0]))
    for fallback_order, row in ordered:
        label = " ".join((row.get("category") or "Other").split()) or "Other"
        key = label.casefold()
        group = by_key.get(key)
        if group is None:
            group = {"name": label, "rows": [], "order": fallback_order}
            by_key[key] = group
            groups.append(group)
        group["rows"].append(row)
    return groups


def setup_state(restaurant):
    """Why the page cannot run a check yet, with where to fix it, or None when it can.
    The restaurant's shared Venue is linked here (a free database step) so owners who finished onboarding are never told to finish it again."""
    from apps.market_data.services.venues import ensure_subject_venue

    if restaurant.venue is None:
        try:
            ensure_subject_venue(restaurant)
        except ValueError:
            return {"kind": "no_google", "url": "/app/onboarding/?relink=1", "label": "Find my restaurant"}
    return None


def finding(rows):
    """The one headline: the dish with the biggest dollar gap (dishes with 3+ matching places first), in plain words. None when no rows."""
    if not rows:
        return None
    pool = [r for r in rows if not r["few"]] or rows
    top = max(pool, key=lambda r: abs(r["price"] - r["median"]))
    gap = abs(top["price"] - top["median"])
    index = rows.index(top) + 1
    whom = f"the median at {top['peer_count']} nearby places" if not top["few"] else f"the {top['peer_count']} nearby place{'s' if top['peer_count'] != 1 else ''} that "+("have" if top["peer_count"] != 1 else "has")+" it"
    if top["position"] == "in_line":
        return {"text": f"{top['name']} is in line with nearby prices.", "index": index, "tone": "in"}
    word = "below" if top["position"] == "below" else "above"
    return {"text": f"Your {top['name']} is ${gap:.2f} {word} {whom}.", "index": index, "tone": top["position"].replace("_", "")}


def wow_lines(rows, restaurant_name):
    """A small, deterministic set of report takeaways to rotate on the owner page.

    These are deliberately built from the saved comparison, not generated during a
    page request. A future report-generation pass can replace these with persisted
    AI copy without changing the presentation contract (text + row index).
    """
    if not rows:
        return []

    pool = [r for r in rows if not r["few"]] or rows
    top = max(pool, key=lambda r: abs(r["price"] - r["median"]))
    lines = []
    seen = set()

    def add(text, row):
        if text in seen:
            return
        seen.add(text)
        lines.append({"text": text, "index": rows.index(row) + 1, "tone": row["position"].replace("_", "")})

    gap = abs(top["price"] - top["median"])
    if top["position"] == "in_line":
        add(f"At {restaurant_name}, {top['name']} is in line with nearby prices.", top)
    else:
        word = "below" if top["position"] == "below" else "above"
        sample = f"the local median at {top['peer_count']} nearby places" if not top["few"] else f"{top['peer_count']} nearby place{'s' if top['peer_count'] != 1 else ''}"
        add(f"At {restaurant_name}, {top['name']} is ${gap:.2f} {word} {sample}.", top)

    below = [r for r in rows if r["position"] == "below"]
    inline = [r for r in rows if r["position"] == "in_line"]
    above = [r for r in rows if r["position"] == "above"]
    add(f"{restaurant_name} is below nearby prices on {len(below)} of {len(rows)} compared dishes.", below[0] if below else rows[0])
    if inline:
        add(f"{len(inline)} of {len(rows)} dishes at {restaurant_name} are already in line with nearby menus.", inline[0])
    if above:
        other = max(above, key=lambda r: abs(r["price"] - r["median"]))
        add(f"{other['name']} is ${abs(other['price'] - other['median']):.2f} above the local median at {other['peer_count']} nearby place{'s' if other['peer_count'] != 1 else ''}.", other)
    if len(lines) < 3 and not top["few"]:
        add(f"The nearby median for {top['name']} is ${top['median']:.2f} across {top['peer_count']} places.", top)
    if len(lines) < 5 and below and above:
        add(f"Your matched menu has {len(below)} lower-priced, {len(inline)} in-line and {len(above)} higher-priced dishes.", top)
    for row in rows:
        if len(lines) >= 5 or row is top:
            continue
        gap = abs(row["price"] - row["median"])
        if row["position"] == "in_line":
            add(f"{row['name']} is another dish at {restaurant_name} that is in line with nearby prices.", row)
        else:
            word = "below" if row["position"] == "below" else "above"
            add(f"{row['name']} is ${gap:.2f} {word} its nearby median.", row)
    return lines[:5]


def toggle_watch(restaurant, dish_name):
    """Add or remove one dish from the restaurant's watch list."""
    dish_name = " ".join((dish_name or "").split())[:200]
    if not dish_name:
        raise Refused("Choose a menu item first.")
    watched, created = WatchedDish.objects.get_or_create(restaurant=restaurant, dish_name=dish_name)
    if not created:
        watched.delete()
    return created, WatchedDish.objects.filter(restaurant=restaurant).count()


def _light(restaurant):
    """The cheap part of the page state (a few small queries): the latest run, the latest model matching pass and the added places."""
    run = services.latest_run(restaurant)
    llm_match.expire_stale(restaurant)
    match = restaurant.price_matches.order_by("-id").first()
    places = place_states(restaurant) if restaurant.venue is not None else []
    waiting_on_model = bool(match and match.status in ("pending", "running"))
    if not waiting_on_model and run and run.status != AcquisitionRun.Status.RUNNING and run.finished_at and (match is None or match.created_at < run.started_at):
        # The run just ended and its matching pass has not been queued yet: say "matching", not "couldn't match", for the few minutes before it appears.
        waiting_on_model = timezone.now() - run.finished_at < timedelta(minutes=5)
    running = bool(run and run.status == AcquisitionRun.Status.RUNNING)
    working = running or waiting_on_model or any(p["state"] == "reading" for p in places)
    subject_menu = subject_menu_state(run)
    signature = f"{run.pk if run else 0}|{run.status if run else ''}|{match.pk if match else 0}|{match.status if match else ''}|" + ",".join(f"{p['venue'].pk}:{p['state']}" for p in places)
    return {"run": run, "match": match, "places": places, "waiting_on_model": waiting_on_model, "running": running, "working": working, "subject_menu": subject_menu, "signature": signature}


def subject_menu_state(run):
    """Whether the latest acquisition produced a fresh subject menu.

    Older stored menus remain useful for diagnosis, but must not silently
    become the result of a newer run whose subject extraction failed.
    """
    if run is None:
        return {"ready": True, "problem": ""}
    task = run.tasks.filter(kind=AcquisitionTask.Kind.MENU, venue_id=run.subject_id).order_by("-pk").first()
    if task is None:
        if run.status == AcquisitionRun.Status.RUNNING:
            return {"ready": False, "problem": "Your menu is still being read."}
        return {"ready": False, "problem": "We did not receive a fresh read of your menu."}
    if task.status in (AcquisitionTask.Status.SUCCEEDED, AcquisitionTask.Status.CACHED):
        return {"ready": True, "problem": ""}
    if task.status in (AcquisitionTask.Status.QUEUED, AcquisitionTask.Status.RUNNING, AcquisitionTask.Status.WAITING):
        return {"ready": False, "problem": "Your menu is still being read."}
    return {"ready": False, "problem": "We could not refresh your menu, so we are not showing an older comparison as current."}


def light_status(restaurant):
    """What the polling endpoint needs. No menu comparison, so it stays fast."""
    light = _light(restaurant)
    progress = _progress(light["run"]) if light["run"] else {}
    return {"signature": light["signature"], "working": light["working"], "pct": progress.get("pct", 0), "progress": progress}


def _fingerprint(restaurant):
    """Changes whenever anything the comparison reads changes: a new menu anywhere, the competitor list, or the model matching pass."""
    from django.db.models import Count, Max

    import hashlib

    menus = ExtractedMenu.objects.aggregate(n=Count("id"), last=Max("id"))
    choices = CompetitorChoice.objects.filter(restaurant=restaurant).aggregate(n=Count("id"), last=Max("updated_at"))
    match = restaurant.price_matches.order_by("-id").values_list("id", "status").first()
    run = services.latest_run(restaurant)
    decisions = restaurant.price_matches.filter(status="complete").exclude(approved={}).values_list("id", "approved")
    revision = list(decisions)
    state = f"{revision}-{menus['n']}-{menus['last']}|{choices['n']}-{choices['last']}|{match}|{run.pk if run else 0}-{run.status if run else ''}|{restaurant.venue_id}"
    return hashlib.sha256(state.encode()).hexdigest()


def _cache_get(key):
    """Read the shared cache; a cache problem (table missing, database blip) must never take the page down, it just means a slower page."""
    from django.core.cache import cache

    try:
        return cache.get(key)
    except Exception as error:
        from apps.activity.errors import report_error

        report_error(error, "price_check.cache_get")
        return None


def _cache_set(key, value, seconds):
    from django.core.cache import cache

    try:
        cache.set(key, value, seconds)
    except Exception as error:
        from apps.activity.errors import report_error

        report_error(error, "price_check.cache_set")


def _comparison_rows(restaurant, light):
    """The slow part: compare every dish with every nearby menu. Saved for a while and rebuilt only when the fingerprint changes."""
    seconds = getattr(settings, "PRICE_CHECK_REPORT_CACHE_SECONDS", 0)
    key = f"pricegap:rows:v4:{int(light['waiting_on_model'])}:{restaurant.pk}:{_fingerprint(restaurant)}" if seconds else None
    if key and (saved := _cache_get(key)) is not None:
        return saved
    data = services.comparison(restaurant) if restaurant.venue is not None else None
    rows, left_out = [], []
    matching = (data or {}).get("matching", {"method": "code", "state": "none"})
    waiting_on_model = (matching["method"] != "model" and matching["state"] in ("pending", "running")) or light["waiting_on_model"]
    if data and not waiting_on_model:
        venues_by_name = {v.name: v for v in data["competitors"]}
        pending_pairs = {c["owner"] for c in matching.get("choices", []) if not c["approved"]}
        for menu_order, dish in enumerate(data["result"]["dishes"]):
            if dish["status"] == "compared" and len(dish["matches"]) >= MIN_PEERS:
                rows.append(_row(dish, restaurant.venue, venues_by_name, menu_order=menu_order))
            elif dish.get("tag") in pending_pairs:
                left_out.append({"name": dish["name"], "reason": "possible match awaiting review"})
            elif dish["status"] == "compared":
                left_out.append({"name": dish["name"], "reason": f"only {len(dish['matches'])} matching dish{'es' if len(dish['matches']) != 1 else ''} nearby; we need {MIN_PEERS}"})
            else:
                left_out.append({"name": dish["name"], "reason": "we could not verify a price" if dish["status"] == "no_price" else "no matching dish found nearby"})
        rows.sort(key=lambda r: -abs(r["price"] - r["median"]))
    saved = {"rows": rows, "left_out": left_out, "matching": matching, "searched": len(data["competitors"]) if data else 0, "as_of": timezone.now().isoformat(), "stale": False}
    last_key = f"pricegap:last:v4:{restaurant.pk}"
    if matching["method"] == "model" and not waiting_on_model:
        _cache_set(last_key, saved, 86400 * 60)  # the newest model-matched list, kept long so the page never flips back to rougher code-only matches
    elif matching["method"] != "model" and (last := _cache_get(last_key)) is not None:
        # Menus changed and a new matching pass is not finished: keep showing the last model-matched list, marked as being updated.
        saved = {**last, "matching": {**last["matching"]}, "stale": True}
    if key:
        _cache_set(key, saved, seconds)
    return saved


def report(restaurant, user=None):
    """Everything the page shows, from stored data only."""
    light = _light(restaurant)
    subject_menu_problem = bool(light["run"] and not light["working"] and not light["subject_menu"]["ready"])
    heavy = {"rows": [], "left_out": [], "matching": {"method": "code", "state": "subject_menu_failed"}, "searched": 0, "as_of": None, "stale": False} if subject_menu_problem else _comparison_rows(restaurant, light)
    from apps.monitoring import api as monitoring

    monitor = monitoring.page_state(restaurant)
    watched_names = set(WatchedDish.objects.filter(restaurant=restaurant).values_list("dish_name", flat=True))
    rows = [{**r, "sheet_index": index, "trend": monitoring.trend_for(monitor["trends"], r["name"]), "watched": r["name"] in watched_names} for index, r in enumerate(heavy["rows"], 1)]  # copies: the saved rows stay as they are
    count = lambda key: sum(1 for r in rows if r["position"] == key)
    own_prices = None
    if not rows and restaurant.venue_id and not light["working"]:
        menu = ExtractedMenu.current_for(restaurant.venue)
        own_prices = menu.items.filter(price_min__gt=0).count() if menu else 0
    previous = light["match"]
    can_rematch = bool(previous and previous.status in ("complete", "failed") and
                       (heavy["matching"].get("legacy") or heavy["matching"]["method"] == "code" or heavy.get("stale")))
    lines = wow_lines(rows, restaurant.name)
    return {"can_rematch": can_rematch, "own_prices": own_prices, "run": light["run"], "rows": rows, "groups": menu_groups(rows), "left_out": heavy["left_out"], "below": count("below"), "inline": count("in_line"), "above": count("above"), "places": light["places"],
            "needs_menu": [p for p in light["places"] if p["state"] == "needs_menu"], "matching": heavy["matching"], "waiting_on_model": light["waiting_on_model"],
            "running": light["running"], "working": light["working"], "subject_menu_ready": light["subject_menu"]["ready"], "subject_menu_problem": light["subject_menu"]["problem"] if subject_menu_problem else "", "signature": light["signature"], "searched": heavy["searched"], "as_of": heavy.get("as_of"), "as_of_date": datetime.fromisoformat(heavy["as_of"]) if heavy.get("as_of") else None, "stale": heavy.get("stale", False), "local_miles": local_miles(),
            "monitor": monitor, "has_access": can_use(restaurant, user) if user is not None else True, "has_results": bool(rows), "finding": finding(rows), "wow_lines": lines, "wow_line": random.choice(lines) if lines else None, "watchlist_names": watched_names, "watchlist_count": len(watched_names), "runs_left": runs_left(restaurant), "progress": _progress(light["run"]) if light["run"] and light["working"] else None}


def _progress(run):
    tasks = list(run.tasks.select_related("venue"))
    places = {t.venue_id: t.venue for t in tasks if t.venue_id and t.venue_id != run.subject_id
              and t.kind in (AcquisitionTask.Kind.CRAWL, AcquisitionTask.Kind.MENU, AcquisitionTask.Kind.DETAILS)}
    ready = {t.venue_id for t in tasks if t.kind == AcquisitionTask.Kind.MENU and
             t.status in (AcquisitionTask.Status.CACHED, AcquisitionTask.Status.SUCCEEDED)}
    menus = ExtractedMenu.objects.filter(
        venue_id=OuterRef("pk"), status__in=["complete", "partial"]
    ).order_by("origin", "-extracted_at")
    current = Venue.objects.filter(pk__in=ready).annotate(menu_id=Subquery(menus.values("pk")[:1]))
    priced = MenuItem.objects.filter(menu_id__in=current.values("menu_id"), price_min__gt=0)

    def point(v):
        return {"name": v.name, "lat": v.latitude, "lng": v.longitude, "ready": v.pk in ready}

    snapshot = {"center": point(run.subject), "places": [point(v) for v in places.values()],
                "menus": len(ready), "prices": priced.count(),
                "dishes": list(priced.filter(menu__venue_id=run.subject_id).values_list("name", flat=True)[:5])}
    reading = [t for t in tasks if t.kind in (AcquisitionTask.Kind.CRAWL, AcquisitionTask.Kind.MENU)]
    done = sum(1 for t in reading if t.is_terminal)
    return {**snapshot, "done": done, "total": len(reading), "pct": int(done * 100 / len(reading)) if reading else 0}
