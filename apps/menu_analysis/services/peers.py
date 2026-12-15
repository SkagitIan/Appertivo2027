"""Like-for-like peers: which competitors are the same kind of place as the subject. Code only, no AI calls.

Competitor discovery already tags each rival by the occasion it competes for. Here that tag is combined with two stored facts:
how much of the subject's meat and fish also appears on the rival's menu, and how close the Google price level is.
"""
from apps.market_data.models import CompetitorEntry

PRICE_ORDER = {"free": 0, "inexpensive": 1, "moderate": 2, "expensive": 3, "very_expensive": 4}
MIN_PROTEIN_OVERLAP = 0.5
PEER, ADJACENT = "peer", "adjacent"
# Google primary types that name a specific cuisine or format. A rival of another cuisine is adjacent however many meats its menu shares.
OTHER_CUISINES = {"italian", "mexican", "japanese", "chinese", "thai", "indian", "korean", "vietnamese", "french", "spanish", "greek", "mediterranean",
                  "middle_eastern", "pizza", "sushi", "ramen", "pub", "bar", "brewpub", "brewery", "sports_bar", "cafe", "bakery", "diner", "fast_food"}


def cuisine(venue):
    """The specific cuisine or format Google names for the venue, or '' for generic types (restaurant, steak_house, american, seafood...)."""
    kind = (venue.primary_type or "").removesuffix("_restaurant")
    return kind if kind in OTHER_CUISINES else ""


def _proteins(venue):
    from apps.menu_analysis.api import main_protein_names

    return main_protein_names(venue)


def price_rank(venue):
    level = str((venue.places_normalized or {}).get("price_level") or "").replace("PRICE_LEVEL_", "").lower()
    return PRICE_ORDER.get(level)


def occasion_tags(subject):
    """{venue id: occasion tag} from the subject's competitor searches, newest search first."""
    tags = {}
    entries = CompetitorEntry.objects.filter(competitor_set__subject=subject, venue__isnull=False).order_by("-competitor_set__created_at", "rank")
    for entry in entries:
        tags.setdefault(entry.venue_id, entry.occasion)
    return tags


def classify(subject, competitors):
    """{venue id: {tier, why}}: `peer` is the same concept and price band; `adjacent` competes for the same guests another way."""
    tags = occasion_tags(subject)
    mine = _proteins(subject) or set()
    mine_price = price_rank(subject)
    out = {}
    for venue in competitors:
        occasion = tags.get(venue.pk)
        if occasion is None:
            out[venue.pk] = {"tier": PEER, "why": "added by the owner"}
        elif occasion == CompetitorEntry.Occasion.DIRECT:
            out[venue.pk] = {"tier": PEER, "why": "named a direct competitor (same concept and customer)"}
        else:
            label = CompetitorEntry.Occasion(occasion).label.lower()
            theirs = _proteins(venue)
            their_price = price_rank(venue)
            close_price = mine_price is None or their_price is None or abs(mine_price - their_price) <= 1
            same_cuisine = cuisine(venue) in ("", cuisine(subject))
            if occasion == CompetitorEntry.Occasion.DATE_NIGHT and mine and theirs is not None and close_price and same_cuisine:
                overlap = len(mine & theirs) / len(mine)
                if overlap >= MIN_PROTEIN_OVERLAP:
                    out[venue.pk] = {"tier": PEER, "why": f"date-night rival; {overlap * 100:.0f}% of your main proteins are on its menu, similar price band"}
                    continue
                out[venue.pk] = {"tier": ADJACENT, "why": f"competes for {label}; only {overlap * 100:.0f}% of your main proteins are on its menu"}
            else:
                extra = f"; {cuisine(venue).replace('_', ' ')} cuisine" if not same_cuisine else ("; no menu to compare" if theirs is None else "")
                out[venue.pk] = {"tier": ADJACENT, "why": f"competes for {label}{extra}"}
    return out


def peers_of(subject, competitors, tiers=None):
    tiers = tiers if tiers is not None else classify(subject, competitors)
    return [v for v in competitors if tiers.get(v.pk, {}).get("tier") == PEER]
