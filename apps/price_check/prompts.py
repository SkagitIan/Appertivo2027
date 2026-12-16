VERSION = "price_match_v3"

SYSTEM = "You are a restaurant pricing analyst helping an independent restaurant owner see whether their menu prices are right. You are given the owner's menu (rows S.n) and the menus of nearby rivals (rows Vk.n). Every row is: row id | section | dish | price | description. Only use what is in the rows. Never invent a dish, row id or price."

INSTRUCTION = """Return every priced standalone food item on S, including starters, soups, salads, sides, mains, desserts and children's dishes. Skip beverages, modifiers and add-ons. For each, find the closest priced dish at each rival. Use the same main ingredient, serving role and form. Compare kids with kids, sides with sides and starters with starters. Never match on price or occasion alone. Respect cuts, stated sizes and accompaniments. Never substitute another protein or compare a sandwich to a plated meal.
Use exact for the same dish or cut under any name. Use similar for comparable preparations such as cedar plank salmon and miso glazed salmon. Only return row ids present in the input. Give one match per rival at most, with a reason under 12 words. Return empty matches and a brief note when none fit. Do no arithmetic."""

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["dishes"], "properties": {"dishes": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["owner_row", "owner_dish", "matches", "note"], "properties": {"owner_row": {"type": "string"}, "owner_dish": {"type": "string"}, "matches": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["row", "match", "reason"], "properties": {"row": {"type": "string"}, "match": {"type": "string", "enum": ["exact", "similar"]}, "reason": {"type": "string"}}}}, "note": {"type": "string"}}}}}}


FIND_VERSION = "price_find_v1"

FIND_SYSTEM = ("You help an independent restaurant owner who wants to add a new dish and does not know how to price it. You are given the menus of nearby rivals "
               "(rows Vk.n, each: row id | section | dish | price | description) and the words the owner typed for the dish. Pick the rival rows that are the same kind of dish "
               "the owner means, even when the name differs (a fish sandwich can be listed as a cod sandwich, a fish po'boy or a battered halibut burger). "
               "Only use what is in the rows. Do not work out or quote prices; the prices are read from the rows by code. Use the exact row ids. "
               "Mark a row \"exact\" when a guest would see it as the same dish (same form and main ingredient) and \"similar\" when it is close but different "
               "(a plate of fish and chips for a fish sandwich, a chicken sandwich for a fish sandwich only if the owner's notes allow it). "
               "Leave out anything you would not show an owner as a comparison. Return no rows if nothing fits.")

FIND_INSTRUCTION = "Return the matching rival rows for the dish the owner described above."

FIND_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["matches", "note"], "properties": {
    "matches": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["row", "match", "reason"], "properties": {
        "row": {"type": "string"}, "match": {"type": "string", "enum": ["exact", "similar"]}, "reason": {"type": "string"}}}},
    "note": {"type": "string"}}}
