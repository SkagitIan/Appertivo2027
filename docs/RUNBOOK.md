> Railway now serves only splash.py. The application, migrations and worker described below are inactive. Review queued jobs and billing before restoring the prior deployment.

# Staff runbook

All commands run from the repo. The ops client reads `OPS_URL` and `OPS_TOKEN` from the environment or `~/.ops_env`.

## Check what is happening

```bash
python scripts/ops.py runs                    # recent acquisition runs
python scripts/ops.py run <run id>            # one run: tasks, stage, report_note
python scripts/ops.py quality_score <run id>  # read-only data-quality scorecard
python scripts/ops.py pricegap_state <restaurant id>  # customer-facing result gate
python scripts/ops.py sql "select id, task_name, status from procrastinate_jobs where status='doing'"
python scripts/ops.py api_calls               # recent provider calls
python scripts/ops.py api_response <id>       # a stored provider response
python scripts/ops.py ai_response <id>
python scripts/ops.py probe <url>             # free check: can we read this site without Firecrawl?
python manage.py benchmark_discovery --restaurant <id>  # dry-run legacy/adaptive discovery comparison
python manage.py benchmark_discovery --restaurant <id> --run  # explicit live comparison; spends Google calls
python manage.py score_run --run <id>          # local/read-only scorecard; add --json for machine output
```

## Stuck run

| Symptom | Likely cause | Action |
|---|---|---|
| Run `running`, nothing moving for two minutes | Worker disappeared mid-task | The watchdog requeues acquisition jobs every two minutes; inspect `run <id>` and allow the capped recovery to finish. If it reaches the recovery cap, investigate the task error before rerunning. |
| Stage `needs_menu` | Subject has fewer than 12 menu items | Owner uploads a menu or skips; nothing to fix |
| Crawls blocked | Site blocked the free fetch and Firecrawl is out of credits | Top up Firecrawl, then `retry_crawls <run id>` |
| Run `blocked` | Out of credits or missing key for a required provider | Read `report_note`, fix the key or credits, resume |
| Thin report | Few reviews with text | See `report_note`; staff bar "Backfill reviews" is one capped paid request |

The watchdog only recovers `market_data.execute_acquisition_task` jobs. It uses the worker heartbeat (or the last start event), retries twice, and then fails the task safely with a user-readable error. `pricegap_state <restaurant id>` shows the same freshness gate as the owner page: a failed subject menu never falls back to an older menu as if it were current. A deploy can still be performed while a chain is running; after deploy, confirm the run is moving and check for stale `doing` jobs if it is not.

## Prompt lab and staff console

- `/staff/` lists customers and what looks off about each; open one for action cards that explain what each button does and whether it is worth pressing.
- `/staff/lab/` tests a prompt on real data. Start from the report-cards prompt, pick a restaurant, "Preview size (free)", then "Run". Use "Edit & rerun" to change the prompt on the same context, and "Compare" for a side-by-side.
- From a terminal: write a JSON file such as `{"label": "v1", "start": "open", "restaurant_id": 5}`, run `python scripts/ops.py lab_run file.json`, then `python scripts/ops.py lab_show <id>`. Change the prompt with `{"parent": "<id>", "system": "..."}` to rerun on the same context.

## Sample report

1. Pick a finished run id (`ops.py runs`).
2. Set `SAMPLE_REPORT_RUN_ID=<id>` on Railway and redeploy.
3. Open `/sample-report/` logged out and read all of it. Names and hosts are replaced in code, but AI-written text can still paraphrase review content. Remove the variable to turn it off.

## Housekeeping

The nightly job `market_data.nightly_housekeeping` (04:17 UTC) clears old rate-limit rows and expired provider raw responses. Manual: `python manage.py purge_expired` (add `--reviews` only after deciding on review retention; finished reports read reviews live).

## Health and smoke tests after a deploy

```bash
curl -s https://<host>/healthz              # {"ok": true}
curl -sI https://<host>/app/ | head -1      # 302 when logged out
curl -sI https://<host>/free-tools/ | head -1
```

## Key environment variables

`DJANGO_SECRET_KEY`, `DATABASE_URL`/`POSTGRES_*`, `SITE_URL`, `PUBLIC_INDEX_HOSTS`, `GOOGLE_PLACES_API_KEY`, `OUTSCRAPER_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `FIRECRAWL_API_KEY`, `SERPAPI_API_KEY`, `OPS_TOKEN`, `EMAIL_HOST` (+ related), `SAMPLE_REPORT_RUN_ID`, `DJANGO_BEHIND_HTTPS_PROXY`, `DJANGO_HSTS_SECONDS`, `REPORT_CHAIN_MAX_AI_CALLS`, `MARKET_DATA_OWNER_RUNS_PER_30_DAYS`. Never print values.

Price-check discovery rollout variables are `MARKET_DATA_PRICE_CHECK_DISCOVERY_STRATEGY` (`legacy` by default, `adaptive` after the benchmark gate), `MARKET_DATA_PRICE_CHECK_DISCOVERY_MAX_QUERIES`, `MARKET_DATA_PRICE_CHECK_DISCOVERY_TARGET`, and `MARKET_DATA_PRICE_CHECK_DISCOVERY_FALLBACK_MIN`.

For signed Sentry alerts, the private incident queue and draft PR recovery, see [Sentry repairs](SENTRY_REPAIRS.md). The Railway web service deploys development. The separate Appertivo2027 service serves appertivo.com from main.
