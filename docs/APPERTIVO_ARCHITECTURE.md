# Appertivo Architecture Map

**Status:** Working decision document  
**Date:** December 10, 2026  
**Purpose:** Establish the production architecture before adding more product features.

## 1. Product boundary

Appertivo is one restaurant workspace with several tools. It is not a collection of independent applications.

Every tool should use the same:

- User and organization
- Restaurant record
- Restaurant foundation data
- Acquired intelligence
- Entitlement and usage rules

The tool determines the analysis and the presentation. It should not create a competing acquisition pipeline for the same data.

## 2. Target system

```mermaid
flowchart TD
    A[Account] --> B[Restaurant workspace]
    B --> C[Entitlements]
    C --> D[Shared intelligence engine]
    D --> E[Product modules]
    E --> F[Reports and recommendations]
```

### Account

Owns identity and organization membership.

**Production code:** `apps.accounts`

### Restaurant workspace

Owns the restaurant a user operates, Google identity, foundation details, and workspace navigation.

**Production code:** `apps.restaurants`, `apps.workspace`

### Entitlements

Determines which tools the organization can use and how much usage remains.

**Current code:** `apps.workspace.models.ToolSelection` and `tool_catalog.py`  
**Target:** keep the catalog separate from payment and entitlement state.

### Shared intelligence engine

Acquires and stores reusable data:

- Google Places details
- Competitor venues
- Reviews
- Website sources and crawls
- Menus and menu items
- Search visibility
- Regional research
- Run status, retries, costs, and provider errors

**Current production direction:** `apps.market_data` and `apps.market_data.services.runner`

### Product modules

Product modules read shared intelligence and produce a focused result:

| Module | Primary output | Status |
|---|---|---|
| Competitive Analysis | Local competitive report and recommended moves | Working product |
| Review Analysis | Guest themes, praise, complaints, and demand signals | Capability to add to Competitive Analysis first |
| Menu Analysis | Menu structure, pricing, gaps, and opportunities | Product module; not a separate acquisition engine |
| Delivery Menu | Delivery suitability and contribution recommendations | Early working module |
| PriceWatcher | Invoice history and supplier price changes | Placeholder |
| Generate Specials | Specials based on available ingredients and menu | Placeholder |
| Track Links | Campaign link and click tracking | Working lightweight tool |

## 3. Production, internal, and experimental code

### Production path

The owner-facing path is:

```text
signup/login
  -> restaurant onboarding
  -> tool entitlement
  -> workspace
  -> owner competitive run
  -> shared market data
  -> scorecard/report
```

The working acquisition workflow is the `market_data` run/task system. It already handles task creation, background dispatch, retries, provider errors, budgets, competitor review, and report data assembly.

### Internal operations path

`apps.competitive_analysis` currently contains staff-facing research routes and an older/parallel research model set:

- `ResearchJob`
- `WorkflowExecution`
- `AnalysisRun`
- `AnalysisStage`
- `Finding`
- `Recommendation`

These are useful internal capabilities, but they should not become a second customer product path. Treat them as staff operations and legacy analysis infrastructure while the owner-facing path stabilizes.

### Experimental path

`workflow_experiment` and other isolated research folders are laboratories. They may test providers, prompts, extraction, and orchestration, but they are not part of the production architecture until deliberately promoted.

Experimental code must not become a new customer route or a new competing source of truth by accident.

## 4. The major duplication to resolve

There are currently overlapping data domains:

- `market_data.Venue` and `competitive_analysis` restaurant intelligence models
- `market_data.ExtractedMenu/MenuItem` and `competitive_analysis.Menu/MenuItem`
- `market_data.AcquisitionRun/Task` and `competitive_analysis.ResearchJob/WorkflowExecution`
- Owner workspace routes and staff research routes

### Decision

Use this boundary going forward:

| Layer | Responsibility |
|---|---|
| `market_data` | Provider acquisition, raw/normalized market assets, runs, tasks, and operational state |
| `competitive_analysis` | Customer-facing report outputs and derived analysis records |
| `workspace` | Authentication gate, navigation, entitlement gate, and product pages |
| `workflow_experiment` | Disposable experiments only |

Do not add another acquisition model for reviews or menus. First decide whether a new record is an acquisition asset or a derived report result.

## 5. Onboarding model

There should be one onboarding process with three stages.

### Stage 1 — Account

Create the user, organization, and membership.

### Stage 2 — Restaurant

Link or manually enter the restaurant. Load foundation data once and reuse it everywhere.

### Stage 3 — Product activation

Show free tools and paid tools. A user may:

- Select tools during signup
- Start from a tool-specific landing page
- Upgrade from inside the workspace
- Buy a bundle

All paths should end in the same entitlement record.

Competitive competitor selection is not onboarding. It is the first setup step inside Competitive Analysis after the tool is active.

## 6. Entitlement model

The current `ToolSelection` table is a useful prototype, but it combines catalog selection, mock checkout, and access control.

The target model is:

```text
Tool catalog
  -> purchase/subscription
  -> organization entitlement
  -> usage allowance
  -> product access
```

For now, `ToolSelection` can remain the implementation seam. Do not spread checks such as `status == "selected"` throughout product code. Centralize access decisions in one service so real billing can replace the mock checkout later.

## 7. Product rules

### Competitive Analysis

Owns the customer-facing market report. It may request an acquisition run, but it should read the shared market data after the run completes.

### Review Analysis

Begin as a capability inside Competitive Analysis:

- Review topic classification
- Praise and complaint themes
- Recent guest priorities
- Restaurant-versus-market comparisons

Promote it to a separate paid tool only after the underlying review analysis is useful and reusable.

### Menu Analysis

Use the shared menu acquisition output. It should not fetch or parse restaurant menus separately from Competitive Analysis or Delivery Menu.

### Delivery Menu

Use the same canonical menu items and add delivery economics. Delivery recommendations are derived output, not a second menu database.

## 8. What to freeze

Until this architecture is accepted, freeze:

- New placeholder tools
- New workflow frameworks
- New duplicate menu or review tables
- New onboarding variants
- New direct provider calls from product views
- New staff-only features exposed through the owner workspace

## 9. Recommended implementation sequence

### Phase 1 — Stabilize the boundary

1. Declare `market_data` the production acquisition engine.
2. Keep `workflow_experiment` out of customer routes.
3. Document which existing models are authoritative for each data type.
4. Centralize owner tool access in one service.

### Phase 2 — Finish Competitive Analysis

1. Make the working owner run reliable.
2. Add review analysis as an internal capability of the report.
3. Improve the report around decisions and recommended actions.
4. Make report snapshots repeatable and comparable month to month.

### Phase 3 — Promote shared capabilities

1. Make Menu Analysis a proper product module over shared menu data.
2. Make Delivery Menu a focused derivative of Menu Analysis.
3. Add real billing only after entitlements and usage are centralized.

## 10. Definition of architectural success

The architecture is working when:

- A restaurant is entered once.
- A provider is queried once when possible.
- Menus and reviews can serve several tools.
- A user can activate a tool from any entry point.
- Staff can operate and repair runs without exposing staff screens to owners.
- A new product mostly adds analysis and presentation, not another workflow engine.

## Bottom line

Do not rebuild Appertivo. Stop expanding the surface area and establish the boundary:

> One workspace. One shared intelligence engine. Multiple analysis modules. One entitlement system.

The next code changes should reduce duplication and clarify ownership, not add another feature.
