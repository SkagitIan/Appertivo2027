"""Dining-trend tags for menu items: one text-only AI call per extracted menu.

The call sees only item names, sections, descriptions and listed ingredients (never images or pages),
so it is far cheaper than extraction. A menu is tagged once per TAG_VERSION; a cached menu from an
earlier run gets tagged on the next run without being re-extracted.
"""
from django.conf import settings
from django.utils import timezone

from apps.ai_engine.services.gateway import AIGateway

TAG_VERSION = 1

# key: (label, what counts). The scorecard shows these as the dining-trend columns.
TAGS = {
    "wood_fired": ("Wood-fired & smoked", "cooked over wood or charcoal, wood-fired oven, smoked or barbecued as the main method (not a smoked garnish such as bacon)"),
    "shellfish": ("Shellfish", "oysters, clams, mussels, crab, scallops, shrimp or prawns as a main component"),
    "comfort_food": ("Comfort food", "hearty, homestyle classics: mac and cheese, pot pie, meatloaf, fried chicken, pot roast, chili, grilled cheese, casseroles"),
    "farm_seasonal": ("Farm & seasonal", "names a farm, producer or season, or says seasonal, heirloom, organic or foraged"),
    "global_flavors": ("Global flavors", "the dish itself is from or built on a non-American cuisine (Korean, Thai, Indian, Japanese, Mexican, Mediterranean...), not just one accent sauce"),
    "plant_based": ("Plant-based", "vegetarian or vegan as served, or a meat substitute"),
    "gluten_free": ("Gluten-free", "marked gluten-free or GF, or offered gluten-free"),
    "brunch": ("Brunch", "breakfast or brunch dishes: eggs benedict, omelets, pancakes, french toast, waffles (not waffle fries)"),
    "shareable": ("Shareables", "meant for the table: platters, boards, towers, family-style or explicitly for sharing"),
    "happy_hour": ("Happy hour", "listed on a happy hour menu or at a happy hour price"),
    "kids": ("Kids' menu", "on a kids' or children's menu"),
    "spicy": ("Spicy", "described or marked as spicy or hot (chili heat)"),
    "scratch_made": ("Made in-house", "says house-made, homemade, scratch-made or made in-house"),
}

TAG_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["items"],
    "properties": {
        "items": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["index", "tags"],
            "properties": {
                "index": {"type": "integer"},
                "tags": {"type": "array", "items": {"type": "string", "enum": list(TAGS)}},
            },
        }},
    },
}


def tag_prompt(items):
    guide = "\n".join(f"- {key}: {text}" for key, (_, text) in TAGS.items())
    lines = []
    for index, item in enumerate(items):
        parts = [item.name, f"[{item.category}]" if item.category else "", item.description or "",
                 ("ingredients: " + ", ".join(item.ingredients_explicit)) if item.ingredients_explicit else ""]
        lines.append(f"{index}. " + " | ".join(part for part in parts if part)[:400])
    return f"""Tag each restaurant menu item with the dining-trend tags that clearly apply. Use only what the item's own text says; do not guess from the restaurant's name or style. Most items get no tags or one; leave an item out when no tag applies. Drinks get no tags.

TAGS
{guide}

ITEMS (index. name | [menu section] | description | ingredients)
""" + "\n".join(lines)


def needs_tags(menu):
    return menu.tags_version < TAG_VERSION and menu.items.exists()


def tag_menu(menu, run, *, gateway=None):
    """Tag every item of `menu`. Returns (tagged item count, request id). Raises on provider errors."""
    items = list(menu.items.all().order_by("pk"))
    result = (gateway or AIGateway()).generate(
        tag_prompt(items), task_category="low_cost", response_schema=TAG_SCHEMA,
        provider=settings.MARKET_DATA["MENU_TAG_PROVIDER"] or None, model=settings.MARKET_DATA["MENU_TAG_MODEL"] or None,
        max_output_tokens=settings.MARKET_DATA["MENU_TAG_MAX_OUTPUT_TOKENS"], timeout=settings.MARKET_DATA["MENU_AI_TIMEOUT"],
        organization=run.organization, restaurant=run.restaurant, user=run.initiated_by,
    )
    payload = result.get("structured_output") or {}
    by_index = {}
    for row in payload.get("items") or [] if isinstance(payload, dict) else []:
        if isinstance(row, dict) and isinstance(row.get("index"), int) and 0 <= row["index"] < len(items):
            by_index[row["index"]] = [tag for tag in dict.fromkeys(row.get("tags") or []) if tag in TAGS]
    for index, item in enumerate(items):
        item.tags = by_index.get(index, [])
    type(items[0]).objects.bulk_update(items, ["tags"]) if items else None
    menu.tags_version, menu.tags_request_id, menu.tagged_at = TAG_VERSION, result.get("request_id", "")[:64], timezone.now()
    menu.save(update_fields=["tags_version", "tags_request_id", "tagged_at"])
    return sum(1 for item in items if item.tags), result.get("request_id", "")
