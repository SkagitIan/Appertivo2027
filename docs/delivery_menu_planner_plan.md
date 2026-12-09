# Delivery Menu Planner (free tool) – plan

Replaces the placeholder Delivery Comparisons page (`apps/workspace/delivery.py`). Catalog key stays `delivery`.

Build order: plan → prototype artifact (`docs/prototypes/delivery-menu-planner.html`, tuned first) → Django last. Python (`Decimal`) becomes the source of truth; tests reproduce the prototype's numbers to the cent.

## Principle: decide for the owner

The page opens with a verdict, not a calculator. Every verdict shows its math and can be applied in one click. Evidence (grid, receipt) sits below it.

## Decision rules (implement identically in Python)

Compute on the selected app and plan. `d` = direct-pickup keep, `k` = keep on the app, `cap` = highest app-price increase we recommend (owner setting, default 15%).

| Condition | Verdict |
|---|---|
| `d <= 0` | **Fix cost.** Loses money even as direct pickup. No app advice until fixed. |
| `k / d >= 0.70` | No action. |
| Match price (price at which `k == d`) is within `cap` | **Raise price** to the match price rounded up to $0.50. |
| Match price is above `cap`, and keep at the capped price is `> 0` and `>= 50%` of `d` | **Raise price** to the capped price (rounded down to $0.50). Say plainly that it recovers part of the gap. |
| Otherwise | **Pull from app** (pickup only). Dish stays on direct channels. |

- Dollars per month = (new keep − current keep) × delivery orders × that app's order share. Labeled "if orders hold": we cannot know how price changes move volume.
- Pulled dishes drop out of the app totals; undo restores them.
- Headline: "Raise N app prices, pull M dishes from <app>." Tiles: paid to apps per month, recoverable per month, share of direct-pickup dollars kept.

```text
keep        = price - commission - other% - processing(% + flat) - food - packaging - extra labor
match price = ceil((direct keep + food + packaging + labor + flat) / (1 - commission% - other% - processing%))
```

## Plan and app check (statement, not a lab)

Table: average dollars left per order for each app × plan, weighted by dish sales, with the best cell marked. Then one sentence:
- On a higher plan: "Stay on <lowest> unless <current> brings ≥ X% more orders. It would keep you $Y/month more today." X = lowest-plan per-order keep ÷ current per-order keep − 1.
- On the lowest plan: what moving up costs per month and the extra orders it needs.
- Always labeled "required volume, not a forecast". We do not claim what a plan includes.

## Bundles (auto-generated, plain math)

No lab. For each popular dish ($10+), pick the best add-on from a different category priced ≤ 45% of it with ≥ 35% keep on the app. Bundle price = sum − discount (4% of the sum, rounded to $0.50, minimum $0.50).

Each card states three lines the owner can check:
1. "N of every 100 <dish> orders add the <add-on>" → + new add-on dollars per month.
2. "M of every 100 would have ordered both anyway and now get $X off" → − lost dollars per month.
3. Net per month, "Test it" or "Skip it", and the break-even ("pays off if at least B of every 100 add it").

N and M are two owner-editable guesses (defaults 15 and 10), labeled as guesses. Top three by net are shown.

## Menu capture (shared across the whole owner app)

Every Appertivo tool starts from the owner's real dishes and prices. Today there is no owner-confirmed menu: `apps/market_data` crawls the restaurant's site and extracts menus through `AIGateway`, but those rows (`ExtractedMenu`/`MenuItem`) are venue-scoped, AI-read, and can end `not_found` or `failed`. Competitive Analysis' `Menu`/`MenuItem` hold observed competitor data.

**New: `OwnerMenu` + `OwnerMenuItem`** (organization-scoped, new app). Item fields: name, category, description, price (`Decimal`), source (found online / upload / link / paste / manual), provenance JSON (source URL or document id, excerpt, retrieval time). Owner-entered economics are separate, nullable fields: food-cost %, packaging, extra labor, monthly delivery orders. Status: `none` → `draft` → `confirmed`.

