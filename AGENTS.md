# Appertivo2027 Project Instructions

## Mission

Build a dependable, easy-to-extend Django platform foundation for future AI-powered tools serving independent restaurant owners. The core advantage is reusable restaurant context, trustworthy data provenance, clear API cost controls, and a consistent AI provider gateway. This is an exploratory build: be free to try ideas and restructure, but be careful with money. Paid provider and AI calls are the only real cost, so every paid path needs a cap and a way to preview what it will spend.

## Current scope

The platform engine is reviewed and approved. It includes: Django project configuration, PostgreSQL, accounts and organization models, restaurant records, provenance-aware external data, Google Places and Outscraper service adapters, centralized Gemini/OpenAI calls, an internal Python tool registry, document/fact storage, activity events, Django admin operations dashboard, the public marketing site, owner login/signup, the signed-in owner app shell, and an installable PWA (manifest plus a minimal service worker).

## Explicit non-goals

- Tools, owner-facing or internal-only, are built when the product owner asks for them. An owner-facing tool that is not built stays labeled "Coming soon"; `apps/workspace/tool_catalog.py` is the source of truth for what exists.
- Read `docs/DESIGN_GUIDE.md` before UI work.
- Do not add billing, subscriptions, payment collection, marketplace purchases, native mobile apps, React, or an SPA. The public site may show planned tool pricing as marketing copy only (approved); nothing may take payment or imply a purchase flow exists.
- Do not add Celery, Redis, containers, or a separate MCP server. Background jobs use Procrastinate on the existing PostgreSQL (approved); the worker runs in the same Railway service as the web server (`bin/start.sh`).
- Railway deploys the `development` branch. Do not add other deployment automation (CI/CD pipelines, infrastructure-as-code) without asking.
- Do not make live provider calls in tests or as part of normal site rendering.

## Directory structure

