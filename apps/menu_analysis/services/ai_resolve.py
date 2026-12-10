"""Step 2: ask the AI about dish items the code matcher could not fully resolve.

The model proposes ingredients; code validates every one. Evidence must be a verbatim quote of the
item's text, vocabulary names win over new ones, and unchanged items are never sent twice.
"""
import json
from math import ceil

from django.conf import settings
from django.db import transaction

from apps.market_data.models import ExtractedMenu
from apps.menu_analysis.models import DishIngredient, DishResolution, Ingredient, IngredientAlias
from apps.menu_analysis.prompts import MENU_INGREDIENTS_SYSTEM, PROMPT_VERSION
from apps.menu_analysis.services import resolve
from apps.menu_analysis.services.matcher import MAX_PHRASE_WORDS, normalize, tokens

SCHEMA_VERSION = "1.0"
JUNK_NAMES = {"none", "n a", "na", "unknown", "various", "other", "ingredient", "ingredients", "food", "item", "dish", "meal"}
MAX_INFERRED_PER_ITEM = 6
EVIDENCE_LIMIT = 300
CATEGORIES = [value for value, _ in Ingredient.Category.choices]


class MenuIngredientError(ValueError):
    """The model response failed structural validation; nothing is saved for the batch."""


class MenuAICapExceeded(RuntimeError):
    pass


def _nullable(schema):
    return {"anyOf": [schema, {"type": "null"}]}


SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "items": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "properties": {
                "item_id": {"type": "string"},
                "ingredients": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False,
                    "properties": {
                        "name": {"type": "string"},
                        "provenance": {"type": "string", "enum": ["listed", "described", "inferred"]},
                        "evidence": _nullable({"type": "string"}),
                        "new_category": _nullable({"type": "string", "enum": CATEGORIES}),
                        "parent": _nullable({"type": "string"}),
                    },
                    "required": ["name", "provenance", "evidence", "new_category", "parent"],
                }},
            },
            "required": ["item_id", "ingredients"],
        }},
        "term_aliases": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "properties": {"term": {"type": "string"}, "ingredient": {"type": "string"}},
            "required": ["term", "ingredient"],
        }},
    },
    "required": ["items", "term_aliases"],
}


def _fold(text):
    return normalize(text)


def _source_pieces(item):
    dish = resolve.venue_dish(item)
    return dish, [*dish.described, *dish.listed]


def pending_items(venue):
    """Items of the venue's newest menu that code could not fully resolve and the AI has not seen in this form."""
    menu = resolve.latest_venue_menu(venue)
    if menu is None:
        return []
    rows = DishResolution.objects.filter(venue_item__menu=menu, status__in=[DishResolution.Status.UNRESOLVED, DishResolution.Status.PARTIAL]).select_related("venue_item")
    return [row.venue_item for row in rows if row.ai_checked_hash != row.input_hash]


def plan(venue, *, batch_size=None):
    items = pending_items(venue)
    size = max(1, int(batch_size or settings.MENU_ANALYSIS_BATCH_SIZE))
    return {"items_needing_ai": len(items), "planned_ai_calls": ceil(len(items) / size) if items else 0, "call_cap": settings.MENU_ANALYSIS_MAX_AI_CALLS}


def build_prompt(items, vocab_names, known):
    entries = []
    for item in items:
        dish, _ = _source_pieces(item)
        entries.append({"item_id": str(item.pk), "name": item.name, "category": item.category, "description": item.description,
                        "listed_ingredients": dish.listed, "unresolved_terms": item.resolution.unresolved_terms,
                        "known_matches": known.get(item.pk, [])})
    return json.dumps({"schema_version": SCHEMA_VERSION, "vocabulary": vocab_names, "categories": CATEGORIES, "items": entries}, ensure_ascii=False)


def validate(payload, items):
    """Return ({item_pk: [(name, provenance, evidence, new_category, parent)]}, [(term, ingredient)]) or raise."""
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list) or not isinstance(payload.get("term_aliases"), list):
        raise MenuIngredientError("Response is missing items or term_aliases.")
    by_id = {str(item.pk): item for item in items}
    seen, out = set(), {}
    for record in payload["items"]:
        item_id = record.get("item_id") if isinstance(record, dict) else None
        if item_id not in by_id or item_id in seen or not isinstance(record.get("ingredients"), list):
            raise MenuIngredientError(f"Unknown, repeated or malformed item_id: {str(item_id)[:40]}.")
        seen.add(item_id)
        _, pieces = _source_pieces(by_id[item_id])
        folded_pieces = [_fold(piece) for piece in pieces]
        kept, inferred = [], 0
        for entry in record["ingredients"]:
            if not isinstance(entry, dict) or entry.get("provenance") not in {"listed", "described", "inferred"}:
                raise MenuIngredientError("An ingredient has an invalid provenance.")
            name = _fold(entry.get("name"))
            if not name or name in JUNK_NAMES or len(name.split()) > MAX_PHRASE_WORDS or len(name) > 60:
                continue
            evidence = str(entry.get("evidence") or "").strip()
            if entry["provenance"] == "inferred":
                inferred += 1
                if inferred > MAX_INFERRED_PER_ITEM:
                    continue
                evidence = ""
            elif not evidence or not any(_fold(evidence) in piece for piece in folded_pieces):
                continue  # listed/described claims must quote the menu; never repaired
            category = entry.get("new_category")
            kept.append((name, entry["provenance"], evidence[:EVIDENCE_LIMIT], category if category in CATEGORIES else None, _fold(entry.get("parent")) or None))
        out[by_id[item_id].pk] = kept
    if set(by_id) - seen:
        raise MenuIngredientError(f"Response is missing {len(set(by_id) - seen)} of {len(by_id)} items.")
    aliases = [(str(a.get("term", "")), str(a.get("ingredient", ""))) for a in payload["term_aliases"] if isinstance(a, dict)]
    return out, aliases


