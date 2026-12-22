"""Menu price check: for each main-course dish of the subject, the comparable dishes at like-for-like peers and where the price sits.

Code only, no AI. A comparison is only as good as the match, so every row says which peer dishes it used and how many peers had one.
It reports what is observed (a price sits above or below the peers' median) and never says a price should change.
"""
import re
from decimal import Decimal
from statistics import median

from apps.menu_analysis.models import Ingredient

MIN_PEERS_FOR_POSITION = 1  # one matching peer dish is enough to show a pair; the row says how many peers it rests on
THIN_PEERS = 3  # fewer than this is marked thin
STRONG_OVERLAP = 0.67  # share of the two dishes' meats and fish that is the same
PRICE_CLASS = (Decimal("0.5"), Decimal("2.0"))  # a peer dish priced under half or over double yours is a different kind of dish (a $12 lunch bite, a $90 tasting), not a price comparison
IN_LINE = Decimal("0.10")  # within 10% of the peer median counts as in line
PROTEIN_CATEGORIES = (Ingredient.Category.PROTEIN, Ingredient.Category.SEAFOOD)


def match_confidence(peer_count, basis):
    """Describe the strength of a price claim without implying certainty.

    Three or more independent venues support a market comparison. One or two
    venues are useful reference points but should not be written as a market
    median. Exact cut matches receive a small boost only when the sample is
    already broad enough.
    """
    if peer_count >= 5 and basis == "exact":
        return "high", "Five or more venues with the same named cut."
    if peer_count >= 3:
        return "medium", "Three or more venues with a comparable dish."
    if peer_count == 2:
        return "low", "Only two venues had a comparable priced dish."
    if peer_count == 1:
        return "pairwise", "Only one venue had a comparable priced dish."
    return "insufficient", "No comparable priced venue was found."


FORMS = (("burger", ("burger",)), ("sandwich", ("dip", "sandwich", "melt", "po'boy", "wrap", "sub ", "reuben")),
         ("pasta", ("pasta", "mac ", "mac &", "spaghetti", "linguine", "fettuccine", "ravioli", "lasagna", "gnocchi")),
         ("fried", ("& chips", "and chips", "fried", "breaded", "tenders", "wings")), ("salad", ("salad", "bowl")),
         ("tacos", ("taco", "burrito", "quesadilla", "nachos")), ("pizza", ("pizza", "flatbread")), ("soup", ("soup", "chowder", "stew")))


def _form(name, section):
    """A dish only compares with dishes of the same form: a burger with burgers, a steak plate with steak plates."""
    for text in (f"{name} ".lower(), f"{section} ".lower()):  # the dish's own name decides; the menu section only when the name says nothing
        for form, words in FORMS:
            if any(word in text for word in words):
                return form
    return "plate"


CUTS = (("ribeye", ("ribeye", "rib eye", "rib-eye", "cowboy")), ("strip", ("striploin", "strip loin", "new york", "ny strip", "ny steak", "n.y.", "kansas city", "strip steak", "strip")),
        ("filet", ("filet", "tenderloin", "fillet", "chateaubriand")), ("prime rib", ("prime rib", "slow roasted rib", "slow-roasted rib")), ("sirloin", ("sirloin",)),
        ("t-bone", ("t-bone", "porterhouse")), ("flat iron", ("flat iron", "flatiron")), ("hanger", ("hanger", "skirt", "flank")), ("short rib", ("short rib",)),
        ("pork chop", ("pork chop",)))  # only named cuts; "chicken" or "lamb" alone is too generic to count as the same dish


PORTION_RATIO = 0.75  # two steaks whose stated weights differ by more than a quarter are not the same dish


def _ounces(name, description):
    match = re.search(r"(\d+(?:\.\d+)?)\s*(?:-\s*)?(?:oz|ounce)", f"{name} {description or ''}".lower())
    return float(match.group(1)) if match else None


def _portion_ok(a, b):
    """Same size, or a size is not stated on one side (then we cannot tell)."""
    return a is None or b is None or min(a, b) / max(a, b) >= PORTION_RATIO


def _cut(name):
    """The specific cut or dish the name says (ribeye, filet...), or '' for a generic dish such as 'Steak Dinner'."""
    text = name.lower()
    for cut, words in CUTS:
        if any(word in text for word in words):
            return cut
    return ""


def _proteins(item, protein_names):
    return {name for name in item["ingredients"] if name in protein_names}


def _price(item):
    return None if item["price"] is None or Decimal(item["price"]) <= 0 else Decimal(item["price"])  # a $0 price is a missing price, never a divisor


def _overlap(a, b):
    return len(a & b) / len(a | b) if a and b else 0


