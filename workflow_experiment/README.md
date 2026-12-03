# Appertivo Workflow Lab

Standalone Phase 1 experiment based on the FastAPI and Pydantic design. Enter a Google Place ID to see stage progress, the run manifest and a validated intelligence bundle when subject identity is available.

## Plan

1. Build the standalone FastAPI service and Pydantic contracts. Implement the 15 stages in order, beginning with Google Places identity, Outscraper reviews and competitor discovery. Use structured OpenAI output for restaurant profiling and ranking, then OpenAI web search for subject and selected-competitor website context, menus, marketing and regional context.
2. Add the durable execution boundary around the existing workflow. The current local implementation uses a small SQLite queue plus JSON checkpoints; the queue interface is deliberately isolated so it can be replaced with DBOS/PostgreSQL after the behavior is proven.
3. Verify with mocked provider tests, then run three distinct restaurants with real data. Deploy the accepted standalone experiment to Railway and hand the validated bundle to Django.

## Run

From the Appertivo2027 directory in PowerShell:

```powershell
.\.venv\Scripts\python.exe -m pip install -r workflow_experiment/requirements.txt
.\.venv\Scripts\python.exe -m uvicorn workflow_experiment.api:app --host 127.0.0.1 --port 8011
```

Open [Workflow Lab](http://127.0.0.1:8011/). Paste a Google Place ID and select **Run workflow**. The service reads Google Places and Outscraper keys from the process environment or the existing project `.env`. The workflow requires outbound HTTPS and makes potentially billable requests.

The run page receives backend progress events through the normal run-status polling endpoint. It displays a friendly progress message, stacked browser toasts, provider request counts and token totals. OpenAI and Gemini usage is recorded when the provider returns it. Estimated dollars are shown when the matching rate variables are configured (`OPENAI_INPUT_COST_PER_MILLION`, `OPENAI_OUTPUT_COST_PER_MILLION`, `GEMINI_INPUT_COST_PER_MILLION`, `GEMINI_OUTPUT_COST_PER_MILLION`, and the Places/Outscraper estimated-cost variables); otherwise the lab reports the cost as not estimated rather than guessing.

Stage 6 derives up to eight local-intent search phrases from the subject's Places types and cited website findings, including the subject's city and state. It combines and deduplicates those Google Text Search results, uses an 8 km geographic bias plus a hard distance filter around the subject, caps the candidate pool at 20, and sends all eligible candidates to ranking in one request. The page shows the actual queries and names in ranked order, with reasons available in the bundle. Stage 9 analyzes the official websites of selected competitors and stores cited findings in each competitor snapshot.

Subject reviews and website research start together. Candidate searches run in a bounded pool. Selected competitor website research and review collection run in separate bounded pools, so review data is fetched and cached while a slower website search is still running. A competitor website timeout is recorded as a gap; it does not discard successful analyses or prevent the review stage from completing. Provider failures in required subject, candidate, ranking, or review stages still stop the run. OpenAI web-search requests use Responses background mode and poll until completion with exponential backoff: the interval starts at `OPENAI_POLL_INTERVAL_SECONDS`, doubles after each in-progress response, and caps at `OPENAI_POLL_MAX_INTERVAL_SECONDS`. There is no polling time limit unless `OPENAI_POLL_TIMEOUT_SECONDS` is explicitly configured. Completed subject and competitor website analyses are cached by Place ID, URL, model and prompt version, so reruns reuse them without repeating the web search. Website analysis explicitly collects menu URLs; if the Places website is missing, or the official site does not expose a menu, it makes one unrestricted discovery search and keeps only cited URLs.

Step 12 reuses the cached bundle and optionally enriches it with SERPAPI Google, Instagram Profile, and Facebook Profile results. Social profile calls use the exact public profile ID discovered from a cited URL, then cache normalized profile signals such as followers, verification, business category, ratings, hours, linked accounts, and public post/profile indicators. Without `SERPAPI_API_KEY`, the stage still scores the cached evidence and marks search dimensions as unknown.

Step 11 is **Menu Analysis**. It loads the saved subject menu and any saved competitor menus, uses one cached structured OpenAI normalization request per business when needed, then produces public menu intelligence: specific item classifications, broader item families, menu composition, observed market prevalence, grouped potential strengths, competitive gaps, price comparisons only where exact prices and comparable items are available, review-mention signals, and evidence-limited opportunities. It does not claim sales, demand, margin, profitability, food cost, or best sellers. Missing menu coverage is reported as unknown rather than as absence. Normalized results are cached by business, menu input and model.

## Menu trial

The page prefills Train Wreck's Place ID and website from the existing run. **Step 9 · Save research** searches only the official site and saves the cited menu evidence locally by Place ID. It returns the existing checkpoint when one is available. **Refresh research** searches for more pages and keeps previous pages for the same site. Enter a specific official menu URL before refreshing to focus the search.

Use **Step 10 · Extract saved menu** to compare OpenAI and Gemini on the same checkpoint. Leave the focus unchanged for a direct comparison. Gemini uses `GEMINI_API_KEY` and defaults to `gemini-3.8-flash` unless `GEMINI_DEFAULT_MODEL` is set.

Step 10 saves the validated items and source details in the local menu cache. The cache key includes the Place ID, research version, provider, model, extraction focus, and extraction version. Identical requests reuse the saved result after a restart. **Open saved menu JSON** provides the exact result for downstream work. Refreshing Step 9 creates a new research version, and the prior saved menu can still be opened by its original ID. The 30-item trial cap applies.

The experiment combines up to 20 unique candidates and qualifies up to 12 competitors. The subject and verified competitors each receive a sample of up to five recent reviews from the same 90-day window. Raw returned review records are cached by Place ID; runs within 15 days reuse the cache, while older caches fetch only the newest 15-day window and merge it into the retained 90-day records. Review output contains counts, aggregate ratings, cache status, and saved records. The five-review request cap remains a test setting. Menu extraction has no artificial item-count cap; it follows all cited menu pages and saves every distinct item returned by the extractor.

## Durable execution behavior

Every run is deduplicated by request ID and placed in `workflow-runs/jobs.sqlite`. The manifest and a validated internal checkpoint are written after each settled stage. If the process restarts, the recovery worker claims queued or expired jobs and resumes from the latest checkpoint; completed stages are not executed again. A stage currently in flight may run again, so provider calls remain at-least-once and must stay idempotent.

Transient provider timeouts, connection failures, HTTP 429/5xx responses, incomplete responses and invalid structured model output are retryable. A run receives up to three workflow attempts with bounded backoff. Competitor menu work retries each restaurant independently, tries Gemini after retryable OpenAI extraction failures when configured, and reuses menus already written to the cache. Credential errors and other non-transient failures stop immediately. When retries are exhausted, the workflow keeps the usable checkpoint and publishes a partial result with an explicit warning instead of losing the order.

The local queue is a behavior-first adapter for this experiment. DBOS/PostgreSQL remains the production backend decision after these recovery tests are accepted. Keep the experiment on loopback.

## Checks

```powershell
.\.venv\Scripts\python.exe -m pip install -r workflow_experiment/requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest workflow_experiment
```

[Google Place Details](https://developers.google.com/maps/documentation/places/web-service/place-details) · [Google Places Text Search](https://developers.google.com/maps/documentation/places/web-service/text-search) · [Outscraper reviews](https://docs.outscraper.com/endpoints/google-maps-reviews/)

