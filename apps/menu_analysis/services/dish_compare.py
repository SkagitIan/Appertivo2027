"""Menu price check: for each main-course dish of the subject, the comparable dishes at like-for-like peers and where the price sits.

Code only, no AI. A comparison is only as good as the match, so every row says which peer dishes it used and how many peers had one.
It reports what is observed (a price sits above or below the peers' median) and never says a price should change.
"""
from decimal import Decimal
from statistics import median

from apps.menu_analysis.models import Ingredient

MIN_PEERS_FOR_POSITION = 3  # strong matches at this many peers before saying where a price sits
STRONG_OVERLAP = 0.5  # share of the two dishes' meats and fish that is the same
IN_LINE = Decimal("0.10")  # within 10% of the peer median counts as in line
PROTEIN_CATEGORIES = (Ingredient.Category.PROTEIN, Ingredient.Category.SEAFOOD)


FORMS = (("burger", ("burger",)), ("sandwich", ("dip", "sandwich", "melt", "po'boy", "wrap", "sub ", "reuben")),
         ("pasta", ("pasta", "mac ", "mac &", "spaghetti", "linguine", "fettuccine", "ravioli", "lasagna", "gnocchi")),
         ("fried", ("& chips", "and chips", "fried", "breaded", "tenders", "wings")), ("salad", ("salad", "bowl")),
         ("tacos", ("taco", "burrito", "quesadilla", "nachos")), ("pizza", ("pizza", "flatbread")), ("soup", ("soup", "chowder", "stew")))


def _form(name, section):
    """A dish only compares with dishes of the same form: a burger with burgers, a steak plate with steak plates."""
    text = f"{name} {section}".lower() + " "
    for form, words in FORMS:
        if any(word in text for word in words):
            return form
    return "plate"


def _proteins(item, protein_names):
    return {name for name in item["ingredients"] if name in protein_names}


def _price(item):
    return None if item["price"] is None else Decimal(item["price"])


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
            out.append({"name": item["name"], "section": item["section"], "description": item["description"], "price": _price(item), "proteins": proteins, "form": _form(item["name"], item["section"])})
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
        matches, per_peer = [], {}
        for venue in peers:
            for other in peer_dishes[venue.pk]:
                overlap = _overlap(dish["proteins"], other["proteins"])
                if overlap == 0 or dish["form"] != other["form"]:
                    continue
                strength = "strong" if overlap >= STRONG_OVERLAP else "loose"
                matches.append({"venue": venue.name, "name": other["name"], "price": other["price"], "strength": strength, "shared": sorted(dish["proteins"] & other["proteins"])})
                if strength == "strong" and other["price"] is not None:
                    per_peer.setdefault(venue.pk, []).append(other["price"])
        matches.sort(key=lambda m: (m["strength"] != "strong", m["price"] is None, m["venue"]))
        peer_prices = [median(prices) for prices in per_peer.values()]  # one price per peer, so a peer with many steaks doesn't dominate
        row = {"name": dish["name"], "section": dish["section"], "description": dish["description"], "price": dish["price"], "proteins": sorted(dish["proteins"]),
               "matches": matches[:12], "peers_with_match": len(peer_prices), "low": None, "median": None, "high": None, "position": None, "gap": None, "gap_abs": None}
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
            "compared": sum(1 for r in rows if r["status"] == "compared"), "not_compared": sum(1 for r in rows if r["status"] != "compared"), "min_peers": MIN_PEERS_FOR_POSITION}