def _dishes(items, protein_names):
    """Main-course dishes with at least one meat or fish ingredient: [{name, section, description, price, proteins}]."""
    out = []
    for item in items or []:
        if not item["main"] or item["drink"]:
            continue
        proteins = _proteins(item, protein_names)
        if proteins:
            out.append({"name": item["name"], "section": item["section"], "description": item["description"], "price": _price(item), "proteins": proteins, "form": _form(item["name"], item["section"]), "cut": _cut(item["name"]), "ounces": _ounces(item["name"], item["description"])})
    return out


def _position(price, peer_median):
    if price is None or peer_median is None or peer_median == 0:
        return None
    if abs(price - peer_median) / peer_median <= IN_LINE:
        return "in_line"
    return "above" if price > peer_median else "below"


def price_check(subject, peers, *, items_for):
    """`items_for(venue)` returns the venue's menu items (api.menu_items) or None. Returns the comparison, JSON-safe except Decimals."""
    protein_names = set(Ingredient.objects.filter(category__in=PROTEIN_CATEGORIES).values_list("name", flat=True))
    mine_items = items_for(subject)
    mine = _dishes(mine_items, protein_names)
    peer_rows, peer_dishes = [], {}
    for venue in peers:
        items = items_for(venue)
        dishes = _dishes(items, protein_names)
        peer_dishes[venue.pk] = dishes
        peer_rows.append({"venue": venue.name, "has_menu": items is not None, "main_dishes": len(dishes), "priced_main_dishes": sum(1 for d in dishes if d["price"] is not None)})
    rows = []
    for dish in mine:
        matches, per_peer, exact_peer = [], {}, {}
        for venue in peers:
            for other in peer_dishes[venue.pk]:
                overlap = _overlap(dish["proteins"], other["proteins"])
                if overlap == 0 or dish["form"] != other["form"] or not _portion_ok(dish["ounces"], other["ounces"]):
                    continue
                if dish["price"] is not None and other["price"] is not None and not (PRICE_CLASS[0] <= other["price"] / dish["price"] <= PRICE_CLASS[1]):
                    continue
                exact = bool(dish["cut"]) and dish["cut"] == other["cut"]
                strength = "exact" if exact else ("strong" if overlap >= STRONG_OVERLAP or dish["form"] != "plate" else "loose")  # a burger or a dip matches on any shared meat
                matches.append({"venue": venue.name, "name": other["name"], "price": other["price"], "strength": strength, "shared": sorted(dish["proteins"] & other["proteins"])})
                if other["price"] is not None:
                    if exact:
                        exact_peer.setdefault(venue.pk, []).append(other["price"])
                    if strength != "loose":
                        per_peer.setdefault(venue.pk, []).append(other["price"])
        matches.sort(key=lambda m: (m["strength"] != "exact", m["strength"] != "strong", m["price"] is None, m["venue"]))
        # Exact matches (same cut) win when enough peers have one; otherwise the broader like-for-like match is used and labeled.
        exact_prices = [median(prices) for prices in exact_peer.values()]
        if len(exact_prices) >= MIN_PEERS_FOR_POSITION:
            peer_prices, basis = exact_prices, "exact"
            matches = [m for m in matches if m["strength"] == "exact"]
        else:
            peer_prices, basis = [median(prices) for prices in per_peer.values()], "similar"  # one price per peer, so a peer with many steaks doesn't dominate
        confidence, confidence_reason = match_confidence(len(peer_prices), basis)
        row = {"name": dish["name"], "section": dish["section"], "description": dish["description"], "price": dish["price"], "proteins": sorted(dish["proteins"]),
               "basis": basis, "matches": matches[:12], "peers_with_match": len(peer_prices), "low": None, "median": None, "high": None, "position": None, "gap": None, "gap_abs": None,
               "confidence": confidence, "confidence_reason": confidence_reason, "claimable": len(peer_prices) >= 3}
        if dish["price"] is None:
            row["status"] = "no_price"
        elif len(peer_prices) < MIN_PEERS_FOR_POSITION:
            row["status"] = "not_enough_matches"
        else:
            row["status"] = "compared"
            row["low"], row["median"], row["high"] = min(peer_prices), median(peer_prices), max(peer_prices)
            row["position"] = _position(dish["price"], row["median"])
            row["gap"] = dish["price"] - row["median"]
            row["gap_abs"] = abs(row["gap"])
        rows.append(row)
    return {"subject": subject.name, "subject_has_menu": mine_items is not None, "dishes": rows, "peers": peer_rows,
            "peers_with_prices": sum(1 for p in peer_rows if p["priced_main_dishes"]),
            "compared": sum(1 for r in rows if r["status"] == "compared"), "not_compared": sum(1 for r in rows if r["status"] != "compared"), "min_peers": MIN_PEERS_FOR_POSITION, "thin_below": THIN_PEERS}
