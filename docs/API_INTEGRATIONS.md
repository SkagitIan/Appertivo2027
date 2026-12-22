# Provider API notes

Checked against official provider documentation on November 30, 2026. Pricing, supported models, quotas, API request formats, and provider policies change. Recheck these sources before changing defaults or enabling paid workflows.

## Google Places API (New)

- The adapter uses API v1 endpoints: `POST /v1/places:autocomplete` and `GET /v1/places/{placeId}`.
- Autocomplete is a POST request and supports a field mask. Place Details requires a field mask; Google recommends requesting only needed fields and does not recommend wildcard masks in production.
- Place Details billing is based on the highest SKU implied by the requested fields. Places API (New) rate limits are per method and project. Current project quotas and billing must be checked in the Google Cloud console; the app does not assume a free monthly request allotment.
- The default mask is configurable. It includes business contact, address, location, type, and rating fields; change it after checking the SKU of every requested field.
- The UI must follow Google attribution and Places content policies before presenting Places data to end users.
- Restaurant intelligence adds Text Search (New) at `POST /v1/places:searchText`, with a configurable explicit field mask and a bounded page size. No wildcard mask is allowed.
- Current Phase 1 masks are purpose-specific: a small autocomplete prediction mask; a legacy Text Search discovery mask containing identity, location, type, status, website, price, rating, and review-count fields; an adaptive price-check mask containing only identity, location, type, and status; and a broad Place Details mask containing the operational, service, contact, and positioning fields needed by the internal engine. The exact defaults live in `config/settings.py` and can be overridden through `.env`.
- The local internal mode stores the complete Place Details response in `PlaceSnapshot.raw_response` and stores successful autocomplete/Text Search response payloads in `IntegrationRequest.raw_response`. Cache expiry and retention expiry are tracked separately.
- Failed Google Places calls are also persisted in `IntegrationRequest` with the HTTP status, bounded provider error payload, and bounded error message so authorization, quota, and request-shape problems can be diagnosed from the admin data.
- Google Places data retention, AI processing, and display are independently disabled until an administrator creates an approved provider data policy. Cache expiry controls refreshes; retention expiry controls when stored provider content is purged.

References:

