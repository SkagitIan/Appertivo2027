# Master ingredient list: design

Status: step 1 (models, alias matcher, no AI) is built in `apps/menu_analysis/`. Later steps are planned below.

## Goal
Every dish at every venue maps to normalized ingredients, and each link records where it came from. One table then serves menu analysis, review analysis (what guests praise, by ingredient), regional fit, price analysis, and later PriceWatcher and costing.

## Where it lives
One app, `apps/menu_analysis/`, owns the vocabulary, the dish links and the analysis. `review_analysis` reads it only through one function, `dish_ingredients(venue)`, and falls back to plain menu names without it.

Two menu stores feed it: `market_data.MenuItem` (menus extracted from a venue's website) and `competitive_analysis.MenuItem` (owner-submitted menus). A link points at exactly one of them.

## Tables
- `Ingredient`: canonical singular lowercase `name` (unique), `category`, optional `parent` (`dungeness crab` -> `crab`), `allergens`. No approval step: the vocabulary is basic restaurant terms and new ones auto-approve.
- `IngredientAlias`: other spellings of an ingredient, unique.
- `DishIngredient`: one dish item (market_data or owner) to one ingredient, with `role` (main / supporting / sauce), `provenance` (`listed` = the menu's ingredient list, `described` = name or description text, `inferred` = model guess, step 2 only), `evidence` (verbatim source text), `extraction_version`.
- `DishResolution`: one row per dish item recording its input hash, status (matched / partial / unresolved) and unresolved terms. It decides what needs AI and what is cached.

## How links are built (cheapest first)
1. Alias matching in code, no AI: the item's listed ingredients, name and description are scanned for the longest vocabulary phrase (singular/plural folded, simple negation like "no onions", "without cheese" skipped).
2. (Step 2) One AI call per menu for what step 1 could not resolve: unmatched terms and items with no ingredient text. Strict schema, `listed` evidence checked verbatim in code.
3. Unchanged matched items are never reprocessed. Unresolved items are retried when the vocabulary grows (code only, free).
4. `analyze_menus --venue ... --dry-run` shows counts and (once step 2 exists) planned AI calls.

## What it produces (all counting in code)
- Per venue: ingredient prevalence (share of items), protein mix, allergen coverage. `inferred` links never count as something a menu says.
- Market: each venue's rate first, then the competitor median and range (equal weight per venue, as in reviews). Parent roll-up is the default level.
- Price (no AI): median price by ingredient or category per venue vs. competitors, price lift of premium ingredients, price position per category. Prices come from `price_min`/`price_max`; a missing price stays unknown, never zero.
- Menu x reviews: review signals on a dish roll up to its ingredients; requested ingredients that no competitor lists.

## Regional layer
The regional profile (collected at signup) carries local ingredients, favorites, styles, seasonal months and 10-15 "local interests" with match terms. Matched against the ingredient list in code it gives:
- Local identity score: share of a venue's dishes/ingredients that match local terms, vs. the competitor median. Works on day one with only the owner's menu.
- Local gaps both ways: local ingredients no competitor uses (an opening) and local items competitors list that the owner does not.
- Seasonality: in-season local ingredients nobody uses, and out-of-season local items on the menu.
- Local interests vs. what reviews mention.
- Style fit: the venue's dining-trend tags vs. the area's styles.
Regional findings are sourced or flagged as inferences; anything built on inferred ones is labeled "partly inferred".

## Cost rules
Same as review analysis: a per-run AI call cap checked before calls, a dry run, cache by input hash. Step 1 makes no AI calls.

## Build order
1. Models, seed vocabulary, alias matcher, `analyze_menus` (done).
2. AI resolution call for the unresolved remainder, cap, dry run (done).
3. Per-venue and market numbers, including price (done).
4. `dish_ingredients` read function and an ingredient section in review analysis (done).
5. Regional layer (done, including local interests vs. reviews and requested ingredients no competitor lists).
6. Staff admin page (done).
