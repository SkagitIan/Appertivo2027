"""Evidence-limited menu market analysis.

This module deliberately avoids sales, cost, margin, demand, or profitability
claims. It compares what is visible in the saved public menus.
"""

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
import json
import re
from statistics import median
from pathlib import Path
from uuid import uuid4
import unicodedata

from pydantic import BaseModel, Field, ValidationError

from .cache_keys import cache_digest
from .providers import ProviderError


ANALYSIS_VERSION = "public-menu-intelligence-3"
NORMALIZATION_VERSION = 2
NORMALIZATION_MAX_WORKERS = 4


class NormalizedMenuItem(BaseModel, extra="forbid"):
    item_index: int = Field(ge=0)
    is_menu_item: bool
    canonical_family: str | None
    canonical_item: str | None
    category: str | None
    variant_tags: list[str]
    confidence: str
    reason: str


class NormalizedMenuResponse(BaseModel, extra="forbid"):
    items: list[NormalizedMenuItem]

_ALIASES = {
    "double cheeseburger": ("double cheeseburger", "burgers", "cheeseburger"),
    "double hamburger": ("double hamburger", "burgers", "hamburger"),
    "bacon cheeseburger": ("bacon cheeseburger", "burgers", "cheeseburger"),
    "bacon burger": ("bacon burger", "burgers", "hamburger"),
    "cheeseburger": ("cheeseburger", "burgers", "cheeseburger"),
    "hamburger": ("hamburger", "burgers", "hamburger"),
    "burger": ("hamburger", "burgers", "hamburger"),
    "chicken sandwich": ("chicken sandwich", "sandwiches", "sandwich"),
    "fish and chips": ("fish and chips", "entrees", "seafood"),
    "fish chips": ("fish and chips", "entrees", "seafood"),
    "chicken wings": ("chicken wings", "appetizers", "wings"),
    "wings": ("chicken wings", "appetizers", "wings"),
    "nachos": ("nachos", "appetizers", "nachos"),
    "loaded fries": ("loaded fries", "appetizers", "fries"),
    "french dip": ("french dip", "sandwiches", "sandwich"),
    "caesar salad": ("caesar salad", "salads", "salad"),
    "house salad": ("house salad", "salads", "salad"),
    "clam chowder": ("clam chowder", "soups", "soup"),
    "quesadilla": ("quesadilla", "entrees", "mexican"),
    "tacos": ("tacos", "entrees", "mexican"),
    "pizza": ("pizza", "pizza", "pizza"),
    "pretzel knots": ("soft pretzel", "appetizers", "soft pretzel"),
    "pretzel and cheese": ("soft pretzel", "appetizers", "soft pretzel"),
    "pretzel": ("soft pretzel", "appetizers", "soft pretzel"),
}


def _clean(value):
    text = unicodedata.normalize("NFKD", str(value).casefold())
    text = text.encode("ascii", "ignore").decode("ascii")
    text = text.replace("&", " and ")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", text)).strip()


def _is_extraction_noise(name, description=None):
    """Reject obvious page fragments that are not sellable menu items."""
    text = _clean(" ".join(value for value in (name, description) if value))
    if not text:
        return True
    if text.startswith(("you are ", "click ", "subscribe ", "follow us")):
        return True
    if re.search(r"\b(?:bbl|gallons?|pints?)\b", text) and not re.search(
        r"\b(?:beer|ale|lager|cider|growler)\b", text
    ):
        return True
    if re.match(r"^add\s+(?:bacon|cheese|steak|fries|sauce|dressing)\b", text):
        return True
    heading_terms = {
        "appetizers", "starters", "soups", "salads", "sandwiches", "burgers",
        "entrees", "mains", "desserts", "drinks", "cocktails", "breakfast",
        "lunch", "dinner", "pizza", "wood fired brick oven pizza",
    }
    name_text = _clean(name)
    if not description and str(name).strip() == str(name).strip().upper():
        if name_text in heading_terms or any(name_text.startswith(f"{term} ") for term in heading_terms):
            return True
    return False


