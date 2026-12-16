# Go-to-market checklist: PriceGap

Rewritten 2026-12-16 for the single-product direction (PriceGap only). It replaces the 2026-12-11 checklist, which was written for the multi-tool product and is no longer accurate. `GO_TO_MARKET_PLAN.md` is the older plan and is also out of date.

How to read it: `[x]` = checked in code or in this session's test run. `[ ]` = open. **You** = only the product owner can do it (accounts, money, legal, people). **Unverified** = depends on production settings I cannot see from the sandbox.

## 1. Money (blocks charging anyone)

- [ ] **You:** Create the two Stripe Prices ($30 one time, $30 monthly), a webhook endpoint at `SITE_URL/stripe/webhook/` with the five events in AGENTS.md, and enable the customer portal with cancellation allowed.
- [ ] **You:** Set `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICE_ONE_TIME`, `STRIPE_PRICE_MONTHLY` on Railway. Until then the site says "Not on sale yet" (verified in the Subscription page and home pricing).
- [ ] Do one real test purchase of each plan in Stripe test mode, then live mode: pay signed out, create account, claim; pay signed in; cancel in the portal; let a card fail. Fulfilment code is covered by mocked tests only, never against real Stripe.
- [ ] **You:** Flip `BILLING_ENFORCED=true` only after the test purchases pass. While it is false every owner has free access.
- [ ] **You:** Decide refund policy and sales tax (Stripe Tax or an accountant). Refunds, invoices pages and tax are not built.
- [ ] **You:** Work out real cost per price check and per weekly monitor check (the main paid pieces are Google Places, Firecrawl when the free fetch fails, and the AI calls; check whether a price run also triggers Outscraper before assuming it does not). Compare with $30. Set the per-unit cost env vars so runs stop showing "unknown" cost.
- [ ] Decide the free-vs-paid line. Today an owner gets 3 price checks per 30 days (`PRICE_CHECK_OWNER_RUNS_PER_30_DAYS`) and 10 new-dish searches a day, free, until enforcement is on.

## 2. Legal

- [ ] **You:** Have the Terms and Privacy pages reviewed. They already describe Stripe, the 30-day pass, monthly renewal and cancellation. Drafts, not legal advice.
- [ ] **You:** Get an answer on Google Places terms: 30-day retention, the shared `SearchCell` search cache (6 days), and showing competitor menu prices read from restaurant websites. The retention choices were never reviewed against Google's terms.
- [ ] **You:** Decide whether reading competitors' public menu PDFs and web pages (free fetch honors robots.txt; PDFs rendered to images and sent to the AI) is acceptable for your risk tolerance. Competitor names are shown to owners.
- [ ] Prospect outreach emails (`apps/prospects/`): needs `PROSPECTS_POSTAL_ADDRESS` set before any send (enforced in code). **You:** confirm CAN-SPAM compliance for your sending practice.

## 3. Reliability and production settings (all unverified from here)

- [ ] Email works: `EMAIL_HOST` or `CLOUDFLARE_API_KEY` set, sending domain has SPF, DKIM, DMARC. Send yourself a password reset, a claim-purchase link and a weekly monitoring email from production.
- [ ] `DJANGO_DEBUG=false`, unique `DJANGO_SECRET_KEY` (the app refuses to start otherwise), `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS`, `DJANGO_BEHIND_HTTPS_PROXY=true`, `SITE_URL` set to the real domain (sitemap, canonical tags and emails use it). Raise `DJANGO_HSTS_SECONDS` from the 3600 default once HTTPS is settled.
- [ ] `SENTRY_DSN` set; trigger one test error and confirm it arrives.
- [ ] `OPS_TOKEN` set and secret.
- [ ] Postgres backups on, and one test restore done.
- [ ] Uptime monitor on `/healthz`. Note `railway.json` health-checks `/`, not `/healthz`.
- [ ] Provider credits and low-balance alerts: OpenAI, Google Places, Firecrawl (was out of credits until 2026-12-23), SerpAPI if still used.
- [ ] Do not deploy while a price run or monitoring check is working (`docs/RUNBOOK.md`); a deploy kills the worker and watchdogs resume later.
- [ ] Weekly monitoring is a Procrastinate periodic job (Mon 14:00 UTC). Confirm the worker is actually running in production and that one real check completes and emails.
- [ ] Clean up orphan job 1574 and old "started" `IntegrationRequest` rows (needs production access).
- [x] Rate limits on login, signup, reset, uploads, review decisions (`price_check_review` 180/h), rematch (6/h).
- [x] Health endpoint, contact form, account export and delete, nightly purge job.

