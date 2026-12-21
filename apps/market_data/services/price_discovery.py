"""Derive local searches from a venue and its menu without an extra model call."""
import re

from apps.market_data.models import ExtractedMenu

# These are additional ways to find peers. Unrecognized food and business types
# still participate via the venue's type, actual menu sections and dish names.
FOOD_GROUPS = (
    (r"breakfast|brunch|pancakes?|waffles?|omelettes?|omelets?|frittata|benedict|french toast|scramble|hash", "breakfast and brunch"),
    (r"sushi|sashimi|nigiri|maki", "sushi"),
    (r"tacos?|burritos?|enchiladas?", "taqueria"),
    (r"pizzas?|calzones?", "pizza"),
    (r"ramen|udon", "Japanese noodles"),
    (r"pho|banh mi", "Vietnamese restaurant"),
    (r"biryani|dosa|tikka|tandoori", "Indian restaurant"),
    (r"espresso|latte|cappuccino", "coffee shop"),
    (r"croissants?|pastries|pastry|bakery", "bakery"),
    (r"bbq|barbecue|barbeque|brisket", "barbecue"),
    (r"meatloaf|pot roast|biscuits? (and|&) gravy|chicken (and|&) dumplings|comfort food", "comfort food"),
    (r"sandwiches|sandwich|panini|reuben", "sandwiches"),
)


def groups(subject, lanes):
    """Return (label, search, dish examples) in descending menu prevalence."""
    menu = ExtractedMenu.current_for(subject, usable_only=True)
    if not menu:
        return []
    patterns = [(re.compile(rf"\b(?:{pattern})\b", re.I), name, name) for pattern, name in FOOD_GROUPS]
    patterns.extend((re.compile(r"\b(?:" + "|".join(map(re.escape, words)) + r")s?\b", re.I), label, query)
                    for words, label, query in lanes)
    dishes, sections = {}, {}
    for name, section in menu.items.order_by("pk").values_list("name", "category"):
        if re.search(r"\b(modifiers?|extras?|add.ons?|toppings?|sides?)\b", section, re.I):
            continue
        for pattern, label, query in patterns:
            if pattern.search(f"{section} {name}"):
                dishes.setdefault((label, query), []).append(name)
        sections.setdefault(section.strip(), []).append(name)
    ranked = sorted(dishes.items(), key=lambda pair: -len(pair[1]))
    # One special on a large menu shouldn't define the restaurant's cuisine.
    minimum = min(3, 1 + sum(map(len, sections.values())) // 20)
    results = [(label, query, names[:4]) for (label, query), names in ranked if len(set(names)) >= minimum]
    # Keep space for specialties outside the vocabulary above, including
    # cuisines with non-English menus. Avoid prices and URLs in search terms.
    fallback = []
    for section, names in sorted(sections.items(), key=lambda pair: -len(pair[1])):
        if re.search(r"\b(sides?|drinks?|beverages?|libations?|cocktails?|wine|beer|sauces?)\b", section, re.I):
            continue
        candidates = [" ".join(re.sub(r"[^\w' -]", " ", name).split()) for name in names if "http" not in name.lower()]
        candidates = [name for name in candidates if 3 <= len(name) <= 48 and not name[0].isdigit()]
        if candidates:
            dish = min(candidates, key=lambda name: abs(len(name.split()) - 2))
            fallback.append((section or dish, f"restaurants serving {dish}", names[:4]))
    return results[:5] + fallback[:3] + results[5:]


def queries(subject, profile, extra):
    terms = [query for _, query, _ in profile]
    primary = subject.primary_type or ""
    types = (subject.places_normalized or {}).get("types") or []
    specific = [t.replace("_", " ") for t in types if t and t != "restaurant" and
                (t.endswith("_restaurant") or t in {"cafe", "bakery", "diner", "bar", "coffee_shop",
                                                    "bar_and_grill", "steak_house", "pub", "ice_cream_shop"})]
    if primary and primary not in {"restaurant", "establishment", "food", "point_of_interest"}:
        specific.insert(0, primary.replace("_", " "))
    specific = list(dict.fromkeys(specific))
    # Start with the leading menu signal, then the business type, then diversify.
    return list(dict.fromkeys(terms[:1] + specific[:2] + terms[1:] + extra))[:10] or ["restaurants"]


def rank(candidate, local_miles):
    distance = candidate["distance"] if candidate["distance"] is not None else 10**9
    # Keep local options ahead of distant places even if those appeared more often.
    band = int(distance / max(1, local_miles * 1609.344))
    return band, -len(candidate["queries"]), distance