def _market_family(canonical, category, family):
    """Return a conservative family for market-level comparisons."""
    text = _clean(canonical)
    if category == "appetizers" and any(token in text for token in (
        "oyster", "crab", "prawn", "shrimp", "salmon", "ahi", "poke", "seafood",
    )):
        return "seafood appetizers"
    for token, value in (
        ("burger", "burgers"), ("wing", "wings"), ("nacho", "nachos"),
        ("fries", "fries"), ("salad", "salads"), ("soup", "soups"),
        ("sandwich", "sandwiches"), ("pizza", "pizza"), ("taco", "tacos"),
        ("burrito", "burritos"), ("quesadilla", "quesadillas"),
        ("dessert", "desserts"), ("cocktail", "cocktails"),
        ("beer", "beer"), ("coffee", "coffee"),
    ):
        if token in text:
            return value
    if family != "unclassified":
        return family
    # Never merge unrelated items simply because the extractor placed them in
    # an ``other`` section. Preserve the cleaned item name in that case.
    return text


def _canonical(name, section):
    text = _clean(name)
    if "pretzel" in text:
        return (text or "soft pretzel", "appetizers", "soft pretzel")
    if "smash" in text and "burger" in text:
        return ("smash burger", "burgers", "smash burger")
    if "double" in text and "burger" in text:
        return _ALIASES["double cheeseburger"] if "cheese" in text else _ALIASES["double hamburger"]
    if "bacon" in text and "burger" in text:
        return _ALIASES["bacon cheeseburger"] if "cheese" in text else _ALIASES["bacon burger"]
    if "burger" in text and text not in {"burger", "hamburger", "cheeseburger"}:
        return (text, "burgers", "burgers")
    for phrase, result in sorted(_ALIASES.items(), key=lambda item: len(item[0]), reverse=True):
        if phrase in text:
            return result
    section_text = _clean(section or "")
    name_category = (
        ("soups" if any(token in text for token in ("soup", "chowder")) else None)
        or ("salads" if "salad" in text else None)
        or ("sandwiches" if any(token in text for token in ("sandwich", "blta", "torta")) else None)
        or ("burgers" if "burger" in text else None)
        or ("pizza" if "pizza" in text else None)
        or ("appetizers" if any(token in text for token in (
            "wing", "nacho", "calamari", "oyster", "crab cake", "pretzel",
            "poppers", "edamame", "guacamole", "poke", "shrimp", "prawn", "salmon",
        )) else None)
    )
    if name_category:
        return (text or "unnamed item", name_category, "unclassified")
    if "burger" in text:
        return (text or "burger", "burgers", "burgers")
    if "/" in str(section or ""):
        return (" ".join(text.split()[:8]) or "unnamed item", "mixed", "unclassified")
    category = "other"
    for token, candidate in (("appetizer", "appetizers"), ("salad", "salads"),
                             ("soup", "soups"), ("sandwich", "sandwiches"),
                             ("burger", "burgers"), ("entree", "entrees"),
                             ("taco", "entrees"), ("dessert", "desserts"),
                             ("breakfast", "breakfast"), ("drink", "drinks")):
        if token in section_text:
            category = candidate
            break
    words = [word for word in text.split() if word not in {"the", "a", "an", "our", "house"}]
    fallback = " ".join(words[:8]) or "unnamed item"
    return fallback, category, "unclassified"


def _price(value):
    if value is None:
        return None
    text = str(value).strip()
    matches = re.findall(r"(?<!\d)(?:\$\s*)?(\d+(?:\.\d{1,2})?)(?!\d)", text)
    if len(matches) != 1:
        return None
    try:
        return round(float(matches[0]), 2)
    except ValueError:
        return None


