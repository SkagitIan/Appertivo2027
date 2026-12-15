"""Menu price check (staff experiment): collect competitor menus, then compare dishes. Thin: collection is market_data, comparison is menu_analysis."""
import re

from django.conf import settings

from apps.market_data.services.competitors import MENU_PROMPT_VERSION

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
    # Prefer the set chosen by menu; fall back to the occasion-based set from an earlier report.
    latest = resolved.filter(prompt_version=MENU_PROMPT_VERSION).order_by("-created_at").first() or resolved.order_by("-created_at").first()
    venues = []
    if latest:
        entries = latest.entries.filter(match_status=CompetitorEntry.MatchStatus.MATCHED, venue__isnull=False).select_related("venue").order_by("rank")
        venues = [e.venue for e in entries if choices.get(e.venue_id) != CompetitorChoice.Choice.EXCLUDE and e.venue_id != subject.pk]
    venues = _one_per_chain(venues)[:limit]
    have = {v.pk for v in venues}
    for choice in CompetitorChoice.objects.filter(restaurant=restaurant, choice=CompetitorChoice.Choice.INCLUDE).select_related("venue"):
        if choice.venue_id not in have and choice.venue_id != subject.pk:
            venues.append(choice.venue)
    return venues


def chain_key(venue):
    """The chain a venue belongs to: its first real word ("Anthony's at Cap Sante" and "Anthony's Hearthfire Grill" are one chain)."""
    words = re.findall(r"[a-z0-9]+", venue.name.lower().replace("\u2019", "").replace("'", ""))
    words = [w for w in words if w not in ("the", "a", "an")]
    return words[0] if words and len(words[0]) >= 4 else " ".join(words)


def _one_per_chain(venues):
    """A chain's locations share a menu: count the chain once (the first, strongest-ranked location)."""
    seen, out = set(), []
    for venue in venues:
        key = chain_key(venue)
        if key in seen:
            continue
        seen.add(key)
        out.append(venue)
    return out


def comparison(restaurant):
    """{competitors, tiers, peers, result} from stored data only (no provider calls), or None when the restaurant has no venue yet."""
    subject = restaurant.venue
    if subject is None:
        return None
    competitors = competitors_for(restaurant)
    menu_api.ensure_matched([subject, *competitors])  # a price check collects menus only; matching them to ingredients is free code
    tiers = menu_api.peer_tiers(subject, competitors)
    peers = menu_api.peers_of(subject, competitors, tiers)
    result = menu_api.dish_price_check(subject, peers)
    by_name = {row["venue"]: row for row in result["peers"]}
    roster = []
    for venue in competitors:
        tier = tiers.get(venue.pk, {})
        peer_row = by_name.get(venue.name)
        roster.append({"name": venue.name, "tier": tier.get("tier", ""), "why": tier.get("why", ""), "website": venue.website,
                       "has_menu": peer_row["has_menu"] if peer_row else None, "priced_main_dishes": peer_row["priced_main_dishes"] if peer_row else None})
    roster.sort(key=lambda r: (r["tier"] != "peer", r["name"]))
    return {"competitors": competitors, "tiers": tiers, "peers": peers, "roster": roster, "result": result}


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
