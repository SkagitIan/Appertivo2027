"""The watch list: saved history, changes and alerts for starred dishes. Code only, stored data only: no provider calls here.

Fresh menu reading is the monitoring check (apps/monitoring), which records an entry here when it finishes."""
import logging
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.utils import timezone

from .models import WatchedDish, WatchEntry, WatchSettings

logger = logging.getLogger(__name__)
MAX_WATCHED = 100
CHECK_EVERY_DAYS = 7
MIN_DOLLARS, MIN_PERCENT = Decimal("0.50"), Decimal("5")  # a smaller move is not worth an alert
SEARCH_TERMS = 3  # watched dishes added to the Google competitor search (same request cap as before)
LABELS = {"below": "below", "in_line": "within range of", "above": "above"}


class Refused(ValueError):
    """A reason the owner can read."""


def current(restaurant):
    """Watched dishes that are not archived."""
    return WatchedDish.objects.filter(restaurant=restaurant).exclude(status=WatchedDish.Status.ARCHIVED)


def preferences(restaurant):
    """Whether the owner asked for email (not saved until they do)."""
    return WatchSettings.objects.filter(restaurant=restaurant).first() or WatchSettings(restaurant_id=restaurant.pk)


def add(restaurant, name):
    name = " ".join((name or "").split())[:200]
    if not name:
        raise Refused("Choose a menu item first.")
    watched = WatchedDish.objects.filter(restaurant=restaurant, dish_name=name).first()
    if watched and watched.status != WatchedDish.Status.ARCHIVED:
        return watched
    if current(restaurant).count() >= MAX_WATCHED:
        raise Refused(f"You can watch up to {MAX_WATCHED} dishes. Archive one first.")
    if watched:
        watched.status = WatchedDish.Status.ACTIVE
        watched.save(update_fields=["status"])
    else:
        watched = WatchedDish.objects.create(restaurant=restaurant, dish_name=name)
    record(restaurant, WatchEntry.Source.ADDED, only=[watched])
    return watched


def toggle(restaurant, name):
    """The star button. Returns (now watched, how many are watched)."""
    name = " ".join((name or "").split())[:200]
    watched = current(restaurant).filter(dish_name=name).first()
    if watched:
        watched.status = WatchedDish.Status.ARCHIVED
        watched.save(update_fields=["status"])
    else:
        add(restaurant, name)
    return not watched, current(restaurant).count()


def _observe(name, rows, left_out):
    """What stored data says about one dish right now."""
    row = rows.get(name)
    if row is None:
        return {"status": "unavailable", "reason": left_out.get(name, "not in the current comparison")[:200], "own_price": None,
                "reference_price": None, "gap": None, "gap_percent": None, "match_count": 0, "peers": []}
    gap = row["price"] - row["median"]
    percent = (gap / row["median"] * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP) if row["median"] else None
    peers = sorted(({"venue": p["venue"], "dish": p["dish"], "price": str(p["price"])} for p in row["peers"] if p["price"] is not None), key=lambda p: p["venue"])
    return {"status": row["position"], "reason": "", "own_price": row["price"], "reference_price": row["median"], "gap": gap, "gap_percent": percent,
            "match_count": len(peers), "peers": peers}


def _meaningful(old, new):
    move = abs(new - old)
    if not move:
        return False
    return move >= MIN_DOLLARS or bool(old and move / old * 100 >= MIN_PERCENT)


