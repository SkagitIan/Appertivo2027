# Delivery Menu Planner (free tool) – plan

Replaces the early "Delivery Comparisons" page (`apps/workspace/delivery.py`, one blended order, no menu). Catalog key stays `delivery`.

## One-line pitch

Tap any dish and watch your dollars split up: food, packaging, labor, the app's cut, and what you keep. Then fix it with a price, a bundle, or "pickup only".

## Build order

1. This plan, finalized.
2. Interactive prototype as a published artifact (`docs/prototypes/delivery-menu-planner.html`). Tune the math, layout and feel there.
3. Wire into Django last: Python (`Decimal`) becomes the source of truth, tests reconcile to the cent against the prototype's numbers.

## First release scope

| In | Later |
|---|---|
| Menu grid: one column per channel, sortable, heat-colored | Payout-statement import to compare modeled fees with actual deductions |
| Tap a dish: receipt breakdown, plan switch, price-to-match-direct, price override | Peak-hour station minutes (kitchen load) |
| Global "raise app prices by X%" slider | Local price check against Appertivo comparable dishes (needs provenance review) |
| Bundle lab (PDF decision 1) | App pickup rates (DoorDash/Uber pickup tiers) |
| Does a higher tier pay? (PDF decision 2, labeled required volume, not a forecast) | PriceWatcher link to owner-confirmed recipes |
| Decisions per dish: Keep / Reprice / Bundle / Pickup only, with a copyable summary | Saving plans to the owner's account |
| Paste a menu ("Name, price" lines) or edit the example | Pull menu from website (user-triggered, existing website_research service) |

## Money model (per single-dish order, same menu price unless a delivery price is set)

```text
keep = price - commission - other% fees - processing(% + flat) - food - packaging - extra labor
match price = ceil((direct keep + food + packaging + labor + flat) / (1 - take rate))
take rate = commission% + other% + processing%
```

- Direct pickup is the benchmark: card fee 3% + $0.30 (assumed, editable).
- Food cost is stored as a % of the original menu price, so a delivery price change never changes the food cost.
- Flat fees apply once per order. Tips and pass-through taxes are never part of restaurant earnings.
- Ads, funded promotions and refunds are separate lines, entered by the owner, left out of v1.

## Fee presets (starting points, always editable, never presented as the owner's contract)

| App | Plans (commission) | Notes |
|---|---|---|
| DoorDash | Basic 15%, Plus 25%, Premier 30% | Standard processing included |
| Uber Eats | Lite 20%, Plus 25%, Premium 30% | Some cities differ; Uber One adds points on Plus |
| Grubhub | Basic 5%, Plus 15%, All-access 20% | Courier delivery +10% (toggle), processing is an estimate (3% + $0.30) |

Verify each preset against the app's own merchant terms before the Django release. Store `source_url` and `as_of` with every preset. Third-party sources disagree on Grubhub.

## The fun

- **Receipt that prints.** Each dish opens as a thermal-receipt breakdown; lines print in order.
- **Split bar.** The sale price breaks into food / packaging / labor / app cut / what you keep.
- **Verdict stamp.** Keep, Reprice, Bundle, Pickup only slams onto the receipt.
- **Live markup slider.** Drag it and cells flip to "back at direct-pickup dollars" one by one.
- **Delivery tax counter.** Monthly fees to the apps, counted up, with the same sales as direct pickup next to it.
- **Underwater badge.** Any dish that loses money on an app is flagged, with the loss per order.
- **Most underpaid dish.** The dish with the biggest drop from direct pickup gets called out.
- **Bundle lab.** Pair two dishes and see both the new-order gain and the cost if guests already ordered both.

## Honesty rules (from AGENTS.md)

- The prototype menu and costs are examples and labeled as such. The signed-in app shows the owner's real data or an empty state.
- Suggested verdicts show their rule (e.g. "keeps under 70% of direct-pickup dollars"). They are suggestions, not advice.
- Tier results are labeled "required volume", never a demand forecast.
- No live provider calls. No payment or purchase flow.

## Django wiring (last)

- `apps/free_tools/delivery_planner.py`: Decimal calculator for item/channel breakdown, match price, bundle, tier volume. Unit tests reproduce the prototype's example table to the cent.
- Server-rendered grid and receipt; HTMX partials for recalculation, small JS for the animations. Owner view stays `login_required` and organization-scoped.
- Optional model for saved dish decisions (org-scoped) after the first release.
- Catalog: replace "Early version" with the new page; keep the `delivery-app-fees` resource link.
