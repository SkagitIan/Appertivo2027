# Competitive Analysis: Data Acquisition Pipeline Plan

Status: **built (steps 1–9), mocked tests passing; live acceptance run (step 10) not yet done.** Scope is **data acquisition only**. Analysis is out of scope here.

PriceGap is a deliberately smaller acquisition lane. It collects only Places identity/location, the restaurant website pages needed to extract menus, and menu items/prices. It does **not** collect reviews, SERP results, social links, regional research, or trend tags.

Code: `apps/market_data/`. Run: `python manage.py acquire_market_data --restaurant <id>` then `python manage.py procrastinate worker` (or add `--inline`).

For price-check discovery cost comparisons, use `python manage.py benchmark_discovery --restaurant <id>` for a no-call plan. PriceGap discovery is staged by default: it searches 5 miles, stops when the local target is met, then expands to 10 and 20 miles only when the market is sparse. Configure the bands with `MARKET_DATA_PRICE_CHECK_DISCOVERY_RADII_MILES` and the five-mile stop with `MARKET_DATA_PRICE_CHECK_DISCOVERY_LOCAL_TARGET`.

## The line between acquisition and analysis

- **Acquisition** collects what the outside world says, stores it raw and normalized, with its source. Reshaping data (e.g., menu pages into menu item rows) is acquisition.
- **Analysis** compares, judges, scores, summarizes or recommends. It reads only from the database and never calls a provider.

| Acquisition (this plan) | Analysis (later) |
|---|---|
| Competitor set (AI with web search, verified in Places) | Positioning, threats |
| Places details | Business story / profile summary |
| Outscraper reviews | Review themes, sentiment |
| Firecrawl pages | Menu comparisons, pricing |
| Menu items extracted from pages, PDFs, images | Gaps, opportunities |
| SERP results (business and region) | Regional takeaways |

## What the experiment runs showed (7 runs, Dec 7 2026)

- Full runs took 5–8 min. Stages ran strictly in order; the crawl waited for reviews for no reason.
- Competitor discovery was **5** web-search passes: ~180k–230k input tokens, **$0.50–0.64 per run**, the largest acquisition cost.
- Firecrawl 429s (`Rate limit exceeded`) wiped out 4 of 10 crawls in one run. The plan allows **2 concurrent jobs**.
- Menu images were sent to OpenAI as remote URLs. Failed downloads caused `400 invalid image` and killed the whole menu call, or the model saw only `[MENU_IMAGE]` markers.
- Verification called Place Details for every candidate, then discarded most of them (25 calls to keep 12).
- Out-of-credits (`credit_balance_exhausted`) was recorded as menu "failed" instead of a clear blocked state.
- Firecrawl, Places and Outscraper costs showed $0 because no rates were configured. They are **unknown**, not free.

## Pipeline shape

```
PriceGap run starts (subject from onboarding: Place ID, website, location)
 ├─ staged Places discovery: 5 mi → 10 mi → 20 mi (stop early when enough local venues exist)
 │    └─ resolve/dedupe by Google Place ID
 └─ per accepted venue: minimal Place Details → website crawl → menu extraction
      └─ no reviews, SERP, social, regional or trend lanes
```

No fixed stage order. Each task starts once its inputs exist. A failed lane is recorded as a gap and the others continue.

## Data model (new app: `apps/market_data/`)

Shared data is keyed by business, **not** by organization or run, so one crawl or review pull serves every customer.

| Model | Purpose | Key fields |
|---|---|---|
| `Venue` | One real business, global (not org-owned) | `google_place_id` (unique), name, address, lat/lng, website, business_status, places_raw, places_fetched_at, places_expires_at |
| `Restaurant.venue` | Links an owner's restaurant to its `Venue` | one-to-one, backfilled from the onboarding Place ID |
| `CompetitorSet` | One discovery result for a subject venue | subject venue, model, prompt_version, raw_response, created_at, expires_at |
| `CompetitorEntry` | One AI-named candidate | set, rank, ai_name, ai_address, occasion (direct / date_night / drinks_social / family_casual / local_draw), reason, source_urls, match_status (matched / no_match / closed / too_far / is_subject), match_score, venue (nullable) |
| `VenueReview` | Normalized review | venue, provider, external_id (unique with venue), rating, text, published_at, owner_response, raw, retrieved_at, content_expires_at |
| `CrawlSnapshot` | One Firecrawl job | venue, start_url, remote_job_id, status, page_count, started_at, finished_at, expires_at, integration_request |
| `WebPage` | One crawled page | venue, snapshot, url, url_hash, content_hash, title, markdown, status_code, page_kind (home / menu / about / catering / events / other, rule-based), fetched_at |
| `MenuAsset` | A menu PDF or image found on a page | venue, page, source_url, sha256, content_type, byte_size, status (ok / invalid / too_large / download_failed). Bytes are not persisted, only the hash. |
| `ExtractedMenu` | One extraction result | venue, input_hash (pages + assets), model, prompt_version, status (complete / partial / not_found / failed / blocked), coverage_notes, ai_request |
| `MenuItem` | One item | menu, name, category, description, price_text, price_min / price_max (`Decimal`), variants, included_items, ingredients_explicit, ingredients_inferred, source_url, evidence_excerpt |
| `SearchResult` | One SERP result | venue or region, query, engine, position, title, link, snippet, published_text, raw, fetched_at, expires_at |
| `Region` | City-level market | city, region, country, last_fetched_at |
| `AcquisitionRun` | One run for one subject | organization, restaurant, competitor_set, status (running / complete / partial / blocked / failed), blocked_reason, started_at, finished_at, cost_summary |
| `AcquisitionTask` | One unit of work; drives the progress UI | run, venue, kind, status (queued / running / waiting_remote / succeeded / cached / skipped / failed / blocked), attempts, remote_job_id, next_check_at, error (bounded), started_at, finished_at |

