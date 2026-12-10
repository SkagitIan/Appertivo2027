"""Price ladder across a market's main-course food: where venues cluster, where nobody is, and each venue's anchor items. Code only."""
from decimal import Decimal
from statistics import median

BAND = 5  # dollars
ANCHOR_SHARE = Decimal("0.85")  # an item within 15% of the venue's top price counts as an anchor-priced item
MIN_PRICED = 3


def _prices(items):
    return sorted(Decimal(i["price"]) for i in items or [] if i["price"] and i["main"] and not i["drink"])


def price_topology(items_by_venue, subject):
    """items_by_venue maps Venue -> menu_items list (or None). Returns {venues, bands}; venues without enough prices are listed as unpriced."""
    venues, ladders = [], {}
    for venue, items in items_by_venue.items():
        prices = _prices(items)
        if len(prices) < MIN_PRICED:
            venues.append({"venue": venue.name, "venue_id": venue.pk, "role": "subject" if venue == subject else "competitor", "priced_main_items": len(prices), "enough": False})
            continue
        top = prices[-1]
        ladders[venue] = prices
        venues.append({"venue": venue.name, "venue_id": venue.pk, "role": "subject" if venue == subject else "competitor", "priced_main_items": len(prices), "enough": True,
                       "min": f"{prices[0]:.2f}", "median": f"{median(prices):.2f}", "max": f"{top:.2f}",
                       "items_within_15_percent_of_max": sum(1 for p in prices if p >= top * ANCHOR_SHARE)})
    bands = []
    if ladders:
        low = int(min(p[0] for p in ladders.values()) // BAND) * BAND
        high = int(max(p[-1] for p in ladders.values()) // BAND) * BAND
        for start in range(low, high + BAND, BAND):
            row = {"from": start, "to": start + BAND, "subject_items": 0, "competitor_items": 0, "competitor_venues": 0}
            for venue, prices in ladders.items():
                n = sum(1 for p in prices if start <= p < start + BAND)
                if venue == subject:
                    row["subject_items"] = n
                else:
                    row["competitor_items"] += n
                    row["competitor_venues"] += 1 if n else 0
            bands.append(row)
    return {"venues": venues, "bands": bands, "competitors_with_ladder": sum(1 for v in ladders if v != subject)}
