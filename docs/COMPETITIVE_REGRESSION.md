# Competitive Analysis: regression scenarios

Run before changing the pipeline: `python manage.py test apps.market_data apps.workspace.tests_report_chain apps.workspace.tests_scorecard apps.workspace.tests_sample_report`

| Scenario | What must happen | Test |
|---|---|---|
| Static site with a menu | Free fetch saves pages, Firecrawl is not called | `test_freecrawl.test_accepted_free_fetch_saves_pages_and_skips_firecrawl` |
| JavaScript app / no menu text | Free fetch is rejected with a reason, Firecrawl takes over | `test_freecrawl.test_rejected_free_fetch_hands_over_to_firecrawl_with_the_reason` |
| Free fetch crashes | Falls back, run does not fail | `test_freecrawl.test_a_crash_in_the_free_path_falls_back_instead_of_failing` |
| Robots, private hosts, redirects off-site | Never fetched | `test_freecrawl` (robots, private hosts, redirect tests) |
| Firecrawl out of credits | Run ends `partial`, report chain still runs | `test_freecrawl.test_firecrawl_outage_makes_a_partial_run_not_a_blocked_one` |
| Another provider blocked | Run is `blocked` with a clear reason | `test_freecrawl.test_another_blocked_provider_still_blocks_the_run` |
| Thin or missing subject menu | Run waits at `needs_menu`; upload or skip continues | `test_menu_upload`, `tests_report_chain.test_without_a_solid_menu_...` |
| Partial menu with enough items | Accepted, no ask | `test_menu_upload.test_weak_menu_rule` |
| Few reviews with text in 90 days | One capped top-up (180 days); failure only noted | `tests_report_chain` (topup tests) |
| Chain killed by a deploy | Watchdog or admin action resumes it; one worker at a time | `tests_report_chain` (resume, lock, admin action) |
| Too many planned AI calls / pack over token cap | Step skipped and noted; owner still emailed | `tests_report_chain` (ceiling and token tests) |
| Owner cap and exclusions | One owner run per 30 days; removed competitors stay out; list capped | `test_owner_flow` |
| Another organization's run | 404 | `test_owner_flow.test_other_organizations_cannot_touch_the_run`, `test_menu_upload` |
| Empty report | Honest empty state | `tests_scorecard` |
| Sample report | Real names and hosts never in the page | `tests_sample_report` |

Add a row and a test whenever a production run shows a new failure shape.