def _menu_attributes(name, description):
    text = _clean(" ".join(value for value in (name, description) if value))
    size = None
    for label in ("small", "medium", "large", "half", "full"):
        if re.search(rf"\b{label}\b", text):
            size = label
            break
    if size is None:
        match = re.search(r"\b(\d{1,2})\s*(?:oz|ounce|pc|piece|pieces)\b", text)
        size = match.group(0) if match else None
    modifiers = [term for term in (
        "bacon", "cheese", "gluten free", "vegetarian", "vegan", "spicy",
        "extra", "add", "side", "sauce", "dressing",
    ) if term in text]
    combo = any(term in text for term in ("combo", "combination", "meal", "platter"))
    return size, modifiers, combo


def _strict_schema(schema):
    """Make a Pydantic schema acceptable to OpenAI strict JSON output."""
    schema = json.loads(json.dumps(schema))

    def visit(node):
        if isinstance(node, dict):
            node.pop("default", None)
            properties = node.get("properties")
            if isinstance(properties, dict):
                node["required"] = list(properties)
                node["additionalProperties"] = False
                for child in properties.values():
                    visit(child)
            if isinstance(node.get("items"), dict):
                visit(node["items"])
            for child in node.get("anyOf", []) or node.get("oneOf", []):
                visit(child)
            for child in node.get("$defs", {}).values():
                visit(child)
        elif isinstance(node, list):
            for child in node:
                visit(child)

    visit(schema)
    return schema


def _normalization_input(snapshot):
    rows = []
    for menu in snapshot.menus or []:
        for item in menu.get("items", []) if isinstance(menu, dict) else []:
            if isinstance(item, dict) and item.get("name"):
                rows.append({
                    "item_index": len(rows),
                    "name": str(item.get("name")),
                    "description": item.get("description"),
                    "section": item.get("section"),
                    "price": item.get("price"),
                    "portion": item.get("portion"),
                    "modifiers": item.get("modifiers") or [],
                })
    return rows


def _fallback_normalization(row):
    name = row["name"]
    if _is_extraction_noise(name, row.get("description")):
        return NormalizedMenuItem(
            item_index=row["item_index"], is_menu_item=False,
            canonical_family=None, canonical_item=None, category=None,
            variant_tags=[], confidence="high", reason="Heading or extraction fragment.",
        )
    canonical, category, family = _canonical(name, row.get("section"))
    variant_tags = []
    text = _clean(" ".join(str(value) for value in (name, row.get("description")) if value))
    if "smash" in text:
        variant_tags.append("smash-style")
    if "bacon" in text:
        variant_tags.append("bacon")
    if "cheese" in text:
        variant_tags.append("cheese")
    if "knots" in text:
        variant_tags.append("knots")
    if "jalapeno" in text:
        variant_tags.append("jalapeno")
    return NormalizedMenuItem(
        item_index=row["item_index"], is_menu_item=True,
        canonical_family=_market_family(canonical, category, family),
        canonical_item=canonical, category=category,
        variant_tags=variant_tags, confidence="low",
        reason="Deterministic fallback used because semantic normalization was unavailable.",
    )


def _extract_response_text(payload):
    return next(
        part["text"] for item in payload.get("output", [])
        if item.get("type") == "message"
        for part in item.get("content", [])
        if part.get("type") == "output_text"
    )


def _normalization_prompt():
    return (
        "Normalize a restaurant's extracted menu items for competitive comparison. "
        "Return one result for every item_index. Reject section headings, menu labels, "
        "and extraction fragments with is_menu_item=false. Preserve the item's specific "
        "identity in canonical_item, but assign a broader canonical_family for family-level "
        "penetration. For example, Pretzel Knots, Pretzel & Cheese, and Epic Pretzel share "
        "the canonical_family soft pretzel while retaining different canonical_item values "
        "or variant_tags; Train Wreck Burger and Pub Smash Burger must not be collapsed into "
        "a generic hamburger when the names indicate meaningful style differences; Caesar "
        "Salad keeps canonical_item caesar salad and canonical_family salads. Related seafood "
        "starters such as crab cakes, fried oysters, oyster shooters, salmon, shrimp, or poke "
        "may share a family such as seafood appetizers while retaining specific item names. Use only facts "
        "in the supplied name, description, section, portion, and modifiers. Do not infer "
        "ingredients, sizes, prices, or preparation that are not stated. Use lowercase "
        "canonical values, ASCII characters for matching, and short reasons."
    )


