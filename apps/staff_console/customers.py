"""What staff see about a customer and what they can do about it. Database reads only: nothing here calls a provider.

Each action says what it does, what it costs, and (from the customer's actual data) whether it is worth doing now.
The actions themselves run through apps.workspace.staff_tools.perform, which keeps the caps and the dry-run previews.
"""
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from apps.market_data.models import AcquisitionRun, ExtractedMenu, VenueReview
from apps.market_data.services import backfill as review_backfill
from apps.market_synthesis.models import SynthesisRun
from apps.restaurants.models import Restaurant
from apps.review_analysis.services import runner as review_runner
from apps.workspace.models import Feedback
from apps.market_data.services.menu_upload import limit as upload_limit
from apps.workspace.report_chain import DEFAULTS as CHAIN


def owners(restaurant):
    return [m.user for m in restaurant.organization.memberships.select_related("user")]


def facts(restaurant):
    """The numbers behind the hints: {venue, competitors, menu_items, reviews_90d, run, synthesis, ...}."""
    venue = restaurant.venue
    out = {"venue": venue, "competitors": 0, "competitor_menus": 0, "competitor_priced_menus": 0,
           "menu_items": 0, "menu_priced_items": 0, "menu_price_pct": 0, "menu_origin": "",
           "reviews_90d": 0, "reviews_total": 0, "run": None, "synthesis": None}
    out["run"] = restaurant.acquisition_runs.filter(kind=AcquisitionRun.Kind.FULL).order_by("-id").first()
    if venue is None:
        return out
    competitor_venues = review_runner.competitors_for_restaurant(restaurant, usable_only=False)
    out["competitors"] = len(competitor_venues)
    for competitor in competitor_venues:
        competitor_menu = ExtractedMenu.current_for(competitor, usable_only=True)
        if competitor_menu is None:
            continue
        out["competitor_menus"] += 1
        if competitor_menu.items.filter(price_min__isnull=False).exists():
            out["competitor_priced_menus"] += 1
    menu = ExtractedMenu.current_for(venue, usable_only=True)
    if menu:
        out["menu_items"], out["menu_origin"] = menu.items.count(), menu.origin or "website"
        out["menu_priced_items"] = menu.items.filter(price_min__isnull=False).count()
        out["menu_price_pct"] = round(out["menu_priced_items"] / out["menu_items"] * 100) if out["menu_items"] else 0
    since = timezone.now() - timedelta(days=90)
    reviews = VenueReview.objects.filter(venue=venue).exclude(text="")
    out["reviews_90d"], out["reviews_total"] = reviews.filter(published_at__gte=since).count(), reviews.count()
    out["synthesis"] = SynthesisRun.objects.filter(subject=venue).order_by("-created_at").first()
    return out


def _hint(tone, text):
    return {"tone": tone, "text": text}


