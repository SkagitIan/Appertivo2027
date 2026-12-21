# Competitive Analysis — Phase 1 Implementation

## Scope

Phase 1 adds the `competitive_analysis` Django app as a reusable intelligence data layer. Product-specific report generation, payment, subscription management, and customer-facing competitive recommendations remain out of scope.

The implementation reuses the existing restaurant records, Google Places adapter, Outscraper adapter, AI gateway, integration request logs, organization memberships, activity log, and Django admin.

## Google Places field masks

The app uses purpose-specific masks. Google requires an explicit mask for Place Details and Text Search; wildcard masks are rejected by the app. The current defaults are:

| Request | Mask strategy | Why |
|---|---|---|
| Autocomplete | `suggestions.placePrediction.placeId`, `suggestions.placePrediction.text.text`, `suggestions.placePrediction.structuredFormat` | Enough information to distinguish similarly named restaurants in the staff selector. |
| Text Search | `places.id`, `places.displayName`, `places.formattedAddress`, `places.shortFormattedAddress`, `places.location`, `places.primaryType`, `places.primaryTypeDisplayName`, `places.types`, `places.businessStatus`, `places.googleMapsUri`, `places.websiteUri`, `places.priceLevel`, `places.rating`, `places.userRatingCount` | Candidate discovery and first-pass qualification signals. |
| Place Details | identity, address, type, status, contact, website, opening-hours, price, rating, service-attribute, accessibility, parking, payment, and positioning fields | Full subject and selected-competitor snapshot used by Phase 1. Google reviews are excluded because Outscraper is the configured review acquisition source. |

The discovery mask intentionally includes rating, review count, price level, and website because those are useful qualification signals. That means it uses a higher Google SKU than an ID-only discovery request. This is acceptable for the internal Phase 1 tool and is tracked through `IntegrationRequest.fields_requested` and the configured request estimate. If cost becomes material, the discovery mask can be reduced to the Pro-tier identity fields and rating/price can be requested only for shortlisted candidates.

Price checks now have a reversible adaptive discovery strategy. Set `MARKET_DATA_PRICE_CHECK_DISCOVERY_STRATEGY=adaptive` to start with four menu-derived queries, one center tile, and one page; the sweep expands only when it has fewer than the configured candidate target and falls back to the legacy sweep when coverage is too sparse. Adaptive requests use `PLACES_TEXT_SEARCH_DISCOVERY_FIELDS`; website data is obtained by the lean `PLACES_PRICE_CHECK_DETAILS_FIELDS` request before a competitor crawl. The default remains `legacy` until the staff benchmark passes the near-parity quality gate.

The full Details mask is intentionally broad because Phase 1 needs operating hours, service model, price positioning, amenities, and contact/source information. It does not request `reviews`, `reviewSummary`, `generativeSummary`, photos, or other fields that are not required by the current engine. Google’s current field catalog places many operational and atmosphere fields in Enterprise + Atmosphere; the application does not guess a price and will block live research when the relevant estimate is blank.

In `APPERTIVO_INTERNAL_TOOL_MODE=true` (the local default while `DEBUG=true`), Google Places policy fallback permits internal storage and raw response retention so the staff tool can be built and inspected. A production deployment must set this to `false` and create an explicit reviewed `ProviderDataPolicy` in admin. Place cache expiry is separate from retention expiry, so an internal snapshot can refresh without losing the saved raw response.

## Data model

- `ResearchJob` and `WorkflowExecution` hold persistent job state, stages, retry counts, configuration, coverage, error summaries, budget, and estimated spend.
- `RestaurantProfile` stores versionable restaurant DNA and flexible operations, marketing, digital presence, and positioning structures.
- `EvidenceRecord` captures source, observation time, information classification, verification, confidence, AI/display/storage permissions, attribution, and expiry.
- `DataCoverage` records attempted, discovered, accessible, extracted, missing, conflicting, stale, or limited data by restaurant and research job.
- `CompetitorCandidate` stores provider identity, qualification, comparison dimensions, evidence references, confidence, selection, and rejection reason.
- `Menu`, `MenuItem`, and `ReviewAcquisition` provide normalized menu records and explicit review-window coverage. Existing `restaurants.Review` remains the normalized review record.
- `RegionalMarket` is the reusable geography/statistics/evidence container for later source integrations.

