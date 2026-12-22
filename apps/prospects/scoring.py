"""Deterministic prospect fit and data-quality scoring from stored Appertivo data."""
import re

from django.utils import timezone

from apps.market_data.models import ExtractedMenu, MenuItem, SearchResult, Venue, VenueReview, WebPage
from apps.market_data.services.email_addresses import index_venue_emails


SCORE_VERSION = 1
COMMUNITY_TERMS = (
    "community", "fundraiser", "fund-raiser", "charity", "nonprofit", "school", "sponsor", "donat",
    "local farm", "farmers market", "farmers' market", "festival", "neighborhood", "volunteer", "benefit",
    "live music", "local artist", "food bank", "community event", "giving back",
)
INDEPENDENT_TERMS = ("locally owned", "family owned", "independent", "owner operated", "chef owned", "chef-owned", "locally operated")
CHAIN_TERMS = ("franchise", "franchising", "locations nationwide", "locations across", "corporate office", "our locations")


def _norm(value):
    return re.sub(r"[^a-z0-9]+", " ", (value or "").casefold()).strip()


def _site_text(venue):
    pages = list(WebPage.objects.filter(venue=venue).only("url", "title", "markdown", "kind"))
    search = list(SearchResult.objects.filter(venue=venue).only("link", "title", "snippet"))
    chunks = [f"{page.url} {page.title} {page.markdown}" for page in pages]
    chunks += [f"{row.link} {row.title} {row.snippet}" for row in search]
    return pages, search, "\n".join(chunks).casefold()


def _menu_history(venue):
    menus = list(
        ExtractedMenu.objects.filter(
            venue=venue,
            status__in=[ExtractedMenu.Status.COMPLETE, ExtractedMenu.Status.PARTIAL],
        ).order_by("-extracted_at", "-pk")[:5]
    )
    histories = []
    for menu in menus:
        names = {
            _norm(name)
            for name in MenuItem.objects.filter(menu=menu).values_list("name", flat=True)
            if _norm(name)
        }
        histories.append((menu, names))
    changes = []
    for newer, older in zip(histories, histories[1:]):
        new_items, old_items = newer[1], older[1]
        union = new_items | old_items
        if not union:
            continue
        changed = 1 - (len(new_items & old_items) / len(union))
        changes.append({
            "from": older[0].extracted_at.isoformat(),
            "to": newer[0].extracted_at.isoformat(),
            "changed_pct": round(changed * 100, 1),
            "new_items": len(new_items - old_items),
            "removed_items": len(old_items - new_items),
        })
    average = sum(row["changed_pct"] for row in changes) / len(changes) if changes else None
    return histories, changes, average


def _component(score, maximum, evidence):
    return {"score": int(max(0, min(score, maximum))), "max": maximum, "evidence": evidence[:6]}


