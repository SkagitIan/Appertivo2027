"""The small public surface other apps use to read menu analysis. Nothing else here is imported across apps."""
from apps.menu_analysis.models import DishIngredient, Ingredient
from apps.menu_analysis.services import resolve
from apps.menu_analysis.services.matcher import find_matches, normalize


def _rolled_up(ingredient, by_pk):
    names = []
    while ingredient is not None:
        names.append(ingredient.name)
        ingredient = by_pk.get(ingredient.parent_id)
    return names


def dish_ingredients(venue):
    """{normalized dish name: sorted ingredient names} for the venue's newest menu.

    Parents are included (dungeness crab also gives crab). Inferred links (model guesses) are left out.
    """
    menu = resolve.latest_venue_menu(venue)
    if menu is None:
        return {}
    by_pk = {i.pk: i for i in Ingredient.objects.all()}
    out = {}
    links = DishIngredient.objects.filter(venue_item__menu=menu).exclude(provenance="inferred").select_related("venue_item")
    for link in links:
        names = out.setdefault(normalize(link.venue_item.name), set())
        names.update(_rolled_up(by_pk[link.ingredient_id], by_pk))
    return {key: sorted(value) for key, value in out.items()}


def ingredient_finder():
    """Return a function text -> sorted ingredient names (parents included), for dish or request wording."""
    vocab = resolve.load_lookup()
    by_pk = {i.pk: i for i in Ingredient.objects.all()}

    def find(text):
        names = set()
        for ingredient in find_matches(text, vocab.lookup):
            names.update(_rolled_up(ingredient, by_pk))
        return sorted(names)

    return find


def menu_ingredient_names(venue):
    """Set of ingredient names (parents included) on the venue's newest menu, or None when it has no menu."""
    menu = resolve.latest_venue_menu(venue)
    if menu is None:
        return None
    return {name for names in dish_ingredients(venue).values() for name in names}


def main_protein_names(venue):
    """Meat, poultry, fish and shellfish ingredient names (parents included) on the venue's newest food menu, or None with no menu."""
    names = menu_ingredient_names(venue)
    if names is None:
        return None
    wanted = {Ingredient.Category.PROTEIN, Ingredient.Category.SEAFOOD}
    return set(Ingredient.objects.filter(name__in=names, category__in=wanted).values_list("name", flat=True))


def local_term_groups(venue):
    """The town's local ingredients, favorites and interests: [{title, section, basis, terms, months}]."""
    from apps.menu_analysis.services.regional import local_terms

    return local_terms(venue)


def text_matches_terms(text, terms):
    """True when any of the terms appears in the text as whole words (plurals folded)."""
    from apps.menu_analysis.services.matcher import tokens
    from apps.menu_analysis.services.regional import _has_phrase

    words = tokens(text)
    return any(_has_phrase(words, tokens(term)) for term in terms)


def menu_market_numbers(subject, competitors):
    """Ingredient, category, protein, allergen and price comparison of the subject's menu with its competitors' (free, JSON-safe)."""
    from apps.menu_analysis.services.numbers import market_numbers

    return market_numbers(subject, list(competitors))


def regional_fit(subject, competitors):
    """Local identity, local gaps, seasonality and style fit against the regional profile (free, JSON-safe)."""
    from apps.menu_analysis.services.regional import regional_numbers

    return regional_numbers(subject, list(competitors))


def menu_items(venue, *, drinks=False):
    """The venue's newest menu: [{id, section, name, description, price, ingredients, drink, main}], or None with no menu.

    Drinks are left out unless asked for. `main` is False for starters, sides, desserts and kids items (prices differ in scale).
    """
    from apps.menu_analysis.models import DishIngredient
    from apps.menu_analysis.services.numbers import is_beverage, is_main_course
    from apps.market_data.services.prices import comparison_price

    menu = resolve.latest_venue_menu(venue)
    if menu is None:
        return None
    names = {}
    for link in DishIngredient.objects.filter(venue_item__menu=menu).exclude(provenance="inferred").select_related("ingredient"):
        names.setdefault(link.venue_item_id, []).append(link.ingredient)
    out = []
    for item in menu.items.all().order_by("category", "pk"):
        ingredients = names.get(item.pk, [])
        drink = is_beverage(item, {i.category for i in ingredients})
        if drink and not drinks:
            continue
        price = comparison_price(item)
        out.append({"id": item.pk, "section": item.category, "name": item.name, "description": item.description, "drink": drink, "main": is_main_course(item),
                    "price": None if price is None else f"{price:.2f}", "ingredients": sorted({i.name for i in ingredients})})
    return out


def food_items(venue):
    """The venue's newest menu without drinks, or None with no menu."""
    return menu_items(venue)


def price_topology(subject, competitors):
    """Price ladder of main-course food across the venues: per-venue min/median/max and anchors, and $5 bands (free, JSON-safe)."""
    from apps.menu_analysis.services.topology import price_topology as build

    return build({v: menu_items(v) for v in [subject, *competitors]}, subject)


def dish_mentions(dishes, reviews):
    """{dish id: [review ids]} for reviews whose text names the dish. `dishes` is [(id, name)], `reviews` is [(id, text)]."""
    from apps.menu_analysis.services.mentions import dish_mentions as find

    return find(dishes, reviews)


def normalize_name(text):
    """The form dish names are keyed by in `dish_ingredients`."""
    return normalize(text)


def peer_tiers(subject, competitors):
    """{venue id: {tier: peer|adjacent, why}}: which rivals are the same kind of place as the subject (free, code only)."""
    from apps.menu_analysis.services.peers import classify

    return classify(subject, list(competitors))


def peers_of(subject, competitors, tiers=None):
    from apps.menu_analysis.services.peers import peers_of as pick

    return pick(subject, list(competitors), tiers)


def dish_price_check(subject, peers):
    """The subject's main-course dishes against comparable dishes at like-for-like peers (free, code only; see services/dish_compare.py)."""
    from apps.menu_analysis.services.dish_compare import price_check

    return price_check(subject, list(peers), items_for=menu_items)


def ensure_matched(venues):
    """Free, code-only ingredient matching for venues that have a menu but no matched dishes yet. Returns how many venues it matched."""
    from apps.menu_analysis.models import DishIngredient
    from apps.menu_analysis.services.resolve import resolve_venue_menu

    done = 0
    for venue in venues:
        if not DishIngredient.objects.filter(venue=venue).exists() and resolve_venue_menu(venue) is not None:
            done += 1
    return done