def _normalization_cache_path(cache_dir, snapshot, rows, model):
    if cache_dir is None:
        return None
    menu_ids = [menu.get("menu_id") for menu in (snapshot.menus or []) if isinstance(menu, dict)]
    digest = cache_digest(
        "menu-normalization", NORMALIZATION_VERSION, snapshot.identity.restaurant_id,
        menu_ids, model, rows,
    )
    return Path(cache_dir) / "menu-normalization" / f"{digest}.json"


def _load_normalization_cache(path, expected_count):
    if path is None:
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("version") != NORMALIZATION_VERSION:
            return None
        result = NormalizedMenuResponse.model_validate({"items": payload["items"]})
        if len(result.items) != expected_count:
            return None
        return result.items
    except (FileNotFoundError, OSError, KeyError, TypeError, ValueError, json.JSONDecodeError, ValidationError):
        return None


def _write_normalization_cache(path, items):
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(f".{uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps({
            "version": NORMALIZATION_VERSION,
            "normalized_at": datetime.now(UTC).isoformat(),
            "items": [item.model_dump(mode="json") for item in items],
        }), encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _semantic_normalize(snapshot, providers, cache_dir):
    rows = _normalization_input(snapshot)
    if not rows:
        return [], "not_applicable", None
    model = providers.credentials.get("OPENAI_DEFAULT_MODEL") or "gpt-5-mini"
    cache_path = _normalization_cache_path(cache_dir, snapshot, rows, model)
    cached = _load_normalization_cache(cache_path, len(rows))
    if cached is not None:
        return cached, "reused", None
    # Test fixtures intentionally use a mock credential and should continue to
    # exercise the deterministic analysis without creating fake model calls.
    key = providers.credentials.get("OPENAI_API_KEY")
    if not key or str(key).casefold() == "mock":
        return [_fallback_normalization(row) for row in rows], "fallback", None
    payload = {
        "model": model,
        "store": False,
        "max_output_tokens": 12000,
        "instructions": _normalization_prompt(),
        "input": json.dumps({"business": snapshot.identity.name, "items": rows}),
        "text": {"format": {
            "type": "json_schema", "name": "menu_item_normalization", "strict": True,
            "schema": _strict_schema(NormalizedMenuResponse.model_json_schema()),
        }},
    }
    try:
        result = providers.openai_response(
            operation="Normalize menu items",
            headers={"Authorization": f"Bearer {key}"},
            payload=payload,
            background=True,
        )
        if not isinstance(result, dict) or result.get("status") != "completed":
            raise ProviderError("OpenAI did not complete menu item normalization.")
        response = NormalizedMenuResponse.model_validate_json(_extract_response_text(result))
        indices = [item.item_index for item in response.items]
        expected = list(range(len(rows)))
        if indices != expected:
            raise ProviderError("OpenAI returned incomplete or out-of-order menu normalization.")
        _write_normalization_cache(cache_path, response.items)
        return response.items, "refreshed", None
    except (ProviderError, ValidationError, KeyError, StopIteration, TypeError,
            AttributeError, json.JSONDecodeError) as error:
        return [_fallback_normalization(row) for row in rows], "fallback", str(error)


