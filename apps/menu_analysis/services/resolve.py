"""Resolve dish items to ingredients with code only (step 1). Cached by an input hash."""
import hashlib
import re
from dataclasses import dataclass, field

from django.db import transaction

from apps.market_data.models import ExtractedMenu
from apps.menu_analysis.models import DishIngredient, DishResolution, Ingredient
from apps.menu_analysis.seed import load_seed
from apps.menu_analysis.services.matcher import build_lookup, find_matches

EXTRACTION_VERSION = 1
EVIDENCE_LIMIT = 300
ROLE_BY_CATEGORY = {"protein": "main", "seafood": "main", "sauce": "sauce"}


@dataclass
class Dish:
    """Source-neutral view of one menu item."""
    listed: list = field(default_factory=list)  # ingredient phrases the menu lists
    described: list = field(default_factory=list)  # name and description text


def venue_dish(item):
    return Dish(listed=[str(x) for x in (item.ingredients_explicit or []) if str(x).strip()],
                described=[text for text in (item.name, item.description) if text and text.strip()])


def owner_dish(item):
    return Dish(listed=[item.protein] if item.protein.strip() else [],
                described=[text for text in (item.original_name, item.description) if text and text.strip()])


def input_hash(dish):
    return hashlib.sha256(("|".join(dish.listed) + "##" + "|".join(dish.described) + f"#v{EXTRACTION_VERSION}").encode()).hexdigest()


@dataclass
class Vocabulary:
    lookup: dict
    parent_of: dict  # ingredient pk -> parent pk (or None)

    def ancestors(self, pk):
        found = set()
        while self.parent_of.get(pk):
            pk = self.parent_of[pk]
            found.add(pk)
        return found


def load_lookup():
    if not Ingredient.objects.exists():
        load_seed()
    ingredients = list(Ingredient.objects.prefetch_related("aliases"))
    return Vocabulary(build_lookup((i, [a.alias for a in i.aliases.all()]) for i in ingredients), {i.pk: i.parent_id for i in ingredients})


def _drop_ancestors(links, vocab):
    """A dish that lists dungeness crab does not also get its parent, crab: roll-up happens in reports."""
    present = {ingredient.pk for ingredient, _, _ in links}
    covered = set().union(*(vocab.ancestors(pk) for pk in present)) if present else set()
    return [link for link in links if link[0].pk not in covered]


def resolve_dish(dish, vocab):
    """Return (links, unresolved_terms). Each link is (ingredient, provenance, evidence)."""
    lookup = vocab.lookup
    links, seen, unresolved = [], set(), []
    for phrase in dish.listed:
        for part in re.split(r"[;,/]|\band\b", phrase):
            if not part.strip():
                continue
            found = find_matches(part, lookup)
            if not found:
                unresolved.append(part.strip()[:80])
            for ingredient in found:
                if ingredient.pk not in seen:
                    seen.add(ingredient.pk)
                    links.append((ingredient, "listed", part.strip()[:EVIDENCE_LIMIT]))
    for text in dish.described:
        for ingredient in find_matches(text, lookup):
            if ingredient.pk not in seen:
                seen.add(ingredient.pk)
                links.append((ingredient, "described", text.strip()[:EVIDENCE_LIMIT]))
    return _drop_ancestors(links, vocab), unresolved


def _status(links, unresolved):
    if not links:
        return DishResolution.Status.UNRESOLVED
    return DishResolution.Status.PARTIAL if unresolved else DishResolution.Status.MATCHED


def _resolve_items(venue, items, make_dish, source_field, *, save=True):
    lookup = load_lookup()
    counts = {"items": 0, "matched": 0, "partial": 0, "unresolved": 0, "unchanged": 0, "links": 0}
    for item in items:
        counts["items"] += 1
        dish = make_dish(item)
        digest = input_hash(dish)
        previous = DishResolution.objects.filter(**{source_field: item}).first()
        if previous and previous.input_hash == digest and (
                previous.status == DishResolution.Status.MATCHED or previous.ai_checked_hash == digest):
            # Unchanged and either fully matched or already handled by the AI step: keep its links as they are.
            counts["unchanged"] += 1
            counts[previous.status] += 1
            continue
        links, unresolved = resolve_dish(dish, lookup)
        status = _status(links, unresolved)
        counts[status] += 1
        counts["links"] += len(links)
        if not save:
            continue
        with transaction.atomic():
            DishIngredient.objects.filter(**{source_field: item, "provenance__in": ["listed", "described"]}).delete()
            DishIngredient.objects.bulk_create([
                DishIngredient(venue=venue, **{source_field: item}, ingredient=ingredient, provenance=provenance, evidence=evidence,
                               role=ROLE_BY_CATEGORY.get(ingredient.category, "supporting"), extraction_version=EXTRACTION_VERSION)
                for ingredient, provenance, evidence in links])
            DishResolution.objects.update_or_create(
                **{source_field: item}, defaults={"venue": venue, "input_hash": digest, "status": status, "matched_count": len(links), "unresolved_terms": unresolved})
    return counts


def latest_venue_menu(venue):
    return venue.menus.filter(status__in=[ExtractedMenu.Status.COMPLETE, ExtractedMenu.Status.PARTIAL]).first()


def resolve_venue_menu(venue, *, save=True):
    """Resolve the venue's newest usable extracted menu. Returns counts, or None when it has no menu."""
    menu = latest_venue_menu(venue)
    if menu is None:
        return None
    return _resolve_items(venue, menu.items.all(), venue_dish, "venue_item", save=save)


def resolve_owner_menu(venue, menu, *, save=True):
    """Resolve an owner-submitted menu (competitive_analysis.Menu) for the venue linked to the owner's restaurant."""
    return _resolve_items(venue, menu.items.all(), owner_dish, "owner_item", save=save)