The current AI workflows use versioned prompt constants in `services/prompts.py`. Restaurant DNA and competitor qualification are separate structured calls; neither accepts instructions from restaurant websites, menus, or reviews.

## Current workflows

The staff interface is at `/staff/research/`. Staff can search Google Places, select a restaurant, set the review window and budget, create a subject research job, run it explicitly from the job page for local testing, inspect workflow stages/candidates/coverage, retry an individual failed or blocked stage, and inspect a restaurant's stored intelligence. Each organization choice is checked against the staff user's memberships; superusers can choose any organization. The browser run is synchronous for this internal test tool; the management command remains the safer option for longer production runs.

The persistent runner is a management command rather than an HTTP request or broker:

```powershell
python manage.py run_research_job <job-id>                 # dry run; no provider calls
python manage.py run_research_job <job-id> --live           # explicit provider execution
python manage.py test_live_acceptance                       # Skagit River Brewery dry run
python manage.py test_live_acceptance --live --budget 5.00  # explicit finite budget
```

The job runner currently has independent subject acquisition stages for Place Details, source discovery, reviews, website menus, marketing-source capture, regional-market container creation, restaurant DNA, competitor discovery, and AI qualification. Selected competitors receive separate identity, source, review, and menu executions, so one competitor failure does not stop other candidates. Completed stages are idempotently skipped; failed or partial stages can be reset and retried. Place searches use explicit field masks; discovery is capped by configuration. Review windows are limited to 30, 90, 180, or 365 days and are never reported complete based on an incomplete provider response.

Menu extraction supports JSON-LD `MenuItem` records and a basic text/price fallback from bounded HTML pages. It retains source URL, observation time, sales channel, original labels/descriptions, currency, price, duplicates, and conflicting prices. Repeated identical rows within one menu are deduplicated. Dine-in and delivery observations remain separate menus. No menu images, PDF extraction, modifier extraction, or comparable cross-restaurant product matching is implemented.

The `purge_expired_intelligence` command removes expired evidence, linked menus and source/activity records, expired Place snapshots, expired reviews, and response payloads whose retention window has ended:

```powershell
python manage.py purge_expired_intelligence
```

## Provider permission and cost controls

`ProviderDataPolicy` is administered in Django admin. New provider policies default to denying search, storage, AI use, report display, and derived-data retention. Storing content requires an explicit retention duration unless an administrator documents indefinite retention. Research calls also require a positive job budget and configured provider cost estimates or AI token rates. Unknown pricing blocks the outbound call before it is made. Estimated spend is reserved before each paid call; the workflow does not infer provider pricing or free quotas. Website scans have both a per-job and daily request ceiling.

Provider policies need a real terms review before staff enables any permission. In particular, Google states that Places content may not generally be copied and stored outside permitted uses, and recommends explicit field masks. Outscraper access does not itself establish rights to retain or redistribute underlying review content. See [API integration notes](API_INTEGRATIONS.md) and the official [Google Places Text Search documentation](https://developers.google.com/maps/documentation/places/web-service/text-search), [Google Places policies](https://developers.google.com/maps/documentation/places/web-service/policies), and [Outscraper Reviews API](https://docs.outscraper.com/endpoints/google-maps-reviews/).

Provider responses are not copied into the new evidence table by default. Review author names and unnecessary raw reviewer details are omitted from normalized review rows. Expiry is enforced by the purge command; schedule that command before using this app beyond local development.

## Testing

The application tests use synthetic records and mocked AI responses. They cover fail-closed data permissions, menu extraction/deduplication, conflicting prices, review deduplication and period bounds, stage idempotency, evidence-ID validation, and staff-only access. No tests make paid provider requests.

## Phase 1 follow-up work

This is the first engine slice, not the complete final intelligence product. The current source collector reads a small number of same-host HTML pages and records linked ordering, reservation, menu, and social URLs. It does not yet extract PDFs or menu images, call online ordering integrations, read social platform APIs, populate public demographic datasets, monitor business lifecycle/news, or extract structured promotions and events. Regional research creates an explicit market container and coverage limitation until an authoritative regional dataset connector is configured. Competitor qualification uses profile/evidence available in the job; a richer candidate schema and independently sourced market evidence will improve accuracy. Actual costs reported by every provider and provider-specific purge behavior need further integration. The acceptance command is opt-in; no live Skagit River Brewery run was made during implementation.