def score_venue(venue: Venue, *, index_emails=True):
    """Return stable JSON-safe scores without provider calls.

    Independence and community activity are signals, not claims of fact. The
    evidence list is kept with the score so a human can see why a venue ranked.
    """
    if index_emails:
        index_venue_emails(venue)
    pages, search, text = _site_text(venue)
    menus, menu_changes, average_change = _menu_history(venue)
    current = ExtractedMenu.current_for(venue, usable_only=True)
    current_items = MenuItem.objects.filter(menu=current) if current else MenuItem.objects.none()
    item_count = current_items.count()
    priced_count = current_items.filter(price_min__isnull=False).count()
    reviews = VenueReview.objects.filter(venue=venue)
    recent_review = reviews.filter(published_at__isnull=False).order_by("-published_at").first()
    emails = list(venue.website_emails.all())

    identity_evidence = []
    identity = 0
    if venue.name:
        identity += 3
    if venue.address:
        identity += 4
        identity_evidence.append("street address stored")
    if venue.city:
        identity += 3
    if venue.website:
        identity += 4
        identity_evidence.append("official website stored")
    if venue.business_status:
        identity += 2
    if venue.places_has_details:
        identity += 4
        identity_evidence.append("Google Places details stored")

    website = min(15, (5 if pages else 0) + min(4, len(pages)) + (3 if any(page.kind == "about" for page in pages) else 0) + (3 if any(page.kind == "events" for page in pages) else 0))
    website_evidence = [f"{len(pages)} stored website page{'s' if len(pages) != 1 else ''}"] if pages else []
    if any(page.kind == "events" for page in pages):
        website_evidence.append("events page stored")
    if any(page.kind == "about" for page in pages):
        website_evidence.append("about/story page stored")

    menu_score = 0
    menu_evidence = []
    if current:
        menu_score += 10
        menu_evidence.append(f"{item_count} current menu item{'s' if item_count != 1 else ''}")
        if item_count >= 8:
            menu_score += 5
        if priced_count:
            menu_score += 3
            menu_evidence.append(f"{priced_count} priced menu items")
        if current.extracted_at and (timezone.now() - current.extracted_at).days <= 90:
            menu_score += 2
            menu_evidence.append("menu extracted within 90 days")

    history_score = 0
    history_evidence = []
    if len(menus) >= 2:
        history_score += 5
        history_evidence.append(f"{len(menus)} menu snapshots stored")
        if average_change is not None:
            history_score += round(min(5, average_change / 10))
            history_evidence.append(f"average menu change {average_change:.0f}%")
    elif current:
        history_score += 3
        history_evidence.append("one menu snapshot stored; change history unknown")

    market_score = 0
    market_evidence = []
    review_count = reviews.count()
    if review_count:
        market_score += 8
        market_evidence.append(f"{review_count} stored review{'s' if review_count != 1 else ''}")
    if recent_review and recent_review.published_at and (timezone.now() - recent_review.published_at).days <= 365:
        market_score += 4
        market_evidence.append("review activity within the last year")
    places = venue.places_normalized or {}
    if places.get("rating") is not None:
        market_score += 2
    if places.get("user_rating_count"):
        market_score += 2
        market_evidence.append("Places rating and count stored")
    if search:
        market_score += 2
        market_evidence.append(f"{len(search)} stored search result{'s' if len(search) != 1 else ''}")
    if venue.social_profiles.exists():
        market_score += 2
        market_evidence.append("social profile links stored")

    contact_score = min(15, min(8, len({email.address for email in emails if email.usable}) * 4) + min(4, venue.social_profiles.count() * 2) + (3 if venue.website else 0))
    contact_evidence = []
    usable_emails = sorted({email.address for email in emails if email.usable})
    if usable_emails:
        contact_evidence.append(f"{len(usable_emails)} usable website email{'s' if len(usable_emails) != 1 else ''}")
    if len(emails) > len(usable_emails):
        contact_evidence.append(f"{len(emails) - len(usable_emails)} non-contactable referenced email{'s' if len(emails) - len(usable_emails) != 1 else ''} retained")

    quality = {
        "identity": _component(identity, 20, identity_evidence),
        "website": _component(website, 15, website_evidence),
        "menu": _component(menu_score, 20, menu_evidence),
        "menu_history": _component(history_score, 10, history_evidence),
        "market": _component(market_score, 20, market_evidence),
        "contact": _component(contact_score, 15, contact_evidence),
    }
    quality_score = sum(component["score"] for component in quality.values())

    independent_hits = [term for term in INDEPENDENT_TERMS if term in text]
    chain_hits = [term for term in CHAIN_TERMS if term in text]
    if independent_hits:
        independent_score, independent_assessment = 35, "independence signal found"
        independent_evidence = [f"website/search text mentions {term}" for term in independent_hits]
    elif chain_hits:
        independent_score, independent_assessment = 5, "chain signal found"
        independent_evidence = [f"website/search text mentions {term}" for term in chain_hits]
    else:
        independent_score, independent_assessment = 20, "independence not confirmed"
        independent_evidence = ["no ownership or chain claim found in stored sources"]

    community_hits = [term for term in COMMUNITY_TERMS if term in text]
    community_score = min(30, len(community_hits) * 6)
    community_evidence = [f"stored sources mention {term}" for term in community_hits[:6]]
    if not community_evidence:
        community_evidence = ["no community signal found in stored sources"]

    if average_change is None:
        change_score, change_assessment = (10 if current else 0), "menu-change history unknown"
    else:
        change_score = 10 + round(min(15, average_change / 100 * 15))
        change_assessment = f"average observed menu change {average_change:.0f}%"
    change_evidence = [change_assessment] + ([f"{len(menu_changes)} menu comparison{'s' if len(menu_changes) != 1 else ''} available"] if menu_changes else [])

    local_score = 0
    local_evidence = []
    if venue.city:
        local_score += 4
    if venue.address:
        local_score += 3
    if review_count:
        local_score += 3
        local_evidence.append("local review footprint stored")

    fit = {
        "independence": _component(independent_score, 35, independent_evidence),
        "community": _component(community_score, 30, community_evidence),
        "menu_change": _component(change_score, 25, change_evidence),
        "local_readiness": _component(local_score, 10, local_evidence),
    }
    fit_score = sum(component["score"] for component in fit.values())
    return {
        "version": SCORE_VERSION,
        "quality_score": quality_score,
        "fit_score": fit_score,
        "quality": quality,
        "fit": fit,
        "menu_change": {"snapshots": len(menus), "comparisons": menu_changes, "average_changed_pct": average_change},
        "usable_emails": usable_emails,
        "assessment": {
            "independence": independent_assessment,
            "community": "community signals found" if community_hits else "community activity not confirmed",
            "menu_change": change_assessment,
        },
    }