def _menu_items(snapshot, normalized=None):
    rows = []
    normalized_by_index = {item.item_index: item for item in (normalized or [])}
    input_index = 0
    for menu in snapshot.menus or []:
        for item in menu.get("items", []) if isinstance(menu, dict) else []:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            semantic = normalized_by_index.get(input_index)
            input_index += 1
            if semantic is not None and not semantic.is_menu_item:
                continue
            if semantic is None and _is_extraction_noise(item["name"], item.get("description")):
                continue
            canonical, category, family = _canonical(item["name"], item.get("section"))
            if semantic is not None:
                canonical = _clean(semantic.canonical_item) if semantic.canonical_item else canonical
                category = _clean(semantic.category) if semantic.category else category
                family = _clean(semantic.canonical_family) if semantic.canonical_family else family
            size, modifiers, combo = _menu_attributes(item["name"], item.get("description"))
            listed_price = _price(item.get("price"))
            rows.append({
                "restaurant_id": snapshot.identity.restaurant_id,
                "restaurant_name": snapshot.identity.name,
                "original_name": str(item["name"]).strip(),
                "description": item.get("description"),
                "section": item.get("section"),
                "canonical_item": canonical,
                "category": category,
                "family": family,
                "market_family": _market_family(canonical, category, family),
                "variant_tags": [_clean(tag) for tag in semantic.variant_tags] if semantic is not None else [],
                "normalization_confidence": semantic.confidence if semantic is not None else "low",
                "normalization_reason": semantic.reason if semantic is not None else None,
                "price_as_listed": item.get("price"),
                "price_numeric": listed_price,
                "price_status": "website-listed" if listed_price is not None else "not-listed",
                "size_or_portion": size or item.get("portion"),
                "modifiers": list(dict.fromkeys([*modifiers, *(item.get("modifiers") or [])])),
                "combo_or_platter": combo,
                "comparison_key": f"{category}:{canonical}:{size or item.get('portion') or 'unspecified'}:{'combo' if combo else 'standard'}",
                "source_url": item.get("source_url"),
            })
    return rows


def _review_text(snapshot):
    rows = (snapshot.reviews or {}).get("records") or []
    texts = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        for key in ("review_text", "text", "review", "comment"):
            value = row.get(key)
            if isinstance(value, dict):
                value = value.get("text")
            if value:
                texts.append(str(value).casefold())
                break
    return texts