def _ingredient_for(name, category, parent_name, vocab):
    """Vocabulary ingredient for `name`, creating an AI-sourced one when a valid category was given."""
    found = vocab.lookup.get(tokens(name))
    if found is not None:
        return found
    if category is None:
        return None
    parent = vocab.lookup.get(tokens(parent_name)) if parent_name else None
    ingredient = Ingredient.objects.create(name=" ".join(tokens(name)), category=category, parent=parent, source="ai")
    vocab.lookup[tokens(name)] = ingredient
    vocab.parent_of[ingredient.pk] = parent.pk if parent else None
    return ingredient


def _apply(venue, items, accepted, aliases, vocab, texts):
    counts = {"links": 0, "new_ingredients": 0, "aliases": 0}
    before = Ingredient.objects.count()
    with transaction.atomic():
        for item in items:
            existing = {link.ingredient_id for link in DishIngredient.objects.filter(venue_item=item)}
            new_links = []
            for name, provenance, evidence, category, parent in accepted.get(item.pk, []):
                ingredient = _ingredient_for(name, category, parent, vocab)
                if ingredient is None or ingredient.pk in existing:
                    continue
                existing.add(ingredient.pk)
                new_links.append((ingredient, provenance, evidence))
            present = {ingredient.pk for ingredient, _, _ in new_links} | {link.ingredient_id for link in DishIngredient.objects.filter(venue_item=item)}
            covered = set().union(*(vocab.ancestors(pk) for pk in present)) if present else set()
            DishIngredient.objects.bulk_create([
                DishIngredient(venue=venue, venue_item=item, ingredient=ingredient, provenance=provenance, evidence=evidence,
                               role=resolve.ROLE_BY_CATEGORY.get(ingredient.category, "supporting"), resolved_by="ai",
                               extraction_version=resolve.EXTRACTION_VERSION)
                for ingredient, provenance, evidence in new_links if ingredient.pk not in covered])
            counts["links"] += sum(1 for ingredient, _, _ in new_links if ingredient.pk not in covered)
            has_links = DishIngredient.objects.filter(venue_item=item).exists()
            DishResolution.objects.filter(venue_item=item).update(
                ai_checked_hash=item.resolution.input_hash, status=DishResolution.Status.MATCHED if has_links else DishResolution.Status.UNRESOLVED)
        folded_text = " ".join(texts)
        for term, ingredient_name in aliases:
            ingredient = vocab.lookup.get(tokens(ingredient_name))
            key = tokens(term)
            if ingredient is None or not key or len(key) > MAX_PHRASE_WORDS or key in vocab.lookup or _fold(term) not in folded_text:
                continue
            alias = _fold(term)
            if not IngredientAlias.objects.filter(alias=alias).exists() and alias != ingredient.name:
                IngredientAlias.objects.create(ingredient=ingredient, alias=alias)
                vocab.lookup[key] = ingredient
                counts["aliases"] += 1
    counts["new_ingredients"] = Ingredient.objects.count() - before
    return counts


def _gateway_caller():
    def call(prompt):
        from apps.ai_engine.services.gateway import AIGateway

        result = AIGateway().generate(prompt, task_category="structured", system_instruction=MENU_INGREDIENTS_SYSTEM, response_schema=SCHEMA,
                                      provider=settings.MENU_ANALYSIS_PROVIDER or None, max_output_tokens=settings.MENU_ANALYSIS_MAX_OUTPUT_TOKENS)
        output = result.get("structured_output")
        if not isinstance(output, dict):
            raise MenuIngredientError("Provider returned no valid JSON (the response may have been cut off).")
        return output
    return call


def resolve_with_ai(venue, *, caller=None, batch_size=None):
    """Run the AI pass for pending items. Refuses before any call when the plan is over the cap."""
    info = plan(venue, batch_size=batch_size)
    if info["planned_ai_calls"] > info["call_cap"]:
        raise MenuAICapExceeded(f"This needs {info['planned_ai_calls']} AI calls; the limit is {info['call_cap']} (MENU_ANALYSIS_MAX_AI_CALLS).")
    items = pending_items(venue)
    totals = {"items_sent": 0, "ai_calls": 0, "links": 0, "new_ingredients": 0, "aliases": 0}
    if not items:
        return totals
    call = caller or _gateway_caller()
    vocab = resolve.load_lookup()
    vocab_names = sorted(Ingredient.objects.values_list("name", flat=True))
    size = max(1, int(batch_size or settings.MENU_ANALYSIS_BATCH_SIZE))
    for start in range(0, len(items), size):
        batch = items[start:start + size]
        known = {item.pk: [link.ingredient.name for link in DishIngredient.objects.filter(venue_item=item).select_related("ingredient")] for item in batch}
        payload = call(build_prompt(batch, vocab_names, known))
        accepted, aliases = validate(payload, batch)
        texts = [_fold(piece) for item in batch for piece in _source_pieces(item)[1]]
        counts = _apply(venue, batch, accepted, aliases, vocab, texts)
        totals["ai_calls"] += 1
        totals["items_sent"] += len(batch)
        for key in ("links", "new_ingredients", "aliases"):
            totals[key] += counts[key]
    return totals