- `config/`: settings, URL routing, ASGI and WSGI entry points.
- `apps/accounts/`: custom user, organizations, membership, homepage view, owner login/signup/logout.
- `apps/workspace/`: signed-in owner app (overview, competitive analysis, restaurant, settings, coming-soon pages) and PWA endpoints (manifest, service worker, offline page). The competitive analysis page is a scorecard built in `scorecard.py` from the restaurant's latest complete/partial `AcquisitionRun`: database reads only, no provider calls; with no finished run it shows the empty state. The page opens with "What stood out": 8 to 15 flip cards from the newest complete market synthesis run (bold headline and subtitle on the front; details and a next step on the back; empty state when no run exists), then, in order: Leaderboard, Price board, Local foods & dining trends, Market moves and Online presence, What guests talk about, Recommended actions (partials in `templates/workspace/scorecard/`). Market moves combine recent changes from every unexpired regional profile for the town. The overview's Competitive Analysis card says "New report" until the owner opens it (`AcquisitionRun.owner_viewed_at`).
- Staff toolbar (now a slim link bar; the buttons moved to the staff console below): `apps/workspace/staff_tools.py` adds a bar across the top of every `/app/` page for `is_staff` users only (context processor + `templates/workspace/_staff_bar.html`, POST `/app/staff/<action>/`, 404 for owners). Actions: Preview (no calls), Match menus (free), Refresh data (paid acquisition run), Menu AI and Review analysis (queued, capped), Run analysis (match, then queue both). Review analysis from the bar honors the owner's `CompetitorChoice` list (`runner.competitors_for_restaurant`). Add new staff operations here, not as owner tools.
- `apps/restaurants/`: canonical restaurant data, external identities, Places snapshots, reviews.
- `apps/integrations/`: data source registry, integration request log, provider adapters.
- `apps/ai_engine/`: provider and routing configuration, AI request/response records, gateway.
- `apps/context_tools/`: tool invocation records and in-process tool registry.
- `apps/activity/`: structured activity records and limited browser-event endpoint.
- `apps/documents/`: uploaded document metadata and sourced/extracted facts.
- `apps/seo/`: `robots.txt`, `sitemap.xml` (public pages only, built from `SITE_URL`), and the context processor for canonical/Open Graph URLs. Auth and signed-in pages send `noindex`.
- `apps/resources/`: public resource center (`/resources/`). Article metadata in `content.py`, bodies in `templates/resources/articles/<slug>.html`. No invented statistics; examples are labeled made-up.
- `apps/free_tools/`: public, no-account calculators (`/free-tools/`): delivery fees and menu price/food cost. Pure arithmetic in `calculators.py`; nothing is stored.
- `apps/ops_console/`: staff tooling, not an owner tool. Token-protected read-only JSON endpoint `/ops/query/` (404 unless `OPS_TOKEN` is set): SELECT-only guard in a read-only transaction (8 s timeout, 200 rows, account/session tables blocked) plus presets (runs, run, syntheses, synthesis, ai_calls, venue) a free re-read of a finished Outscraper response (`outscraper <request id>`), and two writes: `resume` (re-queues an interrupted report chain, same as the admin action) and `synthesize` (one capped open-prompt call, refused when the pack is over the cap or already analyzed). Client: `scripts/ops.py` (reads `OPS_URL`/`OPS_TOKEN` from the environment or `~/.ops_env`). Used to check run status and tune prompts against production data; otherwise read-only.
- `apps/admin_dashboard/`: custom Django admin operations view.
- `apps/market_data/`: competitive-analysis data acquisition. Shared `Venue` records keyed by Google Place ID (not organization), competitor sets, reviews, crawled pages, menus and search results, plus `AcquisitionRun`/`AcquisitionTask` and the Procrastinate task in `tasks.py`. Acquisition only: analysis reads these tables and never calls a provider. Plan: `docs/COMPETITIVE_DATA_PIPELINE.md`.
- `apps/review_analysis/`: standalone review analysis on stored `market_data.VenueReview` rows (never collects data, never called by acquisition). Extract per-review signals with a strict schema (`services/signals.py`), aggregate per venue in code (`summary.py`), compare the subject with competitors (`market.py`: code-calculated facts, AI interprets, code validates citations), orchestrated by `runner.py`. Run `python manage.py analyze_reviews --venue <place id> --dry-run` to see counts and planned AI calls; without `--dry-run` it makes paid AI calls, capped by `REVIEW_ANALYSIS_MAX_AI_CALLS`. Reviews already extracted with identical text are reused, never re-sent. Staff start it from Django admin (Review analysis runs → Add): Preview shows counts and planned AI calls with no calls, Start queues a Procrastinate job (`review_analysis.run`). Not yet exposed to owners.
- `apps/menu_analysis/`: master ingredient list and menu analysis (design: `docs/MASTER_INGREDIENT_LIST.md`). Owns the ingredient vocabulary (`Ingredient`, `IngredientAlias`, seeded by `seed_ingredients`) and links from dish items to ingredients, each with provenance (listed / described / inferred). Step 1 is code-only matching (`analyze_menus --venue <place id> [--dry-run]`, no AI calls). Step 2 (`--ai`) asks the model only about items code couldn't resolve: strict schema, evidence must quote the menu, new ingredients auto-approve, capped by `MENU_ANALYSIS_MAX_AI_CALLS`, and an item is never sent twice for the same text (`DishResolution.ai_checked_hash`); `--dry-run --ai` shows planned calls. Step 3 (`services/numbers.py`, `menu_numbers --venue <place id>`, free): per-venue and market ingredient/category/protein/allergen shares and prices (competitor median per venue, premium vs dishes without the ingredient); missing prices stay unknown. Step 4: other apps read it only through `apps/menu_analysis/api.py` (`dish_ingredients(venue)`, `ingredient_finder()`); review analysis adds a code-only ingredient section to each `MarketReport` (`review_analysis/services/ingredients.py`, in the JSON export). Step 5 (`services/regional.py`, shown by `menu_numbers`): local identity share, local gaps both ways, seasonality and style fit from the regional profile, with inferred terms labeled partly inferred. Step 6: staff page Django admin → Ingredients → "Menu analysis by venue" (menu coverage, unmatched items, ingredient/price/regional numbers; buttons: free code matching, and queue the capped AI pass as Procrastinate job `menu_analysis.resolve_ai`, never inside the request). The review-analysis ingredient section also lists requested ingredients (and whether competitors list them) and local interests vs. reviews. Menu, price and local facts reach the market report through `api.py` (`menu_market_numbers`, `regional_fit`): `review_analysis/services/menu_facts.py` picks a capped set of code-calculated facts (ids `m1`...), the same single AI call writes `menu_findings` citing them (prompt `review_market_v4`), and code puts each fact's numbers back and keeps gaps and inferred terms as hypotheses. Ingredient rows are ranked by distance from the competitor median, generic words last. Menu numbers leave drinks out (by menu section or drink-only ingredients); price medians use main-course items only (starters, sides, desserts, kids left out) and protein, seafood, produce and grain categories only; ingredient gaps need a competitor median of at least 3% of dishes; plus your price per main protein vs. competitors (not cross-dish premiums, which just compare entrees with sides); ingredient gaps need at least half the competitors listing it, openings must be local ingredients, and local findings naming one specific restaurant are not treated as openings. Many menus (fine dining especially) publish no prices: that is normal, never a gap. Price facts need at least 3 competitors with prices and state how many (`price_coverage` in the numbers); Google's price level is a coarse fallback fact (`price_tier`). The JSON export includes `menu_context` (all menu/price/regional numbers). Reads `market_data` and owner menu tables; other apps read it only through a small function.
- `apps/market_synthesis/`: experiment. Builds one text data pack of the whole market (venues, every food menu item, every review with text, regional profile, code-calculated numbers; drinks left out) with row ids (menus include drinks; also venue hours, review weekday and owner replies, code-built price ladders and $5 price bands, keyword aspect counts, dish-to-review mentions, and venues guests name), sends it in ONE capped call (`MARKET_SYNTHESIS_*` settings; model blank = provider default, set `MARKET_SYNTHESIS_MODEL` for the strongest), and checks the answer in code: unknown evidence ids and numbers not in the pack are dropped with the reason kept, and a finding must cite at least two kinds of rows (one or two cited reviews cap its confidence at low) (prompt `market_synthesis_v6`, written for an owner who wants "I never saw that" moments: workings first, per-category reports, then lens-tagged findings with a question for the owner). `python manage.py synthesize_market --venue <place id>` previews only (sections, approx tokens vs `MARKET_SYNTHESIS_MAX_INPUT_TOKENS`); `--run` makes the call. Identical packs are never re-sent to the same provider and model. `MARKET_SYNTHESIS_COMPARE_PROVIDER` (default gemini), `_COMPARE_MODEL` and `_COMPARE_MAX_OUTPUT_TOKENS` (default 48000, since Gemini counts its own reasoning against the limit) set the second model for side-by-side tests. The pack also holds a code-built review timeline per venue (rows `T..`: volume, rating and recency by month) and, when the review analysis has been run on those reviews, `A..` rows aggregated from its stored per-review signals (topic mix, dishes with praise and complaint counts, repeated requests, occasions, comparisons, ingredients praised at rivals that the subject's menu lacks; read through `apps/review_analysis/api.py`), so run review analysis first. Prompt `market_synthesis_v7` lists lenses; `market_synthesis_open_v3` gives minimal direction (8 to 15 candidates, each with `headline`, `subtitle`, `next_step`, rated for surprise and sorted by that rating); the pack lists rows under venue headers, drinks as one short line, and leaves out ingredients already in the description to save tokens. `apps/market_synthesis/api.py` (`wow_moments(venue)`) gives the newest complete run's findings to the owner page. Staff bar: Full-context preview / Full-context run / Full-context run (compare model) / Full-context run (open prompt) (queued job `market_synthesis.run`); results and the exact pack text are under Django admin → Market synthesis.
- `apps/menu_acquisition/`: owner menu intake. Takes the menu an owner submits and extracts it into the canonical menu tables (`competitive_analysis.Menu`/`MenuItem`).
- `apps/delivery_builder/`: the free Delivery Menu Autopilot (`/app/delivery/`). The owner presses one button, no settings. One capped AI call (job `delivery_builder.run`, queue `openai`, prompt in `prompts.py`, tuned in the prompt lab) reads the data pack (`market_synthesis.build_pack`: their menu, guest reviews, nearby competitor menus and prices, regional rows; plus their submitted menu as `O` rows) and returns: a delivery menu ranked by margin signal plus guest favorites and how well it travels (prompt `delivery_v4`; $ "Best margin" badge, reason per dish, price from their own menu), 5 or 6 launch ideas from their own ingredients (a suggested price only when their menu has prices, clamped near their prices), and gaps vs. nearby menus. Checked in code (`services/build.py: check`): dish names must be on their menu, add-ons are dropped, risky-to-travel dishes are never "on", evidence ids must exist in the pack. Margin is a judgment, never a measured food cost, and the page says so. Caps: `DELIVERY_BUILDER_MAX_PER_DAY` (3 per organization), `_MAX_INPUT_TOKENS` (120000); identical builds (same prompt and data) are reused with no call. Preview: `python manage.py build_delivery_menu --restaurant <id> [--run]`; from a terminal `scripts/ops.py delivery_build <id> [--run]` and `delivery_show <build id>`. Competitor rows come from stored data only (no delivery-platform data is read). `apps/delivery_menu/` now holds only the old Autopilot's saved tables (kept for account export); its views and slider math were removed.
- `apps/specials/`: the free Generate Specials tool (`/app/specials/`). One short AI call through `AIGateway` per new ask (a sync call from the view, the one exception to "provider work runs as jobs"), capped by `SPECIALS['MAX_PER_DAY']` per organization (10), 1200 input characters, and identical asks are answered from the saved `SpecialRequest`. Context (menu names and prices, local ingredients) comes from `apps/workspace/menu_source.py`. Preview/run: `python manage.py draft_specials --restaurant <id> --ingredients "..." [--run]`.
- `apps/competitive_analysis/`: now only the canonical owner-menu store: `Menu`, `MenuItem`, `EvidenceRecord` (and a slim admin). The old research pipeline, `/staff/research/` pages, `run_analysis` command and demo pages were removed (their tables were empty in production). Used by `menu_acquisition` and `delivery_builder`. Menus extracted from a venue's website live in `market_data.ExtractedMenu`. Provider data policies live in `apps/integrations/services/policies.py`.
- `templates/`, `static/`: maintainable Django templates and site CSS. `templates/site/` is the shared public layout, `templates/auth/` login/signup, `templates/workspace/` the signed-in app, `templates/pwa/` the service worker and offline page. `static/site/css/appertivo.css` is the exported design's CSS concatenated in its original cascade order; `static/site/css/django-compat.css` holds Django-specific overrides. Staff research pages and the two demo pages still use the older `workspace_base.html` shell.
- `docs/API_INTEGRATIONS.md`: official provider API references checked during implementation.
- `manage.py`: Django management entry point.

## Architecture: apps and tools

How to decide where new work goes. The aim is that a new tool reuses pieces instead of copying them.

- **Three layers.** (1) *Acquisition* collects and stores outside data (`market_data`, `menu_acquisition`). (2) *Analysis* reads stored data and produces results (`review_analysis`, later a menu analysis app). (3) *Tools* are what people use: owner-facing (`workspace`, `free_tools`, `delivery_builder`) or internal staff-only tools (admin actions, management commands, `/staff/` pages). Both are thin: they run analysis and present it. Internal tools don't need a `tool_catalog.py` entry, and owners must never reach them.
- **One analysis app per kind of analysis.** It owns its tables, has one entry function (like `run_review_analysis(run)`), and has a management command with a `--dry-run` that prints counts and planned paid calls. It never collects data and never calls a provider except through `AIGateway`.
- **Apps don't import each other's internals.** When one analysis needs another's output, read the output tables through a small function, or put the shared thing in the data layer (for example a master ingredient list keyed by venue and menu item that both menu and review analysis read). Two analysis apps should not depend on each other.
- **Tools don't compute.** A tool or the scorecard calls analysis and formats the result. Analysis logic (counting, matching, comparing) does not belong in views, templates or `scorecard.py` (the scorecard's keyword review topics predate this rule and should move to `review_analysis` when it is wired in).
- **Shared by two or more apps means shared code.** The first copy may live in its app. When a second app needs it (AI call caps, strict-schema validation, evidence checks), move it to one shared place instead of copying again.
- **New app vs. extend an app.** Make a new app for a new kind of analysis, a new tool with its own tables, or a new data source. Extend an existing app for a new field, a new view of the same data, or a change to the same analysis.
- **Asking for a feature.** Say what it does for the owner, where it appears (free tool, paid scorecard, staff only), what stored data it needs, and whether it makes paid calls and the limit per use. Decide new app vs. extend from those answers before writing code.