def analyze_menus(subject, competitors, providers=None, cache_dir=None):
    snapshots = [subject, *competitors]
    normalization = {}
    normalization_cache_hits = 0
    normalization_cache_misses = 0
    normalization_gaps = []
    if providers is not None:
        # Each restaurant is one independent request. Keep the fan-out bounded
        # so the menu stage remains fast without flooding the provider.
        def normalize_one(snapshot):
            return snapshot.identity.restaurant_id, _semantic_normalize(snapshot, providers, cache_dir)
        with ThreadPoolExecutor(max_workers=min(NORMALIZATION_MAX_WORKERS, len(snapshots))) as executor:
            for restaurant_id, (items, cache_status, error) in executor.map(normalize_one, snapshots):
                normalization[restaurant_id] = items
                normalization_cache_hits += int(cache_status == "reused")
                normalization_cache_misses += int(cache_status in {"refreshed", "fallback"})
                if error:
                    normalization_gaps.append(f"{restaurant_id}: {error}")
    all_items = [item for snapshot in snapshots for item in _menu_items(snapshot, normalization.get(snapshot.identity.restaurant_id))]
    subject_items = [item for item in all_items if item["restaurant_id"] == subject.identity.restaurant_id]
    available = {item["restaurant_id"] for item in all_items}
    competitor_ids = {item.identity.restaurant_id for item in competitors}
    market_ids = available & ({subject.identity.restaurant_id} | competitor_ids)
    denominator = len(market_ids)
    by_comparison = defaultdict(list)
    by_market_family = defaultdict(list)
    for item in all_items:
        by_comparison[item["comparison_key"]].append(item)
        by_market_family[f"{item['category']}:{item['market_family']}"].append(item)

    menu_counts = Counter(item["restaurant_id"] for item in all_items)
    section_counts = Counter(item["category"] for item in subject_items)
    profiles = []
    rows_by_restaurant = {}
    for snapshot in snapshots:
        rows = _menu_items(snapshot, normalization.get(snapshot.identity.restaurant_id))
        rows_by_restaurant[snapshot.identity.restaurant_id] = rows
        profiles.append({
            "restaurant_id": snapshot.identity.restaurant_id,
            "restaurant_name": snapshot.identity.name,
            "item_count": len(rows),
            "sections": dict(Counter(item["category"] for item in rows)),
            "priced_item_count": sum(item["price_numeric"] is not None for item in rows),
            "price_coverage": round(sum(item["price_numeric"] is not None for item in rows) / len(rows), 2)
            if rows else None,
        })

    penetration = []
    for comparison_key, rows in sorted(by_market_family.items()):
        canonical = rows[0]["canonical_item"]
        category = rows[0]["category"]
        market_family = rows[0]["market_family"]
        businesses = sorted({item["restaurant_id"] for item in rows})
        count = len(businesses)
        subject_has = subject.identity.restaurant_id in businesses
        prevalence = round(count / denominator, 2) if denominator else None
        if denominator <= 1:
            classification = "subject_only_observed" if subject_has else "unclassified"
        elif subject_has and count == 1:
            classification = "subject_differentiator"
        elif not subject_has and prevalence is not None and prevalence >= 0.5:
            classification = "competitive_gap"
        elif prevalence is not None and prevalence >= 0.6:
            classification = "market_standard"
        elif subject_has:
            classification = "shared_offer"
        else:
            classification = "observed_market_offer"
        penetration.append({
            "canonical_item": market_family,
            "category": category,
            "comparison_key": comparison_key,
            "comparison_basis": "menu family",
            "item_examples": sorted({item["canonical_item"] for item in rows})[:12],
            "businesses_offering": count,
            "businesses_in_menu_sample": denominator,
            "prevalence": prevalence,
            "subject_offers": subject_has,
            "classification": classification,
            "restaurant_names": sorted({item["restaurant_name"] for item in rows}),
        })

    specific_penetration = []
    for comparison_key, rows in sorted(by_comparison.items()):
        businesses = sorted({item["restaurant_id"] for item in rows})
        count = len(businesses)
        subject_has = subject.identity.restaurant_id in businesses
        prevalence = round(count / denominator, 2) if denominator else None
        specific_penetration.append({
            "canonical_item": rows[0]["canonical_item"],
            "category": rows[0]["category"],
            "comparison_key": comparison_key,
            "comparison_basis": "specific item",
            "item_examples": sorted({item["original_name"] for item in rows})[:12],
            "businesses_offering": count,
            "businesses_in_menu_sample": denominator,
            "prevalence": prevalence,
            "subject_offers": subject_has,
            "restaurant_names": sorted({item["restaurant_name"] for item in rows}),
        })

    pricing = []
    for comparison_key, rows in sorted(by_comparison.items()):
        canonical = rows[0]["canonical_item"]
        priced = [item for item in rows if item["price_numeric"] is not None]
        subject_prices = [item["price_numeric"] for item in priced
                          if item["restaurant_id"] == subject.identity.restaurant_id]
        competitor_prices = [item["price_numeric"] for item in priced
                             if item["restaurant_id"] != subject.identity.restaurant_id]
        if not subject_prices or len(competitor_prices) < 2:
            continue
        subject_price = subject_prices[0]
        market_median = round(float(median(competitor_prices)), 2)
        difference = round(subject_price - market_median, 2)
        pricing.append({
            "canonical_item": canonical,
            "category": rows[0]["category"],
            "comparison_key": comparison_key,
            "subject_price": subject_price,
            "competitor_prices": sorted(competitor_prices),
            "priced_competitor_count": len(competitor_prices),
            "market_min": min(competitor_prices),
            "market_max": max(competitor_prices),
            "market_median": market_median,
            "subject_difference": difference,
            "subject_difference_percent": round(difference / market_median, 3) if market_median else None,
            "interpretation": "below_observed_market_median" if difference < 0 else
                              "above_observed_market_median" if difference > 0 else "at_observed_market_median",
            "caution": "Comparable names do not establish equal portions, ingredients, sides, or meal periods.",
        })

    review_signals = []
    for comparison_key, rows in sorted(by_comparison.items()):
        canonical = rows[0]["canonical_item"]
        tokens = [token for token in canonical.split() if len(token) > 3]
        if not tokens:
            continue
        mentions = 0
        positive = 0
        for snapshot in snapshots:
            for text in _review_text(snapshot):
                if all(token in text for token in tokens):
                    mentions += 1
                    if any(word in text for word in ("great", "good", "excellent", "delicious", "love", "best")):
                        positive += 1
        if mentions:
            review_signals.append({
                "canonical_item": canonical,
                "category": rows[0]["category"],
                "comparison_key": comparison_key,
                "review_mentions": mentions,
                "positive_language_mentions": positive,
                "signal": "review_mention_signal_only",
            })

    # Convert raw item rows into a small number of strategic findings. A
    # single subject-only item is an observation; a coherent cluster can be a
    # potential strength. This prevents eight near-identical differentiator
    # cards from obscuring the useful pattern.
    opportunities = []
    generic_families = {
        "appetizers", "soups", "salads", "sandwiches", "burgers", "pizza",
        "entrees", "breakfast", "desserts", "drinks", "other", "mixed",
    }
    family_groups = defaultdict(list)
    for item in subject_items:
        family = item["market_family"]
        if item["category"] in {"drinks", "other", "mixed"} or family in generic_families:
            continue
        family_groups[f"{item['category']}:{family}"].append(item)

    grouped_family_keys = set()
    grouped_strengths = []
    review_by_item = {row["canonical_item"]: row for row in review_signals}
    for group_key, rows in sorted(family_groups.items()):
        distinct_items = sorted({item["canonical_item"] for item in rows})
        if len(distinct_items) < 3:
            continue
        category, family = group_key.split(":", 1)
        family_businesses = sorted({
            item["restaurant_id"] for item in all_items
            if item["category"] == category and item["market_family"] == family
        })
        positive_mentions = sum(review_by_item.get(item, {}).get("positive_language_mentions", 0)
                                for item in distinct_items)
        mentions = sum(review_by_item.get(item, {}).get("review_mentions", 0)
                       for item in distinct_items)
        competitors_offering = len(set(family_businesses) - {subject.identity.restaurant_id})
        grouped_family_keys.add(group_key)
        priority = "high" if positive_mentions >= 2 else "medium"
        grouped_strengths.append({
            "finding": f"Potential menu strength: {family}",
            "type": "potential_strength",
            "priority": priority,
            "family": family,
            "category": category,
            "subject_item_count": len(distinct_items),
            "items": sorted({item["original_name"] for item in rows}),
            "competitors_offering_family": competitors_offering,
            "businesses_in_menu_sample": denominator,
            "review_mentions": mentions,
            "positive_review_mentions": positive_mentions,
            "confidence": "high" if positive_mentions >= 2 else "moderate",
            "finding_detail": (
                f"The subject menu contains {len(distinct_items)} related items: "
                f"{', '.join(sorted({item['original_name'] for item in rows}))}."
            ),
            "evidence": (
                "A grouped menu pattern may support positioning; menu presence and review mentions "
                "are signals, not proof of demand or customer preference."
            ),
        })
    opportunities.extend(grouped_strengths)

    for row in penetration:
        if row["classification"] == "competitive_gap":
            priority = "high" if (row["prevalence"] or 0) >= 0.75 and denominator >= 4 else "medium"
            opportunities.append({
                "finding": f"Potential competitive gap: {row['canonical_item']}",
                "type": "competitive_gap", "priority": priority,
                "family": row["canonical_item"],
                "businesses_offering": row["businesses_offering"],
                "businesses_in_menu_sample": row["businesses_in_menu_sample"],
                "confidence": "moderate" if denominator >= 4 else "low",
                "finding_detail": (
                    f"{row['canonical_item']} appears in {row['businesses_offering']} of "
                    f"{row['businesses_in_menu_sample']} menu businesses and is not visible on the subject menu."
                ),
                "evidence": "Menu prevalence is a market signal, not proof of demand.",
            })

    # Keep individual uniqueness as a short supporting section rather than a
    # long list of medium-priority opportunities.
    signature_candidates = []
    for row in specific_penetration:
        if (row["subject_offers"] and row["businesses_offering"] == 1
                and row["category"] not in {"drinks", "other", "mixed"}
                and row["businesses_in_menu_sample"] >= 4):
            family_key = f"{row['category']}:{next((item['market_family'] for item in subject_items if item['comparison_key'] == row['comparison_key']), '')}"
            if family_key in grouped_family_keys:
                continue
            signature_candidates.append(row)
    for row in signature_candidates[:2]:
        opportunities.append({
            "finding": f"Observed menu distinction: {row['canonical_item']}",
            "type": "signature_item", "priority": "low",
            "family": row["canonical_item"],
            "businesses_in_menu_sample": row["businesses_in_menu_sample"],
            "confidence": "low",
            "finding_detail": f"This item was visible only on the subject menu in the saved sample.",
            "evidence": "Uniqueness may support positioning; it does not establish demand.",
        })
    for row in pricing:
        if abs(row["subject_difference_percent"] or 0) >= 0.15:
            priority = "high" if row["priced_competitor_count"] >= 4 and abs(row["subject_difference_percent"] or 0) >= 0.2 else "medium"
            opportunities.append({
                "finding": f"{row['canonical_item']} is {abs(round(row['subject_difference_percent'] * 100))}% {'below' if row['subject_difference'] < 0 else 'above'} the observed competitor median.",
                "type": "price_position", "priority": priority,
                "confidence": "moderate" if row["priced_competitor_count"] >= 4 else "low",
                "evidence": row["caution"],
            })

    opportunity_summary = {
        "total": len(opportunities),
        "by_type": dict(Counter(row["type"] for row in opportunities)),
        "by_priority": dict(Counter(row["priority"] for row in opportunities)),
        "grouped_strength_count": len(grouped_strengths),
        "note": "Findings are grouped signals from visible menus, prices, and review mentions; they are not sales or demand estimates.",
    }

    limitations = [
        "This is public menu intelligence, not menu engineering: no sales, food cost, contribution margin, or profitability data is available.",
        "Menu absence means not visible in the saved source; it does not prove the restaurant does not offer the item.",
        "Price comparisons require comparable naming and do not normalize portions, sides, ingredients, specials, or meal periods.",
    ]
    if denominator <= 1:
        limitations.append("Only the subject menu is currently available, so market penetration and competitor pricing are pending competitor menu coverage.")
    missing_competitors = len(competitor_ids - available)
    if missing_competitors:
        limitations.append(f"{missing_competitors} selected competitors have no saved menu; absence from this comparison is unknown, not a confirmed menu gap.")
    pricing_note = None if pricing else (
        "No comparable price comparisons were produced. The subject menu has no listed prices "
        "or fewer than two priced competitors for the same normalized item."
    )

    return {
        "analysis_version": ANALYSIS_VERSION,
        "method": "public_menu_intelligence",
        "scope": {
            "businesses_with_saved_menus": len(available),
            "competitors_with_saved_menus": len(available & competitor_ids),
            "selected_competitors_without_saved_menus": missing_competitors,
            "menu_businesses_in_comparison": denominator,
            "subject_item_count": len(subject_items),
            "subject_priced_item_count": sum(item["price_numeric"] is not None for item in subject_items),
            "priced_competitor_item_count": sum(
                item["price_numeric"] is not None
                and item["restaurant_id"] != subject.identity.restaurant_id
                for item in all_items
            ),
        },
        "subject_profile": next((profile for profile in profiles if profile["restaurant_id"] == subject.identity.restaurant_id), None),
        "business_profiles": profiles,
        "normalized_items": all_items,
        "market_penetration": penetration,
        "specific_item_penetration": specific_penetration,
        "pricing_comparisons": pricing,
        "pricing_note": pricing_note,
        "review_signals": review_signals,
        "opportunity_summary": opportunity_summary,
        "opportunities": opportunities,
        "limitations": limitations,
        "normalization": {
            "method": "openai_structured_output" if providers is not None else "deterministic_fallback",
            "version": NORMALIZATION_VERSION,
            "cache_hits": normalization_cache_hits,
            "cache_misses": normalization_cache_misses,
            "gaps": normalization_gaps,
        },
        "confidence": "low" if denominator <= 1 else "moderate",
    }