All provider calls keep logging through `IntegrationRequest` and `AIRequest`, so provenance and cost tracking are unchanged.

## Lanes in detail

### 1. Competitor discovery (OpenAI + web search)
- **One** call instead of five. It asks for 15 candidates, each with name, address, website, occasion tag, reason and source URLs. Structured output, `search_context_size: low`.
- Remove the "Google Search grounding" wording left over from the Gemini version.
- Cached per subject venue for 90 days (configurable); can be force-refreshed.

### 2. Competitor resolution (Places)
- Text Search `"name, address"` with location bias, using a field mask that already returns id, name, address, location, businessStatus, websiteUri, types, priceLevel, rating, userRatingCount.
- Match scoring reused from the experiment (name/address similarity, threshold 0.52), plus a configurable distance cap. The subject's own Place ID is excluded.
- Candidates are processed **in rank order** and processing stops at 12 accepted.
- Place Details is called **only for accepted** competitors, and skipped when a fresh `Venue` already exists.

### 3. Reviews (Outscraper)
- One task per venue, run in parallel. Reuse the 90-day window with 15-day incremental refresh from the experiment.
- The review limit is set in configuration (the experiment's 5 was a test value).

### 4. Website crawl (Firecrawl, `POST /v2/crawl`)
- **Hard cap: 2 active crawl jobs across the whole system** (plan limit), enforced with a database slot check. A task that finds no free slot reschedules itself and does not fail.
- **Always send `limit`.** The default is 10,000 pages, and Firecrawl returns **402** when remaining credits can't cover `limit`. The experiment sent none. Start at 25 pages per venue (configurable).
- Cost from the docs: 1 credit per page, plus 1 credit per PDF page parsed. JSON format (+4 per page) is not used.
- Bounded crawl: `maxDiscoveryDepth: 2` (sitemap pages count as depth 0), `sitemap: "include"` (PDFs are often listed only in the sitemap), `crawlEntireDomain: true`, `allowExternalLinks: true` for one-hop menu links (external homepages are skipped by Firecrawl), markdown output, `onlyMainContent`, PDF parser on.
- Path filters reuse the experiment's lists. They match the URL **pathname** as RE2 regex: no look-around, one short pattern per term. The start URL must match `includePaths` or the crawl can return 0 pages, so `^/$` stays in the list.
- **Completion: webhook first, slow poll as backup.**
  - In production, the crawl registers a webhook (`crawl.page`, `crawl.completed`). A Django endpoint checks the `X-Firecrawl-Signature` HMAC and saves pages as they arrive.
  - A backup poll of `GET /v2/crawl/{id}` runs at a slow interval (60 s, configurable). The experiment polled every 3 s; the saved 429s were per-minute request limits (`Consumed (req/min): 3`), and polls likely count toward them.
  - Local development has no public URL, so it uses polling only.
- Reading results: stop on `status` (`completed` / `failed` / `cancelled`), then follow `next` for responses over 10MB until a page comes back empty. Never use a missing `next` as the stop condition.
- **Store pages immediately.** Firecrawl keeps results for only 24 hours.
- Record failures from `GET /v2/crawl/{id}/errors` (`errors`, `robotsBlocked`) as coverage gaps. `completed == total` does not mean no pages failed.
- A 429 is rescheduled after `Retry-After`.
- Priority order: subject first, then competitors in rank order.
- Cached per venue for 30 days. Pages are stored by URL and content hash.
- PriceGap requests markdown only and does not store social-link data. A provider-confirmed site-specific block is recorded on the shared venue; after two blocks, future PriceGap runs skip that website and exclude it from comparisons. A provider-wide outage still remains a run-level partial condition.
- With 2 slots, a first-time run for 13 venues means about 7 crawl waves. Smaller crawls and the shared cache are the main levers; a Firecrawl plan upgrade is the other.

### 5. Menu extraction (OpenAI)
- Pages are chosen with the experiment's rules (`prepare_pages`: URL/title keywords, price patterns, category words). Only menu pages are sent.
- **Text call:** one per venue with all menu-page markdown, including PDF text from Firecrawl's parser.
- **Image call:** separate from the text call. We download each candidate image ourselves, check the file signature (JPEG/PNG/WebP/GIF), enforce a size cap, and send it as base64. Bad images are skipped and logged; the rest still go through.
- Items from both calls are merged and deduplicated by normalized name plus price.
- Re-extraction happens only when `input_hash` changes (cached by inputs, model and prompt version), including force-refresh runs. Identical inputs never create a second `ExtractedMenu` or spend another extraction call.

### 6. SERP (business and region)
- Subject: 2 queries (`"Name" City`, plus a news query). Each competitor: 1 query (`"Name" City`).
- Region: about 3 queries per city (news, events, new openings), cached 14 days and shared across all customers in that city.
- Results stored raw. Interpretation belongs to analysis.

## Background jobs

- **Procrastinate** on the existing PostgreSQL. No Redis, no new paid service.
- The worker runs in the same Railway service as gunicorn. A small start script runs both and exits if either dies, so Railway restarts the service.
- Queues: `firecrawl` (slot-limited to 2), `openai`, `default`. Concurrency for each is configurable.
- Retries only for transient errors (timeouts, 429, 5xx), with backoff and an attempt cap.
- Out-of-credits and auth errors mark the run **blocked** with a clear reason; queued work for that provider pauses.
- Calls that can take minutes (OpenAI web search, Firecrawl) use start-then-poll, so web requests and workers never wait on them.

## Refresh windows (all configurable)

| Data | Default |
|---|---|
| Competitor set | 90 days |
| Places details | 30 days (existing policy) |
| Reviews | incremental after 15 days, 90-day window |
| Crawl | 30 days |
| Menu | re-extract only when inputs change |
| SERP (business) | 14 days |
| SERP (region) | 14 days |

## Cost controls

- Every call is logged with an estimate from configured rates, or marked **unknown**.
- New rate settings: `FIRECRAWL_COST_PER_PAGE_USD`, `SERPAPI_COST_PER_SEARCH_USD`, plus the existing Places/Outscraper/OpenAI rates.
- A per-run budget cap is checked before each paid task, using the existing `costs.py` reservation approach.

## Gateway changes (`AIGateway`)

All OpenAI calls stay in the gateway. It needs:
1. the web search tool option
2. image inputs (base64)
3. background mode with a poll method, so jobs can start a call and check back

## Kept, replaced, retired

- **Reused:** `GooglePlacesService` (adds a text search with location bias and the resolution field mask), `OutscraperService` (moved to `Venue`), `IntegrationRequest`, `AIRequest`, policies, cost reservation, and the experiment's page selection, crawl path lists and match scoring.
- **Replaced:** `research.py` stages `_identity_acquisition`, `_competitor_search`, `_source_discovery`, `_menu_acquisition`, `_marketing_research`, `_regional_market_research`; `website_research.py`.
- **Moved to analysis later:** `_restaurant_dna`, `_qualify_competitors`.
- **Not deleted in this work.** Old code is removed only after the new pipeline is in place and analysis has moved over. `workflow_experiment/` stays as a reference until then.

## Build order

Each step ships with mocked tests. No live provider calls in tests.

1. **Job infrastructure:** Procrastinate, settings, start script, AGENTS.md update, one smoke task.
2. **Models and migrations:** `Venue`, `Restaurant.venue` backfill, run/task models, data models.
3. **Gateway:** web search, image inputs, background/poll.
4. **Competitor discovery and resolution.**
5. **Reviews lane.**
6. **Firecrawl lane:** slots, start, signed webhook endpoint plus slow backup poll, `next` paging, error records, page store, page classification.
7. **Menu extraction:** text and images.
8. **SERP lanes:** business and region.
9. **Run orchestration:** completion rules, a progress status endpoint, admin visibility and cost summary.
10. **One live acceptance run** on The Corner Pub and La Conner Seafood. Paid; done only with your go-ahead.

## To verify before coding the matching step

These docs could not be reached from the build session. They are not filled in from memory.

- **Firecrawl (crawl page verified Dec 8 2026; rate-limits page not yet read):** whether the "2 jobs" limit is concurrent crawl jobs or concurrent scrapes (`maxConcurrency` defaults to the team limit); per-minute request limits for `POST /crawl` and `GET /crawl/{id}`, and whether polling counts toward them; whether `/scrape` and `/map` share the limit; the webhook secret setup.
- **OpenAI:** current web search tool name, parameters and per-call pricing; background mode polling.
- **SerpAPI:** current pricing and the engines used (Google, Google News).