## Coding standards

- Prefer straightforward Python and Django conventions. Use readable names and small functions; avoid clever abstractions and unnecessary dependencies.
- Keep user-facing copy direct and accurate. Do not claim unbuilt restaurant tools exist: tools that are not built must be labeled "Coming soon", and illustrative numbers or previews must be labeled as examples. The signed-in app shows real data or an honest empty state, never invented figures.
- Use timezone-aware Django timestamps and `Decimal` for monetary values.
- Keep migrations checked in with the source changes that require them.
- Add automated tests for behavior changes. External services must be mocked in tests; never rely on live credentials.
- Do not add a dependency without a clear need and update `requirements.txt` and setup documentation.

## Django conventions

- Use Django templates and server-rendered views. HTMX may be introduced for focused interactions; JavaScript should remain minimal.
- Keep request parsing, permissions, and response handling in views; put vendor API logic in `services/` modules.
- Models store important queryable fields in typed columns. JSON fields are for provider payloads, snapshots, and genuinely flexible metadata.
- Use the custom `accounts.User` from the first migration onward.
- Enforce organization scoping and permissions at the service or view boundary before adding user-facing workflows.
- Keep admin views authenticated through Django's admin site.

## Service-layer conventions

- All OpenAI and Gemini calls must go through `apps.ai_engine.services.gateway.AIGateway`.
- Integration API calls must go through adapter/service classes in `apps/integrations/services/`. Never call providers from a model, template, or view.
- Services should accept injectable keys/timeouts or clients when practical so tests can mock them.
- Every outbound request gets a request ID, safe metadata, start/end status, latency or completion time where available, and bounded error text.
- Do not log credentials, authorization headers, passwords, full sensitive user submissions, or unredacted secrets.
- Use retries only for transient failures; use explicit timeouts and configurable retry counts.

