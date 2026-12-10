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

Sections 2-7 are free to render once the data exists. Section 1 is the only one that needs a new paid step, and **today nothing starts it for owners** (staff start it from the staff bar). Until the chain below is wired, owners see "No standout findings yet".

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

A to F run today as a Procrastinate run (`market_data`). G, H, I are separate staff actions today.

## 3. Timeline for the owner

**T0, payment (mock today).** Lands on `/app/competitive-analysis/` with a start button. Better: starting is automatic on payment, since the owner just bought it.

**Already known before they pay (built):** A and B ran at onboarding. So at T0 we can show, immediately, their own Google rating, review count, hours, and the local research summary for their town.

**First reveal (built, but flat):** after C+D the run pauses and asks the owner to check the competitor list. This is the first moment of value and also the biggest drop-off risk, because the run waits on them.
- Proposed: send an email the moment the list is ready ("We found 12 restaurants you compete with. Check the list, it takes a minute"). **Not built today.**
- Proposed: a reminder after 24 hours if unconfirmed. **Not built.**

**While collecting (F):** the progress page already polls `/app/competitive-analysis/status/` and shows lanes per venue. Make it interesting by revealing facts as they land, from stored rows only:
- "Cask & Cleaver: 246 Google reviews, 48 menu items found"
- "Your menu: 52 dishes; 14 have no price"
- "3 competitors have no website menu" (an honest gap, not a flaw)
- Proposed: show these as a feed instead of only lane statuses.

**Then G, H, I run on their own (proposed).** On F finishing, the run queues: match menus, review analysis, synthesis, each within its existing cap, in that order. Synthesis needs the review analysis output (`A` rows), so the order matters.

**Ready.** Email "Your competitive analysis is ready" (built). Overview card says "New report" until opened (built).

## 4. Notifications

| When | Channel | Status |
|---|---|---|
| Welcome on signup | email | built |
| Competitor list ready to check | email | **proposed** |
| Reminder: list not confirmed after 24h | email | **proposed** |
| Report ready (or needs attention) | email | built |
| Run blocked (out of credit, missing key) | staff only, in admin | built in admin; staff alert **proposed** |
| Push notifications | PWA push | not built, not claimed |

## 5. Spend and limits

- Owner runs: `MARKET_DATA_OWNER_RUNS_PER_30_DAYS` (1) per organization; per-run budget cap checked before each paid call.
- Review analysis: `REVIEW_ANALYSIS_MAX_AI_CALLS`. Menu AI: `MENU_ANALYSIS_MAX_AI_CALLS`. Synthesis: `MARKET_SYNTHESIS_*` input and output caps.
- The synthesis pack was about 86k tokens before compaction; the preview shows the current size.
- Proposed: one per-organization ceiling over the whole chain (acquisition + analysis + synthesis), with a dry-run total shown to staff before enabling the automatic chain.

## 6. Known weak points

- Wow cards depend on data volume. A venue with about 17 text reviews gives thin findings; run the review backfill first. Cards cap confidence at low when they rest on one or two reviews.
- Before the chain is wired, a paid owner gets sections 2-7 but not section 1.
- Nothing yet re-runs monthly; the page says next month's report would show changes, which is not built.

## 7. Build order I would take

1. Auto-chain G, H, I after F, behind one staff-visible switch, with a dry-run total.
2. "List ready" email and 24h reminder.
3. Live fact feed on the progress page.
4. Start automatically on payment.
5. Monthly refresh and change arrows (only once billing is real).