**Ways in**
1. **Found online.** When the acquisition menu task finishes `complete` or `partial`, create a draft from the extracted items. Never confirmed automatically.
2. **Upload** a photo or PDF. Validate size, extension and signature (reuse `sniff_image`, add `%PDF-`); store as `documents.UploadedDocument`; extract through `AIGateway` using the shared item schema and rules from `market_data/services/menus.py`.
3. **Link** to a menu page or PDF. Fetch with the existing public-host guard (`_public_host`, `download_image`) and the website capture code; same extraction.
4. **Paste** "name, price" lines: deterministic parser, no AI.
5. **Type** dishes in.
All extraction is user-triggered, bounded in size and cost, and logged with request ID and estimated cost. Verify current provider docs before sending PDFs or images (AGENTS.md); if the gateway cannot take a PDF inline, decide between a PDF-to-text dependency and image-only upload before building.

**Review is mandatory.** Extracted values are unconfirmed until the owner edits and confirms them; confirmed items are user-verified and distinguishable from third-party data. A later re-read never silently overwrites confirmed items (show a diff).

**Forced where it matters**
- **Onboarding:** after the foundation load, wait for the menu task. Found → "check your dishes" screen. `not_found`, `failed` or none → forced capture. Onboarding does not finish without a confirmed menu (one dish is enough to start).
- **Menu-dependent tools** (this planner, Menu Analysis, Competitive Analysis): a `menu_required` decorator shows the capture gate instead of the tool until a menu is confirmed. Overview, settings and the restaurant page stay reachable.

**Available everywhere**
- Context processor `menu_status` (none / draft / confirmed, dish count) feeds a header chip on every owner page: "Menu · 10 dishes confirmed · Edit" or "Menu needed · Add it".
- One HTMX-loaded dialog (`/app/menu/capture/`) that any page, tool or onboarding step can open.
- One service, `owner_menu(restaurant)`, that tools read. Tools never parse menus themselves.

**To verify before building:** whether an owner's acquisition run (`start_run`) is already triggered during onboarding, and how the menu task result is exposed to the owner app.

## First release scope

| In | Later |
|---|---|
| Menu capture (all five ways), review, global chip, gates | Payout-statement import to compare modeled fees with actual deductions |
| Verdict, ranked actions, apply/undo, copy plan | Local price context: competitor website/dine-in prices for comparable dishes (n and date shown, labeled as not delivery prices) |
| Grid per channel, receipt, what-if price slider | Peak-hour station minutes (kitchen load) |
| Bundle ideas, plan and app table | App pickup tiers |
| Fees and order mix settings | Saving plans per account; PriceWatcher link |

## Money model notes

- Direct pickup is the benchmark: card fee 3% + $0.30 (assumed, editable).
- Food cost is a % of the original menu price, so a delivery price change never changes food cost.
- Flat fees apply once per order. Tips and pass-through taxes are not earnings. Ads, funded promotions and refunds are separate and left out of v1.

## Fee presets (starting points, editable, never presented as the owner's contract)

| App | Plans (commission) | Notes |
|---|---|---|
| DoorDash | Basic 15%, Plus 25%, Premier 30% | Standard processing included |
| Uber Eats | Lite 20%, Plus 25%, Premium 30% | Some cities differ; Uber One adds points on Plus |
| Grubhub | Basic 5%, Plus 15%, All-access 20% | Courier delivery +10%, processing estimated at 3% + $0.30 |

Not verified against each app's own merchant terms. Do that before the Django release and store `source_url` and `as_of` with every preset. Third-party sources disagree on Grubhub.

## The fun (kept, in service of the decisions)

Receipt that prints line by line; split bar of where each dollar goes; "Apply" stamps; what-if slider that puts a ✓ on dishes that recover their direct-pickup dollars; monthly "paid to the apps" counter; underwater flags.

## Honesty rules (AGENTS.md)

- Prototype menu, costs and order counts are examples and labeled so. The signed-in tool shows the owner's data or an honest empty state.
- Dollar impacts say "if orders hold".
- No live provider calls in tests or page render. No payment or purchase flow.

## Django wiring (last)

- `apps/free_tools/delivery_planner.py`: `Decimal` calculator, decision rules, bundles, plan table. Unit tests reproduce the prototype's example table (patty melt $10.41 / $8.55 / $7.65 / $7.71 on direct / DoorDash Basic / Uber Lite / Grubhub Basic) and the $22.88 match price.
- New owner-menu app with migrations, capture views, `menu_required`, context processor, tests with mocked gateway and fetcher.
- Server-rendered planner, HTMX for recalculation and apply/undo, small JS for the receipt animation. Owner views stay `login_required` and organization-scoped.
- Catalog: replace "Early version"; keep the `delivery-app-fees` resource link.