def actions(restaurant, f):
    """Action cards: key, title, description, cost, confirm (None = no prompt), hint. `key` is the perform() name."""
    has_venue, wanted = f["venue"] is not None, CHAIN["MIN_SUBJECT_REVIEWS"]
    thin = has_venue and f["reviews_90d"] < wanted
    run = f["run"]
    cards = [
        {"key": "preview", "title": "Preview the work", "cost": "free", "confirm": None,
         "description": "Shows the planned AI calls and caps for menu matching, review analysis and a backfill. Makes no calls and changes nothing. Use it before any paid button.",
         "hint": _hint("ok", "Safe to run any time.")},
        {"key": "refresh", "title": "Refresh market data", "cost": "paid", "confirm": "Refresh market data? This makes paid provider requests.",
         "description": "Starts a new data run: finds competitors, reads their sites, menus and reviews. Use when the competitor list or menus look stale or the customer's run failed.",
         "hint": _hint("warn", "No full run yet. The customer may not have started Competitive Analysis; start one from their account instead.") if run is None else
                 _hint("ok", f"Latest run: {run.status}" + (f", stage {run.report_stage}" if run.report_stage else "") + f", {(run.started_at or run.finished_at or timezone.now()):%b %-d}.")},
        {"key": "backfill-reviews", "title": "Backfill reviews", "cost": "paid", "confirm": "Backfill this restaurant's reviews with text? One paid Outscraper request, capped.",
         "description": f"One paid request for this restaurant's recent Google reviews with text (up to {settings.MARKET_DATA.get('BACKFILL_MAX_REVIEWS', 200)}). Use when the report says there are too few reviews.",
         "hint": _hint("warn", f"Only {f['reviews_90d']} reviews with text in the last 90 days (the report wants {wanted}). A backfill is worth it.") if thin else
                 _hint("ok", f"{f['reviews_90d']} reviews with text in the last 90 days: enough. A backfill is not needed.") if has_venue else _hint("warn", "No linked venue yet.")},
        {"key": "match", "title": "Match menus to ingredients", "cost": "free", "confirm": None,
         "description": "Matches every menu item to the ingredient list with code. No AI. Run it first after any menu change; the AI step only handles what it cannot match.",
         "hint": _hint("warn", "No menu on file yet.") if has_venue and f["menu_items"] == 0 else _hint("ok", f"{f['menu_items']} menu items on file ({f['menu_origin']}).") if has_venue else _hint("warn", "No linked venue yet.")},
        {"key": "menu-ai", "title": "Menu AI pass", "cost": "paid", "confirm": "Queue the menu AI pass? Paid, capped.",
         "description": "Asks the model only about menu items the code could not match. Capped, and an item is never sent twice for the same text.",
         "hint": _hint("ok", "Run Preview to see how many calls it needs.")},
        {"key": "reviews", "title": "Review analysis", "cost": "paid", "confirm": "Queue a review analysis? Paid, capped. Run Preview first.",
         "description": "Reads every stored review once and compares this restaurant with its competitors. Reviews already read are reused. Run before the standout findings.",
         "hint": _hint("warn", "No competitors yet. Refresh market data first.") if has_venue and f["competitors"] == 0 else _hint("ok", f"{f['competitors']} competitors.") if has_venue else _hint("warn", "No linked venue yet.")},
        {"key": "synthesis-preview", "title": "Standout findings: preview", "cost": "free", "confirm": None,
         "description": "Builds the data pack the findings read and shows its size against the limit. No call.",
         "hint": _hint("ok", "Use before the run to be sure the pack fits.")},
        {"key": "synthesis-open", "title": "Standout findings: run", "cost": "paid", "confirm": "Queue the standout findings? One paid call, capped.",
         "description": "One call that writes the \"What stood out\" cards on the report. Identical data and prompt are never sent twice. To tune the prompt itself, use the Prompt lab instead.",
         "hint": _hint("ok", f"Last run: {f['synthesis'].status}, {f['synthesis'].created_at:%b %-d}.") if f["synthesis"] else _hint("warn", "Never run for this restaurant.")},
        {"key": "all", "title": "Run the whole analysis", "cost": "paid", "confirm": "Match menus, queue the menu AI pass and a review analysis? Paid, capped.",
         "description": "Matches menus, then queues the menu AI pass and review analysis. Everything stays capped.",
         "hint": _hint("ok", "Same as pressing the buttons above in order.")},
    ]
    return cards


def row(restaurant):
    f = facts(restaurant)
    flags = []
    if f["venue"] is None:
        flags.append("no linked venue")
    else:
        if f["menu_items"] < upload_limit("MIN_ITEMS"):
            flags.append("menu missing or thin")
        if f["menu_items"] and f["menu_price_pct"] < 75:
            flags.append("pricing incomplete")
        if f["competitors"] and f["competitor_priced_menus"] < min(3, f["competitors"]):
            flags.append("few priced competitor menus")
        if f["reviews_90d"] < CHAIN["MIN_SUBJECT_REVIEWS"]:
            flags.append("few recent reviews")
    run = f["run"]
    if run and run.status in ("failed", "blocked"):
        flags.append(f"run {run.status}")
    if run and run.report_stage == "needs_menu":
        flags.append("waiting on menu upload")
    return {"restaurant": restaurant, "owners": owners(restaurant), "facts": f, "flags": flags}


def list_rows():
    restaurants = Restaurant.objects.select_related("organization", "venue").order_by("-created_at")
    return [row(r) for r in restaurants]


def feedback_for(restaurant, limit=10):
    return Feedback.objects.filter(organization=restaurant.organization)[:limit]