- [Places API (New) overview](https://developers.google.com/maps/documentation/places/web-service/op-overview)
- [Autocomplete (New)](https://developers.google.com/maps/documentation/places/web-service/place-autocomplete)
- [Place Details (New)](https://developers.google.com/maps/documentation/places/web-service/place-details)
- [Places data fields and SKU tiers](https://developers.google.com/maps/documentation/places/web-service/data-fields)
- [Places usage, billing, and quotas](https://developers.google.com/maps/documentation/places/web-service/usage-and-billing)
- [Google Maps Platform pricing](https://developers.google.com/maps/billing-and-pricing/pricing)
- [Text Search (New)](https://developers.google.com/maps/documentation/places/web-service/text-search)
- [Places API policies and attributions](https://developers.google.com/maps/documentation/places/web-service/policies)

## OpenAI

- New text generation is routed through the OpenAI Responses API (`POST /v1/responses`). The configured model name is required; the code does not select a fixed model.
- The gateway records returned usage token counts and response text. Cost is estimated only when per-million-token prices are configured.
- Structured outputs use the Responses API JSON Schema text format. Verify schema restrictions for the chosen model before enabling a workflow.

References:

- [OpenAI Platform documentation](https://platform.openai.com/docs/overview)
- [Responses API](https://platform.openai.com/docs/api-reference/responses)
- [OpenAI API pricing](https://platform.openai.com/pricing)

## Gemini

- The adapter uses Gemini `generateContent` over the Google AI Developer API. API base URL and model are configurable.
- The response usage metadata is recorded when returned. Structured output uses JSON MIME type plus a response schema.
- Check the current model list, availability, usage limits, pricing, and provider data-use terms before enabling a workflow. No free-tier or context-size assumption is encoded.

References:

- [Gemini API documentation](https://ai.google.dev/gemini-api/docs)
- [Gemini models](https://ai.google.dev/gemini-api/docs/models)
- [Gemini structured output](https://ai.google.dev/gemini-api/docs/structured-output)
- [Gemini API pricing](https://ai.google.dev/gemini-api/docs/pricing)

## Outscraper

- The reviews adapter calls `GET https://api.outscraper.com/google-maps-reviews` with the API key in the `X-API-KEY` header.
- Request limits and timeouts are bounded in settings. Normalized review records have policy expiry; new raw Outscraper payloads are not copied into integration request logs. A normalized-record cache avoids repeat requests when a full bounded batch is available.
- Review content and retention/display rules must be checked against Outscraper's current terms and source requirements before adding user-facing review analysis.
- Outscraper review acquisition is blocked until an administrator sets a reviewed storage policy with a finite retention period (or explicitly documents permitted indefinite retention). Reviewer names and unneeded raw record fields are not copied into normalized review rows.

Reference: [Outscraper Google Maps Reviews API](https://docs.outscraper.com/endpoints/google-maps-reviews/)

### Outscraper Yelp and Tripadvisor (removed)

No longer collected. In run 5 Outscraper left Yelp searches pending for 10+ minutes and blocked the queue, and earlier results were unreliable (a wrong-town match, missing ratings). The notes below are kept for reference if the lanes return.


Checked against Outscraper's OpenAPI spec (API docs export, December 2026). The spec's server is `https://api.outscraper.cloud`; we keep `https://api.outscraper.com`, which has served live Google reviews calls, and `OUTSCRAPER_BASE_URL` overrides it.

- `GET /yelp-search`: `query` = Yelp search URL (`https://www.yelp.com/search?find_desc=<name>&find_loc=<address>`), `limit`, `async=false`. Rows carry `name`, `business_url` (with an `?osq=` suffix we strip), `rating`, `reviews` (count), `biz_id`, `price_range`.
- `GET /yelp-reviews`: `query` = Yelp business URL or ID, `limit`, `sort` (`relevance_desc` default, `date_desc` for newest, set by `MARKET_DATA_YELP_REVIEW_SORT`), `cutoff`. Rows carry `review_id`, `review_rating`, `review_text`, `owner_replies` (list), `business_name`. The documented example has no review date.
- `GET /tripadvisor-search`: `query` = keywords, `SearchType=e` (restaurants), `limit`. The documented example is empty; live rows (run 4) carry `name`, `listing_url`, `address`, `type` (`EATERY`), `location_id`, `img` and a nested `review: {count, rating}`.
- Matching: the search runs once per refresh because it is the only source of rating and count. A row whose URL equals the earlier listing or a saved Google link wins, else the best name match; the venue's city must appear in the listing URL or address (run 4 matched a same-named brewery in British Columbia). Migration 0004 removed that listing and its reviews.
- `GET /tripadvisor-reviews`: `query` = Restaurant_Review URL, `limit`, `cutoff`, `language`. Rows carry `review_link` (used as the review ID), `review_date`, `review_rating`, `review_title`, `review_text`, `owner_response`, `author_title` (not stored).
- Review endpoints return one row per review and no business rating or count; the listing's rating and count come from the search row when there was a search.
- A review fetch that returns nothing still bills one review.
- Market-data Outscraper calls (Google reviews) use `async=true` and then `GET /requests/{id}`, as the docs recommend ("usually within 1-3 minutes"; `async=false` holds the connection open and times out). Results stay available 4 hours after completion. `OUTSCRAPER_SUBMIT_TIMEOUT` (30 s) covers only the submit and result reads.
- Rate limits: the docs give an average of about 20 queries per second as a soft limit and no fixed parallel-request cap. Outscraper answers bursts with HTTP 400 "Too many requests. Please try again later"; we treat that as retryable with backoff. `MARKET_DATA_OUTSCRAPER_MAX_ACTIVE` (default 3) caps requests in flight across all runs; `MARKET_DATA_OUTSCRAPER_POLL_SECONDS` (45) and `MARKET_DATA_OUTSCRAPER_MAX_WAIT_SECONDS` (2700) set polling.
- Check Yelp's and Tripadvisor's own terms on scraped content before showing it to owners.

## Firecrawl page links

- Crawls request `formats: ["markdown", "links"]`. `links` lists every link on the page, so footer social links survive `onlyMainContent`. Whether `links` changes credit use was not checked.

## OpenAI regional culinary profile

- One background Responses API call with the `web_search` tool per town (`apps/market_data/services/regional.py`), through `AIGateway`. Non-strict JSON validated in code.

## Restaurant websites

- The bounded website collector accepts public HTTPS pages on the restaurant's own hostname, does not follow redirects, caps page count and response size, and blocks non-public IP addresses.
- Page text is processed transiently. Menu items are persisted only when the `website` provider policy allows storage and defines retention. The collector does not fetch PDFs or images; those sources are recorded as unsupported by the Phase 1 HTML extractor.
