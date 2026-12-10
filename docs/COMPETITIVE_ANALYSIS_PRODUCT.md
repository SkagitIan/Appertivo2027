# Competitive Analysis: from payment to report

Working backwards from the report page. **Built** = in the code today. **Proposed** = not built. Stage durations are not measured yet; nothing below states a time we have not seen.

## 1. The report (locked)

| # | Section | Needs | Paid calls to make it |
|---|---|---|---|
| 1 | What stood out (8-15 flip cards) | A complete market synthesis run | 1 capped AI call on the whole data pack |
| 2 | Leaderboard | Subject + competitor Google data, reviews | none (database) |
| 3 | Price board | Menus with prices for subject and rivals | none |
| 4 | Local foods & dining trends | Regional profile, menus (tagged) | none |
| 5 | Market moves, Online presence | Regional profile; crawl + search results | none |
| 6 | What guests talk about | Reviews with text | none |
| 7 | Recommended actions | Sections 2-6 | none |

Sections 2-7 are free to render once the data exists. Section 1 is the only one that needs a new paid step; the chain below starts it automatically for owner-started runs (staff can still run each step from the staff bar). If the chain is off or a step is skipped, the owner sees "No standout findings yet" and the reason is on the run (`report_note`).

## 2. What has to exist, in order

Each stage lists what it feeds and what it costs.

| Stage | What it is | Feeds | Cost |
|---|---|---|---|
| A. Place details | Google Place Details for the subject (onboarding) | rating, hours, price level | Google, one call |
| B. Local research | Regional profile, one web-search AI call per town (cached) | sections 4, 5 | AI, once per town |
| C. Discover | AI web search for candidate competitors | the competitor list | AI, one call |
| D. Resolve | Match candidates to Google places | the list the owner checks | Google |
| E. Owner check | Owner unticks/adds competitors | who gets collected | free |
| F. Collect (per venue) | Website crawl, menu extraction, Google reviews, name search | everything else | Firecrawl, Outscraper, SerpAPI, AI |
| G. Match menus | Code matching dishes to the master ingredient list | price board, ingredients | free |
| H. Review analysis | Per-review signals, then market report | guests, `A` rows | AI, capped, identical reviews reused |
| I. Synthesis | One call on the data pack | the wow cards | AI, capped, identical packs never re-sent |
| J. Ready | Report page + email | | free |

A to F run as a Procrastinate run (`market_data`). G, H, I run as one follow-on job (`workspace.build_report`, `apps/workspace/report_chain.py`) queued when F finishes. Dry run: `python manage.py build_report --restaurant <id>` (add `--run` to spend). Switch off with `REPORT_CHAIN_ENABLED=false`; ceiling `REPORT_CHAIN_MAX_AI_CALLS` (default 100) on top of each step's own cap.

## 3. Timeline for the owner

**T0, payment (mock today).** Choosing the tool starts the run automatically and lands the owner on the progress page (built).

**Already known before they pay (built):** A and B ran at onboarding. So at T0 we can show, immediately, their own Google rating, review count, hours, and the local research summary for their town.

**First reveal (built, but flat):** after C+D the run pauses and asks the owner to check the competitor list. This is the first moment of value and also the biggest drop-off risk, because the run waits on them.
- Email the moment the list is ready, and one reminder after `MARKET_DATA_LIST_REMINDER_HOURS` (24) if it is still unchecked. **Built.**

**While collecting (F):** the progress page already polls `/app/competitive-analysis/status/` and shows lanes per venue. Make it interesting by revealing facts as they land, from stored rows only:
- "Cask & Cleaver: 246 Google reviews, 48 menu items found"
- "Your menu: 52 dishes; 14 have no price"
- "3 competitors have no website menu" (an honest gap, not a flaw)
- **Built:** a "Found so far" feed on the progress page, using the plain-English result line each finished task already stores (reviews, menus, local research).

**Then G, H, I run on their own (built).** On F finishing, one job runs: match menus, menu AI pass, review analysis, synthesis, each within its cap, in that order (synthesis reads the review analysis output). While it runs the report shows "We're writing your standout findings now". If a step crashes, the owner still gets the report and the email, and the run keeps a note.

**Ready.** Email "Your competitive analysis is ready" (built). Overview card says "New report" until opened (built).

## 4. Notifications

| When | Channel | Status |
|---|---|---|
| Welcome on signup | email | built |
| Competitor list ready to check | email | built |
| Reminder: list not confirmed after 24h | email | built |
| Report ready (or needs attention) | email | built |
| Run blocked (out of credit, missing key) | staff only, in admin | built in admin; staff alert **proposed** |
| Push notifications | PWA push | not built, not claimed |

## 5. Spend and limits

- Owner runs: `MARKET_DATA_OWNER_RUNS_PER_30_DAYS` (1) per organization; per-run budget cap checked before each paid call.
- Review analysis: `REVIEW_ANALYSIS_MAX_AI_CALLS`. Menu AI: `MENU_ANALYSIS_MAX_AI_CALLS`. Synthesis: `MARKET_SYNTHESIS_*` input and output caps.
- The synthesis pack was about 86k tokens before compaction; the preview shows the current size.
- Built: one ceiling over the analysis chain's planned AI calls (`REPORT_CHAIN_MAX_AI_CALLS`) and a dry run (`build_report`). Not covered by the ceiling: acquisition spend (it has its own per-run budget).

## 6. Known weak points

- Wow cards depend on data volume. A venue with about 17 text reviews gives thin findings; run the review backfill first. Cards cap confidence at low when they rest on one or two reviews.
- Nothing yet re-runs monthly; the page says next month's report would show changes, which is not built.

## 6b. Learned from the first live run (San Jose)

- The chain was probably interrupted by a deploy mid-run, so no cards: now resumable (advisory lock, watchdogs, admin action).
- The owner had 2 reviews in 90 days out of 417 total: the chain now tops up 180 days when under 30 reviews with text.
- The subject's website menu was only partly read (15 items) and 5 of 13 venues had no readable website menu: the owner can now upload their own; competitors' missing menus are not solved.
- Several discovered competitors were a different kind of restaurant (Persian, Thai, Italian) and two sat at 0.0 miles: the owner check step caught this by design; discovery could weight type and occasion more.
- Rival reviews: some venues returned 0 reviews in the window.

## 7. What is left

- Monthly refresh and change arrows, only once billing is real (the page text about next month's report describes something not built).
- Push notifications.
- A staff alert when a run is blocked.
- Measuring real stage durations, then telling the owner how long to expect.