## 4. Product quality (open)

- [ ] **Run the full flow on production with a fresh account, on a real phone:** home → buy (once billing is on) → signup → find restaurant → scan → results → add rival → new-dish search → monitoring email. Note anything confusing. I could only exercise pages against seeded data with no provider keys.
- [ ] **Menu coverage on real restaurants.** The new PDF/image reading and all-sections matching (your 2026-12-15 work) is covered by mocked tests only. Run 5 to 10 real restaurants and use the staff Menu audit to see what was missed. Watch image-call cost per scan: linked PDFs now render to images by default.
- [ ] Decide what happens when a rival has no menu online. Today the owner can upload one for that rival ("+ Add menu"); chains with bot-blocked sites will often hit this.
- [ ] Rural or sparse areas: the page shows only dishes with at least 1 matching rival, and "only N places nearby" under 3. Check the copy reads honestly in a thin market.
- [ ] The "Matching your dishes" screen can sit for up to 5 minutes after a run ends if the matching job was never queued (`_light` treats a run that ended under 5 minutes ago as "waiting on model"). Confirm in production that matching always queues; if not, shorten that window or show a retry.
- [ ] Review pairs (owner approves or removes uncertain matches): confirm owners understand the "possible match" prompts. Not user-tested.
- [ ] Front-end copy is not final (AGENTS.md says so). Read every owner screen once for tone and accuracy.

## 5. Front end (checked 2026-12-16, headless Chromium, seeded local data)

- [x] 390px and 1280px: no horizontal overflow and no JS errors on home, about, contact, privacy, terms, resources, login, signup, My Menu (empty, scanning, no-results, results), My restaurant, Subscription, Monitoring, My Menu upload page.
- [x] Fixed: My restaurant "Data check" showed owners rows for tools they cannot open (a "Run analysis" link to a 404 page, "Get more reviews", local research, national food trends). Owners now see only Google listing, website and menu.
- [x] Fixed: "Every tool uses it." on the menu page (owners have one tool). "1 dishes" plural. Duplicate third logo on desktop (header, sidebar and in-page).
- [ ] Not exercised: the add-a-restaurant autocomplete, menu upload, new-dish search and the Stripe buy buttons (all need live provider keys). Test by hand on a phone.
- [ ] Not done: a color-contrast and screen-reader audit; real-device PWA install check.
- [ ] The sidebar and More sheet still list "Explore" as a link to `#explore`; on pages other than My Menu it is a plain anchor. Quick manual check wanted.

## 6. Support and operations

- [x] Contact page, `docs/RUNBOOK.md`, staff console, Menu audit, prompt lab.
- [ ] **You:** Make sure `ian@appertivo.com` (the default `APPERTIVO_CONTACT_EMAIL`) is monitored and tell me if support should come from another address.
- [ ] Decide who answers "this price looks wrong". Owners can remove a match or approve one, but there is no "report this" button on a dish.
- [ ] Getting-started emails are written for the old multi-tool product (nudge after 1 day if "no tool was tried"). Read them (`apps/workspace/lifecycle.py`, `templates/emails/`) before turning real signups loose.

## 7. Launch and selling

- [ ] **You:** Pick the launch area. Local data (regional profile, rival discovery) is per town; Skagit County and Seattle have been tested.
- [ ] **You:** Choose the first 10 to 20 restaurants and contact them yourself. The outreach previews (`/staff/prospects/`) exist to help; nothing sends until staff approve.
- [ ] Decide the story for the free calculators and resource articles (SEO); the sitemap lists home, about, contact, privacy, terms, the resource center, 15 articles and the two calculators (verified).
- [ ] Product analytics (opt-in, privacy-safe): none yet. Without it you cannot see signup → scan → paid drop-off.
- [ ] Set up Google Search Console for the production domain once `SITE_URL` is right.
- [ ] Turn off or decide on the other tools: `STAFF_ONLY_TOOLS` is true by default so owners only see PriceGap. Keep it that way for launch.

## Later

- Refunds, invoices page, tax, coupons beyond Stripe's promotion box, free trials, seats, multi-location owners.
- Re-enable the other tools one at a time (Specials, Delivery, Competitive Analysis) by setting `STAFF_ONLY_TOOLS=false` once each has its own pricing story.
