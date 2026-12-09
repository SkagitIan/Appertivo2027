# Delivery Menu Planner (free tool) – plan

Replaces the placeholder Delivery Comparisons page (`apps/workspace/delivery.py`). Catalog key stays `delivery`.

Build order: prototype artifact (`docs/prototypes/delivery-menu-planner.html`, tuned first) → Django last. Python (`Decimal`) is the source of truth; tests reproduce the prototype's numbers to the cent.

## Rule: only say what the data supports

An earlier version invented a plan tier, food costs, order counts and an app mix. All of that is removed. The tool uses two kinds of input and nothing else.

| Input | Source | Real? |
|---|---|---|
| Your dishes and menu prices | Owner-confirmed menu (see Menu capture) | Owner-confirmed |
| Nearby restaurants' prices for the same dish | `market_data` menus (`ExtractedMenu`/`MenuItem`), matched by the scorecard's `DISHES` patterns (`apps/workspace/scorecard.py`, `_price_board`) | Pipeline data, read from their own websites |
| Which nearby restaurants offer delivery / takeout | Google Place Details `places_normalized["service_attributes"]` (`delivery`, `takeout`); null means not listed | Pipeline data |
| Which delivery apps appear for each restaurant | SERP results (`SearchResult.link`) matched against ordering hosts (`ONLINE_HOSTS["ordering"]`) | Pipeline data; shows a listing exists, not that it is current |
| The app's commission % | Owner types it (agreement or payout statement). No default, no presets. | Owner input |
| Monthly sales through the app (optional) | Owner types it | Owner input |

Not available, so not used: food cost, packaging, labor, order counts, plan tiers, any app's own menu prices.

## What it does

1. **Owner enters a commission per app.** Blank apps are off. With no rate the page asks for one and shows nothing else.
2. **Verdict** from arithmetic plus local data:
   - App price that fully covers the cut = `menu price / (1 − commission)` (= +`c/(1−c)` %).
   - Per dish with nearby prices (n ≥ 1): if that price (rounded up to $0.50) is at or below the highest nearby price → **Raise to that price**. Otherwise → **Raise to the top of the local range** (never below the current price) and show what the owner still gives up.
   - Per dish with no nearby price: show the covering price, labeled unchecked.
   - Headline counts how many checked dishes can cover the cut inside the local range, and how much of the cut raising to the local top wins back (one order of each checked dish).
   - With monthly sales entered: fees paid per month = sales × rate.
3. **Price line per dish** (the visual): nearby restaurants as dots, your menu price, and the covering app price on one axis, with a receipt for the selected dish (menu price, app cut, what you keep, nearby list with names).
4. **Who delivers near you:** Google delivery/takeout flags and apps found in search for the owner and each nearby restaurant. "Not listed" is unknown, never "no".
5. **Copy these prices** as plain text.

Nothing is labeled a forecast because nothing predicts demand: we do not know how an app price change moves orders and say nothing about it.

## Honesty requirements

- Nearby prices are other restaurants' own-website menu prices, not their app prices. Say so wherever they appear, with count (n) and read date.
- Coverage line: "We could compare X of your Y dishes."
- Commission only: other per-order fees are the owner's to add into the rate.
- The prototype's restaurant, menu, nearby venues and rates are labeled examples. In the signed-in tool the empty states are honest (no menu → capture gate; no nearby data → "We cannot check local prices yet").

## Menu capture (shared across the owner app)

Every tool starts from the owner's real dishes. Today `apps/market_data` extracts menus from the website through `AIGateway` (`ExtractedMenu`: `complete`, `partial`, `not_found`, `failed`), but those rows are venue-scoped and AI-read, not owner-confirmed.

**New `OwnerMenu` + `OwnerMenuItem`** (organization-scoped): name, category, price (`Decimal`), source (found online / upload / link / paste / manual), provenance JSON. Status `none` → `draft` → `confirmed`.

**Ways in:** found online (draft from a `complete`/`partial` `ExtractedMenu`, never auto-confirmed); upload a photo or PDF; point to a link; paste "name, price" lines (deterministic, no AI); type dishes. Extraction is user-triggered and goes through `AIGateway` using the existing item schema and rules in `market_data/services/menus.py`. Uploads validate size, extension and file signature (reuse `sniff_image`, add `%PDF-`) and are stored as `documents.UploadedDocument`. Links use the existing public-host guard (`_public_host`, `download_image`). Verify current provider docs before sending PDFs or images; if the gateway cannot take a PDF inline, decide between a PDF-to-text dependency and image-only upload first.

**Review is mandatory.** Extracted values are unconfirmed until the owner edits and confirms them. A later re-read never silently overwrites confirmed items.

**Forced where it matters:** onboarding (after the foundation load, wait for the menu task: found → check screen; not found, failed or none → forced capture) and a `menu_required` gate on menu-dependent tools. Overview, settings and the restaurant page stay reachable.

**Available everywhere:** a `menu_status` context processor drives a header chip ("Menu · 12 dishes confirmed · Edit" / "Menu needed · Add it"); one HTMX dialog (`/app/menu/capture/`) any page can open; one service, `owner_menu(restaurant)`, that tools read.

**To verify before building:** that an owner's acquisition run actually starts during onboarding (AGENTS.md says owners never trigger acquisition directly and it is a staff tool until budgets are configured), and how the menu result reaches the owner app. If acquisition stays staff-only, the "found online" path needs a decision from the product owner.

## Django wiring (last)

- `apps/free_tools/delivery_planner.py`: `Decimal` functions for covering price, rounding, verdict kind, win-back totals. Tests: covering price for $16 at 25% is $21.33 (shown $21.50); at 20% a $22 dish needs $27.50; verdict kinds against hand-made nearby prices.
- A function that reads the owner's confirmed menu plus the latest finished `AcquisitionRun`'s competitor menus through the same code paths as `scorecard.gather`/`_price_board` (database reads only, no provider calls). Reuse, do not copy, the dish matching.
- Server-rendered page; HTMX for recalculating when the rate changes; small JS for the price line and receipt animation. `login_required`, organization-scoped.
- Catalog: replace "Early version"; keep the `delivery-app-fees` resource link.

## Possible later data (needs a decision, not built)

The pipeline already finds app listing links in search results. Passing those listing pages through the existing crawl and menu-extraction lanes could show what each nearby restaurant actually charges on DoorDash or Uber Eats, so the tool could compare app prices to their own-site prices. That needs a review of each app's terms of service and the cost of extra crawls before anyone builds it.