## Email, SEO, and Track Links

- Transactional email goes through `apps/accounts/emails.py` (`send_templated_email`; never raises). Set `EMAIL_HOST` and related variables for SMTP; with none set, messages print to the console. Reset and welcome links use `SITE_URL`, never the Host header.
- Set `SITE_URL` in production: canonical tags, Open Graph tags, JSON-LD, the sitemap, and emails all use it.
- Track Links (`apps/workspace/links.py`, `/l/<code>/`) is the first built free tool (detail page: QR code via `segno`, 14-day chart, per-place `?src=` variants). It stores a timestamp and an optional `?src=` label per visit, nothing about the visitor. Destinations must be http(s) and not on our own host; 100 active links per organization.

## Onboarding and tool selection

- Signup creates only the account. `/app/onboarding/` then finds the restaurant with Google Places Autocomplete (custom-styled, session token), the owner confirms, and one Place Details call stores the foundation data. Only place IDs the visitor was actually shown can be claimed; one Google place belongs to one account.
- Run `python manage.py ensure_google_places_policy` (30-day retention by default; never overwrites an existing policy). The retention period is the product owner's choice and has not been reviewed against Google's current terms.
- Autocomplete and Place Details need `GOOGLE_PLACES_API_KEY`. Cost estimates (`PLACES_*_ESTIMATED_COST_USD`) are optional; when unset the cost is logged as unknown.
- Tool choices are saved in `workspace.ToolSelection`. The checkout is a mock (`apps/workspace/billing.py`): it records the selection and charges nothing. Replace it with Stripe Checkout later; do not imply a purchase happened.
- Toasts (`static/site/js/toast.js`) report background actions; Django messages render through the same region.