def _changes(watched, seen):
    """(sentences, alert) for a new observation against the last one. The local median is measured against the last alert (or the
    baseline), so a slow drift still gets noticed."""
    real = watched.entries.exclude(source=WatchEntry.Source.TEST)
    previous = real.first()
    if previous is None:
        return [], False
    sentences, alert = [], False
    if seen["status"] == "unavailable":
        return ([f"Comparison unavailable: {seen['reason']}."], True) if previous.status != "unavailable" else ([], False)
    if previous.status == "unavailable":
        sentences.append("Comparison is available again.")
        alert = True
    elif previous.status != seen["status"]:
        sentences.append(f"Moved from {LABELS[previous.status]} to {LABELS[seen['status']]} local prices.")
        alert = True
    compared = real.exclude(status="unavailable")
    anchor = compared.filter(alert=True).first() or compared.last()
    if anchor and _meaningful(anchor.reference_price, seen["reference_price"]):
        way = "up" if seen["reference_price"] > anchor.reference_price else "down"
        sentences.append(f"Local median went {way} from ${anchor.reference_price:.2f} to ${seen['reference_price']:.2f}.")
        alert = True
    last = compared.first()
    if last is None:
        return sentences, alert
    if last.own_price != seen["own_price"]:
        sentences.append(f"Your price changed from ${last.own_price:.2f} to ${seen['own_price']:.2f}.")
    before = {p["venue"]: Decimal(p["price"]) for p in last.peers}
    now = {p["venue"]: Decimal(p["price"]) for p in seen["peers"]}
    for venue, price in now.items():
        if venue not in before:
            sentences.append(f"New match: {venue} at ${price:.2f}.")
            alert = True
        elif _meaningful(before[venue], price):
            sentences.append(f"{venue} {'raised' if price > before[venue] else 'lowered'} its price from ${before[venue]:.2f} to ${price:.2f}.")
            alert = True
    sentences += [f"No longer matched: {venue}." for venue in before if venue not in now]
    return sentences, alert


def record(restaurant, source, *, only=None, report=None):
    """Save one entry per active watched dish (or `only` these). While a comparison is being rebuilt, scheduled checks wait, so half-finished
    data never looks like a change; an owner's add or refresh saves the prices already on screen. Returns the number of dishes checked, or
    None when it had to wait."""
    from .owner import report as build

    watched = only if only is not None else list(current(restaurant).filter(status=WatchedDish.Status.ACTIVE))
    if not watched:
        return 0
    report = report or build(restaurant)
    rows = {r["name"]: r for r in report["rows"]}
    if report["waiting_on_model"] or report["running"] or report["stale"]:
        watched = [d for d in watched if d.dish_name in rows] if source in (WatchEntry.Source.ADDED, WatchEntry.Source.MANUAL) else []
        if not watched:
            return None
    left_out = {r["name"]: r["reason"] for r in report["left_out"]}
    now = timezone.now()
    for dish in watched:
        seen = _observe(dish.dish_name, rows, left_out)
        last = dish.entries.first()
        if last and now - last.checked_at < timedelta(days=1) and all(getattr(last, key) == value for key, value in seen.items()):
            last.checked_at = now  # the same answer again today: note the check, don't pad the history
            last.save(update_fields=["checked_at"])
            continue
        sentences, alert = _changes(dish, seen)
        WatchEntry.objects.create(watched=dish, checked_at=now, source=source, changes=sentences, alert=alert, **seen)
    return len(watched)


def items(restaurant):
    """Everything the watch page shows, one dict per watched dish. Unstarred (archived) dishes are left out."""
    out = []
    for dish in current(restaurant).prefetch_related("entries"):
        entries = list(dish.entries.all())
        latest = entries[0] if entries else None
        baseline = next((e for e in reversed(entries) if e.status != "unavailable" and e.source != WatchEntry.Source.TEST), None)
        changed = next((e for e in entries if e.changes), None)
        out.append({"dish": dish, "latest": latest, "baseline": baseline, "changed": changed, "unseen": any(e.alert and not e.seen_at for e in entries)})
    return out


def unseen_count(restaurant):
    return WatchEntry.objects.filter(watched__in=current(restaurant), alert=True, seen_at=None).values("watched").distinct().count()


def mark_seen(restaurant):
    WatchEntry.objects.filter(watched__restaurant=restaurant, seen_at=None).update(seen_at=timezone.now())


