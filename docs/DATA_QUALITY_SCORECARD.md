# Acquisition data-quality scorecard

This is the acceptance checklist for a stored `AcquisitionRun`. It evaluates the data already in PostgreSQL; it does not retry providers, repair rows, or make a paid call.

Run it locally with:

```bash
python manage.py score_run --run <run-id>
python manage.py score_run --venue <google-place-id> --json
```

For the deployed staff endpoint:

```bash
python scripts/ops.py quality_score <run-id>
```

## Acceptance rule

Treat a run as suitable for owner-facing analysis only when the overall grade is `pass`. A `warn` run may be used only with its gaps documented. A `fail` run stays out of comparisons until the failed checks are repaired or explicitly waived.

The numeric score is a summary, not a substitute for the individual checks. Any failed check makes the overall grade `fail`.

| Check | Pass | Warning | Failure |
|---|---|---|---|
| Completion | Run status is `complete` | Status is `partial` | `failed`, `blocked`, or still running |
| Task health | Every considered task is succeeded, cached, or skipped | At least 90% are healthy | Less than 90% are healthy |
| Core lanes | No discovery, resolution, details, crawl, menu, review, search, or regional lane failed/blocked | One core lane failed/blocked | Two or more core lanes failed/blocked |
| Menu integrity | Every menu-task venue has a usable menu with items and no NULL JSON-array fields | Some menu-task venues are missing a usable menu | Any menu item has a NULL JSON-array field, or fewer than 80% of venues have usable menus |
| Menu source provenance | At least 95% of menu items retain a source URL | 80–94% retain a source URL | Less than 80% retain a source URL |
| Review text coverage | Every review-task venue has stored review text | At least half do | Fewer than half do |
| Run closure | Finish time exists and no acquisition task is active | — | Active tasks remain or finish time is missing |

Retired Yelp and Tripadvisor tasks are excluded from task-health scoring because they belong to older runs and are no longer collected. A failed or blocked crawl for a competitor marked `pricegap_site_blocked` is also excluded: PriceGap removes that venue from the competitor roster, so it is recorded as an excluded data gap rather than a run failure. The subject's own crawl/menu failures still count.

## What to record for each accepted run

- Run ID, subject, run kind, status, and finish time.
- Overall grade and numeric score.
- Every warning or failure, with the task kind and bounded error text.
- Menu-task venues, usable menu count, item count, and source-URL coverage.
- Review-task venues and the count of stored reviews with text.
- Any provider block, quota error, timeout, or stale job that could change interpretation.
- Whether the run is approved for owner-facing analysis, approved with caveats, or held.

## Calibration from the Mother's Bistro run

Run 27 (`Mother's Bistro & Bar`, price run) is the first live calibration after the fixes. With the blocked competitor crawl excluded, it scores `51/100`:

- `85/86` considered tasks were healthy; the one Firecrawl-blocked competitor crawl was excluded, and no tasks remained active at finish.
- `14/18` menu-task venues had usable menus, yielding `851` items.
- `851/851` menu items retained source URLs, and `0` rows had NULL JSON-array fields.
- The subject menu timed out and was safely marked failed; one competitor crawl was blocked by Firecrawl with HTTP 403.

This remains a `fail` because Mother's own menu extraction timed out and only `14/18` menu-task venues had usable menus. The blocked competitor is not part of that decision and is not included in the comparison roster. Future runs should specifically verify that the previous `price_options = NULL`, `pricegap_site_block_reason = NULL`, synchronous menu-recovery timeout, and orphaned-job symptoms do not recur. A successful run must retain source URLs and usable menu rows; a green run status alone is not enough.