## Market data acquisition

- Run `python manage.py ensure_market_data_policies` once per database (creates Google Places, Outscraper, website and SerpAPI policies, 30-day retention by default; never overwrites). Production mode needs these rows.
- Start a run from the Restaurant admin ("Start market data acquisition run" action) or with `python manage.py acquire_market_data --restaurant <id>` (queues it) and run the worker with `python manage.py procrastinate worker`. `--inline` runs everything in one process for local testing. Both make paid requests.
- Website crawl (`services/crawl.py`) tries a free plain-HTTP fetch first (`services/freecrawl.py`, `MARKET_DATA_FREE_CRAWL`, default on; off under the test runner): same-site pages only, robots.txt respected, public hosts only, up to `FREE_CRAWL_PAGE_LIMIT` (12) pages in `FREE_CRAWL_MAX_SECONDS` (75), menu PDFs read with pypdf, JavaScript-app shells detected in code. It is accepted only when it finds menu evidence (a menu-looking page with text, or a page with several prices); otherwise Firecrawl runs, and the reason is kept on the crawl task and in an `IntegrationRequest` (`website`/`free_crawl`). Firecrawl is an optional provider (`runner.OPTIONAL_PROVIDERS`): when it is out of credits the run ends `partial` and the report chain still runs; crawl tasks then skip instead of block. Ops: `scripts/ops.py probe <url>` (free verdict on any URL) and `retry_crawls <run id>` (re-queue blocked crawls; free fetch first).
- Firecrawl allows at most `FIRECRAWL_MAX_ACTIVE_JOBS` (plan: 2) crawls at once; always send a crawl `limit`. Store crawl pages immediately (Firecrawl keeps results 24 hours).
- Outscraper calls are async (submit, then poll `/requests/{id}`), at most `MARKET_DATA_OUTSCRAPER_MAX_ACTIVE` in flight (`services/outscraper_jobs.py`).
- Every paid provider response is kept on `integrations.IntegrationRequest` (`raw_response` bounded by `PROVIDER_RAW_MAX_BYTES`, default 300 KB, kept `PROVIDER_RAW_RETENTION_DAYS` (30); `PROVIDER_RAW_STORE=false` turns it off): Outscraper reviews (slimmed to place facts and each review text, rating, date and owner reply, no author details) finalized when the result is read, Firecrawl crawl page list, SerpAPI and Places text-search payloads. Read them with `scripts/ops.py api_calls`, `api_response <id>`, `ai_response <id>`. Outscraper review requests send `ignoreEmpty` and the parser also drops reviews without text (`MARKET_DATA_REVIEW_IGNORE_EMPTY`, default true). Yelp and Tripadvisor are not collected (removed Dec 2026: Outscraper's Yelp requests stalled and the data was not trusted). `PlatformListing` rows and `yelp`/`tripadvisor` reviews from earlier runs stay in the database but are not exported.
- Out-of-credit and missing-key errors block the run with a clear reason; transient errors retry with backoff; other failures are recorded as data gaps.
- Each run also collects: a regional culinary profile (one OpenAI web-search call per town, `services/regional.py`, cached `MARKET_DATA_REGION_PROFILE_CACHE_DAYS`, every finding keeps sources; unsourced ones are stored as inferences), and social profile links from crawled page links and name-search results (`services/social.py`, no provider calls, presence only).
- Menus are tagged with dining-trend tags (`services/menu_tags.py`, one call per menu, best effort) on the cheap `low_cost` route (Gemini by default; override with `MARKET_DATA_MENU_TAG_PROVIDER`/`_MODEL`). Cached menus get tagged once on the next run. Railway sets `MARKET_DATA_MENU_TAG_PROVIDER=openai` (the Gemini key returned 402). An account or billing error stops tagging for the rest of the run. The regional prompt v2 adds 10–15 sourced local interests; bumping `PROMPT_VERSION` forces one new research call per town.
- Competitive Analysis is an approved, owner-started tool (product owner, 2026-12-09). Choosing it at checkout (mock on this dev server) lands the owner on `/app/competitive-analysis/`, which starts an `owner_review` run: discovery and resolution run, then the run waits while the owner unticks competitors (remembered as `CompetitorChoice` exclusions) or adds them with Places autocomplete (cap `MARKET_DATA_MAX_OWNER_COMPETITORS`, 15). Per-competitor collection starts only after they confirm; the page polls `/app/competitive-analysis/status/` and an email goes out when it finishes. Limit: `MARKET_DATA_OWNER_RUNS_PER_30_DAYS` (1) per organization; staff runs don't count and also honor owner choices. Lift the limit when real billing is live.
- Review backfill (staff): `python manage.py backfill_reviews --venue <place id> [--days 120] [--limit N] [--dry-run]` or the staff-bar "Backfill reviews" button (queued job `market_data.backfill_reviews`). One paid Outscraper request for one venue, only reviews with text, capped by `MARKET_DATA_BACKFILL_MAX_REVIEWS` (200) and `MARKET_DATA_BACKFILL_DAYS` (120); a second request for the same venue within 15 minutes is refused; the cost shows as unknown unless `OUTSCRAPER_ESTIMATED_COST_USD` is set.
- Report chain (`apps/workspace/report_chain.py`, job `workspace.build_report`): when an owner-started run finishes collection it queues one job that matches menus, runs the menu AI pass, review analysis and the open-prompt synthesis (the "What stood out" cards), then emails the owner. Each step keeps its own cap; `REPORT_CHAIN_MAX_AI_CALLS` (100) caps planned AI calls across the chain and `REPORT_CHAIN_ENABLED=false` turns it off (the owner is then emailed at collection end). Dry run: `python manage.py build_report --restaurant <id>` (`--run` spends). Skips and stops are kept in `AcquisitionRun.report_note`; stage in `report_stage`. Owners also get an email when the competitor list is ready and one reminder after `MARKET_DATA_LIST_REMINDER_HOURS` (24); the progress page shows a "Found so far" feed from finished task result lines. Inline dispatch (tests, `--inline`) skips the chain. The chain is resumable: it takes a Postgres advisory lock per run, and two watchdog jobs (20 and 60 minutes after queueing) restart a chain killed by a deploy; Django admin → Acquisition runs → "Resume the report chain" does the same by hand. Before matching, the chain tops up the owner's reviews once: if fewer than `MIN_SUBJECT_REVIEWS` (30) reviews with text fall in the last 90 days, it fetches 180 days (`TOPUP_DAYS`) with the capped backfill request. If the subject has no solid menu (under `MENU_UPLOAD_MIN_ITEMS` 12 items; a partial menu with enough items is accepted) the run waits at stage `needs_menu`: the report page asks the owner to upload a PDF, photos or pasted text (`market_data/services/menu_upload.py`; files checked by signature, 8 files, 10 MB each, 8 PDF pages, 3 submit rounds per run; read by job `market_data.process_menu_upload`, bytes cleared after reading; result is an `ExtractedMenu` with `origin="owner"`, which `ExtractedMenu.current_for` prefers) or continue without it. Plan: `docs/COMPETITIVE_ANALYSIS_PRODUCT.md`.
- Menu prep starts at onboarding too (`start_menu_prep`, run kind `prep`): a free website fetch only (never Firecrawl) and one cached menu extraction, so Delivery and Specials start prefilled from `ExtractedMenu`. Skipped when a menu exists, a prep ran in the last 30 days, or there is no website. Scorecard and staff pages only read `full` runs.
- Local research starts at onboarding: once the restaurant's Google data is saved, a background `region` run (one regional profile, `start_region_research`) is queued, paid tool or not. The scorecard ignores `region` runs.

## Data provenance rules

- Preserve raw provider payloads separately from normalized canonical fields.
- Record provider/source, retrieval time, requested fields, request ID, and cache expiry for imported facts.
- Keep user-submitted or user-verified facts distinguishable from third-party data and AI-generated inferences.
- Do not silently overwrite verified user information with provider or AI output.
- Retain source links and excerpts for extracted facts when available. Treat extracted values as unverified until reviewed.
- Respect provider terms, attribution requirements, retention rules, and regional restrictions before exposing imported content in a product UI.

## AI provider rules

- Provider keys remain in environment variables or a future secret manager. Never store keys in the database or source control.
- Model names, provider availability, timeouts, retries, routing, input/output limits, and per-token pricing remain configurable.
- Verify current official provider documentation before changing API request formats, model defaults, limits, or price estimates.
- Save provider/model, request ID, task category, token usage where returned, response, elapsed time, estimated cost, and failure details.
- Estimated cost must be marked unknown when current pricing data is not configured. Do not infer free-tier allowances or current prices.
- Enforce input/output limits before making external calls. Add budget safeguards before enabling user-facing generation.
- Avoid sending personally sensitive information unless the workflow requires it and the user has been informed.

## Privacy and security

- Keep `.env` out of Git. Use `.env.example` with blank or clearly fake values only.
- Never render API keys, authorization headers, password fields, or secret environment values in admin pages or logs.
- Validate upload size, extension, MIME type, and access scope before enabling document upload workflows.
- Browser event tracking must be opt-in through explicit `data-track` attributes and should record only a small allowlisted event name and non-sensitive element identifier.
- Do not record text typed into inputs, form values, passwords, API keys, or arbitrary DOM text.
- Preserve CSRF protections and use Django's escaping and permission systems.
- Signed-in owner views must be `login_required` and query only through the user's own organization memberships (`apps/workspace/services.py`). Owners must never reach the staff-only research tools or paid enrichment.
- The service worker may cache only the offline page. Never cache signed-in pages, API responses, or account data.
- Before production, set `DEBUG=false`, a unique secret key, secure cookie and HTTPS settings, allowed hosts, and a production static/media strategy.

## API cost controls

- Spend is the one thing to guard. Any command or job that makes paid provider or AI calls must (a) have a per-run cap that is checked before the call, (b) offer a dry run that shows counts and planned calls without spending, and (c) skip work whose inputs are unchanged (cache by input hash). Review analysis uses `REVIEW_ANALYSIS_MAX_AI_CALLS` and identical reviews are never re-sent.
- Use Places API (New) field masks; never request wildcard fields in production.
- Cache repeatable reads with explicit, configurable TTLs and allow deliberate force-refresh behavior.
- Request only fields needed by the current workflow. Track requested fields and estimate costs only from configured rates.
- Treat quota and pricing as provider/project configuration that may change. Do not copy historical free quotas into code.
- Keep Outscraper review limits and timeouts bounded and configurable. Do not run costly enrichment as a page-render side effect.
- Keep external enrichment user-triggered or explicitly scheduled. Long provider work runs as `market_data` jobs, never inside a web request.

## Testing requirements

- Run `python manage.py check`, migrations checks, and `python manage.py test` after implementation changes when a local database is available.
- Tests need a local PostgreSQL (`POSTGRES_*` variables; the test database is created automatically). Mocks only, no live credentials.
- Tests must cover routing, permission checks, normalization, cache behavior, error logging, and safe browser-event payloads as those features mature.
- Mock provider SDK clients and HTTP requests. Never make paid API calls in automated tests.
- Verify homepage and admin dashboard responses using Django's test client after template or URL changes.

## Local development commands

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env  # only when a local .env does not already exist
python manage.py migrate
python manage.py createsuperuser
python manage.py check
python manage.py test
python manage.py runserver
```

Never replace an existing `.env` while following setup instructions. Keep credentials local and do not print them in terminal output.

## Railway considerations

- "Push it" from the owner means: commit, push the working branch, merge it into `development` (Railway deploys `development`), push, and confirm the Railway deploy succeeded. Run the tests first.
- Use Railway's managed PostgreSQL and environment variables; do not ship local credentials.
- Apply migrations as an explicit release/startup step and provide a production WSGI server.
- Configure static assets, persistent/private document storage, HTTPS proxy headers, allowed hosts, trusted CSRF origins, health checks, database connection behavior, and backups before accepting users.
- Keep local development and production settings aligned without embedding secrets or deployment-specific values in source.

## Building tools

The foundation was reviewed and approved by the product owner on 2026-12-09, and tools are built on it as the owner asks. What every tool keeps working (not a checklist to weaken, just the baseline): schema and migrations checked in, organization scoping, all AI through the gateway with mocked tests, caching and provenance for provider data, safe document handling, admin visibility with cost and error summaries, and a reproducible local setup. Currently built: Delivery Menu Autopilot, Track Links and Competitive Analysis (owner-started, with a competitor review step); see `tool_catalog.py` for the full list and status.


## Added overnight 2026-12-11

- **Design:** read `docs/DESIGN_GUIDE.md` before touching any page. Tool pages use `ft-*` classes in `static/site/css/free-tools-app.css`.
- **Sample report:** `/sample-report/` (`apps/workspace/sample_report.py`) clones a finished run's report with venue names and hosts replaced and competitor names blurred. Off (404) until `SAMPLE_REPORT_RUN_ID` is set; staff must read it first. `/tools/restaurant-competitive-analysis/` and `/tools/menu-profit/` redirect there when on, else home.
- **Rate limits:** `apps/accounts/ratelimit.py` (`@rate_limit(scope, limit, window_seconds)`, DB-backed `RateLimitHit`, 429 with Retry-After) on login, signup, password reset, Specials generate, Delivery import, menu upload, export and delete.
- **Account data:** Settings has "Download my data" (`export_account`) and "Delete my account" (`delete_account`: sole-member organizations are removed; needs password and typing DELETE; staff cannot self-delete). Code in `apps/accounts/account_data.py`.
- **Ops:** `/healthz` (200/503), `/contact/`, `python manage.py purge_expired` and the nightly Procrastinate task `market_data.nightly_housekeeping`. Staff runbook: `docs/RUNBOOK.md`; regression map: `docs/COMPETITIVE_REGRESSION.md`.
- **Tests** run serially (`--parallel` fails to pickle); a fast password hasher is used under the test runner.
- **Getting-started emails** (`apps/workspace/lifecycle.py`, hourly Procrastinate task `workspace.lifecycle_emails`, `python manage.py send_lifecycle_emails [--run]`, dry run by default): a nudge 1 day after signup if no tool was tried, and a check-in after 7 days. One of each per user (`LifecycleEmail`), skips staff and anyone who unsubscribed (`User.lifecycle_emails_off`, signed `/unsubscribe/<token>/`, confirm by POST), only accounts created on or after `LIFECYCLE_EMAILS_SINCE`, capped by `LIFECYCLE_EMAILS_MAX_PER_RUN` (50), `LIFECYCLE_EMAILS_ENABLED=false` turns it off. Account emails (reset, report ready) are not affected by unsubscribe. Email goes out through `CLOUDFLARE_API_KEY` (`apps/accounts/cloudflare_email.py`) when set.

- **Staff console** (`apps/staff_console/`, `/staff/`, staff only, 404 for everyone else): Customers list with flags (no venue, thin menu, few recent reviews, run failed or waiting on a menu), and a per-customer page where each former toolbar button is an action card with a plain description, a free/paid tag and a note from the customer's real data on whether it is worth doing (`customers.py`). Actions run through `staff_tools.perform(request, restaurant, name)`, so caps and previews are unchanged. Also: send the owner a password reset email. Add new staff or customer-service operations here.
- **Prompt lab** (`apps/prompt_lab/`, `/staff/lab/`): test a prompt without running the pipeline. Pick a context (a restaurant's data pack built free, a saved synthesis pack, or pasted text), edit the system prompt and instruction, choose the format (free text, report-card findings, full analysis, or a custom JSON schema) and run ONE call as the job `prompt_lab.run`. Answers are shown as cards (findings with the production checks applied: unknown ids and numbers not in the pack are dropped with the reason), text or readable lists, never just JSON; evidence ids are chips that show the row. "Edit & rerun" reuses the same context so only the prompt changes; compare two runs side by side with a prompt diff. Caps: `PROMPT_LAB_MAX_RUNS_PER_DAY` (40), `PROMPT_LAB_MAX_INPUT_TOKENS`, output limit, and an identical run (same prompt, context, model) is answered from the saved one. Promote a prompt by editing `apps/market_synthesis/prompts.py`. From a terminal: `python scripts/ops.py lab_run params.json`, `lab_show <id>`, `lab_list` (`ops_console` action `lab_run`), so a prompt can be tested, read, changed and retested without the browser.

- **Delivery product page and brand mark:** public page `/tools/delivery-menu-autopilot/` (`apps/free_tools/views.py: delivery_autopilot`, template `templates/free_tools/delivery_autopilot.html`, styles `static/site/css/product-page.css` `pp-*`; JSON-LD, sitemap entry; the example output is labeled made-up). Brand artwork `static/site/img/delivery-menu-mark.svg` is the hero visual and the dashboard tile background (`.tool-tile[data-tool="delivery"]` in `app-tiles.css`). Delivery prompt is `delivery_v6`: it gets a RESTAURANT PROFILE (Google Places types, price range, editorial summary, service flags, location) and the regional profile with an explicit location header. Specials also gets location and regional context.