def email_alerts(restaurant):
    """One email with the alerts not sent yet, if the owner turned email on. Never raises."""
    if not preferences(restaurant).email:
        return False
    entries = list(WatchEntry.objects.filter(watched__in=current(restaurant), alert=True, seen_at=None, emailed_at=None).select_related("watched")[:30])
    if not entries:
        return False
    from apps.accounts.emails import send_templated_email
    from apps.monitoring.checks import recipients

    moves = [{"text": f"{e.watched.dish_name}: {' '.join(e.changes)}"} for e in entries]
    sent = False
    for address in recipients(restaurant):
        sent = send_templated_email(address, f"PriceGap watch list: {len(moves)} change{'s' if len(moves) != 1 else ''}", "watch_alerts", {
            "restaurant_name": restaurant.name, "moves": moves, "app_url": f"{settings.SITE_URL}/app/price-check/watchlist/"}) or sent
    if sent:
        WatchEntry.objects.filter(pk__in=[e.pk for e in entries]).update(emailed_at=timezone.now())
    return sent


def run_due(limit=500):
    """The daily job: check every restaurant whose watched dishes are due (weekly by default). Free: reads stored data."""
    from apps.restaurants.models import Restaurant

    ids = WatchedDish.objects.filter(status=WatchedDish.Status.ACTIVE).values_list("restaurant_id", flat=True).distinct()
    done = 0
    for restaurant in Restaurant.objects.filter(pk__in=ids).select_related("organization").order_by("pk")[:limit]:
        try:
            due = timezone.now() - timedelta(days=CHECK_EVERY_DAYS, hours=-12)
            dishes = [d for d in current(restaurant).filter(status=WatchedDish.Status.ACTIVE)
                      if not d.entries.filter(source__in=[WatchEntry.Source.SCHEDULED, WatchEntry.Source.SCAN], checked_at__gt=due).exists()]
            if dishes and record(restaurant, WatchEntry.Source.SCHEDULED, only=dishes):
                done += 1
                email_alerts(restaurant)
        except Exception as error:  # one restaurant must not stop the rest
            logger.error("Watch check failed for restaurant %s: %s: %s", restaurant.pk, type(error).__name__, str(error)[:200])
    return done


def simulate(restaurant, name, *, run=False, amount=Decimal("4")):
    """Staff test of the alert path: pretend one rival raised its price. Menus are not touched, the entry is marked as a test, and real
    checks ignore it. Returns what was (or would be) done."""
    dish = current(restaurant).filter(dish_name__iexact=name).first()
    if dish is None:
        raise Refused(f"{name} is not on this watch list. Star it on My Menu first.")
    last = dish.entries.exclude(source=WatchEntry.Source.TEST).exclude(status="unavailable").first()
    if last is None or not last.peers:
        raise Refused(f"{dish.dish_name} has no saved comparison to change yet.")
    from apps.monitoring.checks import recipients

    peers = [dict(p) for p in last.peers]
    peers[0]["price"] = str(Decimal(peers[0]["price"]) + amount)
    median = last.reference_price + amount
    gap = last.own_price - median
    seen = {"status": "below" if gap < 0 else "above" if gap > 0 else "in_line", "reason": "", "own_price": last.own_price, "reference_price": median,
            "gap": gap, "gap_percent": (gap / median * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP), "match_count": len(peers), "peers": peers}
    sentences = ["Test alert, not a real price change."] + _changes(dish, seen)[0]
    result = {"dish": dish.dish_name, "changes": sentences, "email_on": preferences(restaurant).email, "recipients": recipients(restaurant), "ran": run, "emailed": False}
    if run:
        WatchEntry.objects.create(watched=dish, checked_at=timezone.now(), source=WatchEntry.Source.TEST, changes=sentences, alert=True, **seen)
        result["emailed"] = email_alerts(restaurant)
    return result


def clear_simulations(restaurant):
    return WatchEntry.objects.filter(watched__restaurant=restaurant, source=WatchEntry.Source.TEST).delete()[0]


def search_terms(venue):
    """Google search phrases for the dishes this restaurant watches, so the competitor search also looks for places that serve them."""
    names = WatchedDish.objects.filter(restaurant__venue=venue, status=WatchedDish.Status.ACTIVE).values_list("dish_name", flat=True)[:SEARCH_TERMS]
    cleaned = (" ".join(name.replace("*", " ").split())[:48] for name in names)
    return [f"restaurants serving {name}" for name in cleaned if name]
