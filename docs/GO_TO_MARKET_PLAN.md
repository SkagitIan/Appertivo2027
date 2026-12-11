# Go-to-market plan: who does what

Builds on `docs/GO_TO_MARKET_CHECKLIST.md`. Two columns of work: what Claude can do in this repo, and what only the product owner can do (accounts, money, legal, people). Items marked (needs your OK) conflict with a rule in `AGENTS.md` until you approve.

## Phase 1: Safe to show real people (about 1 week)

### Claude can do
- [x] Production settings audit in code (`DEBUG`, cookies, HTTPS, allowed hosts, CSRF origins) and a list of env vars to set.
- [x] Rate limits on login, signup, password reset, Specials and menu upload (no new infrastructure; DB-backed).
- [ ] Sentry-style error tracking wiring (needs a DSN from you) and a `/healthz` endpoint for Railway. (healthz done; error tracking needs your DSN, not wired)
- [x] Account basics: change email, delete account and data, export my data.
- [x] Terms, privacy and cookie pages as drafts (you must have them reviewed, see below).
- [ ] Support/contact page and a "report a wrong result" button on reports and Specials. (contact page done; no "report a wrong result" button yet)
- [x] Competitive analysis regression set as automated tests (thin menu, bot-blocked chain, few text reviews, needs-menu, Firecrawl-needed).
- [x] Retention jobs: purge provider raw responses and expired data on schedule.
- [ ] Mobile and accessibility pass on all owner pages, with screenshots. (not done: needs a browser pass; design guide and page alignment done)
- [x] Staff runbook (`docs/RUNBOOK.md`): resume a chain, retry crawls, read API responses, what a stuck run looks like.
- [ ] Clean up orphan job 1574 and stale "started" request rows. (not done: needs production access to clean rows)

### You need to do
- [ ] Set email on Railway: `EMAIL_HOST`, port, user, password, from address. Verify the sending domain (SPF, DKIM, DMARC) with your DNS host. I can't see whether this is set today.
- [ ] Have a lawyer or a reputable template service review terms and privacy. I can draft, I can't give legal advice.
- [ ] Get an answer on Google Places terms (30-day retention, what you may show) and Outscraper terms (showing review text). Write down the decision.
- [ ] Create the error-tracking account and give me the DSN to set as an env var (do not paste secrets in chat; use Railway variables).
- [ ] Turn on Railway Postgres backups and do one test restore.
- [ ] Set up an uptime monitor (any free one) on the site URL.
- [ ] Create a support email address.

## Phase 2: Money works (about 1 to 2 weeks)

### Claude can do (needs your OK: AGENTS.md currently forbids billing)
- [ ] Stripe Checkout and customer portal, webhook handler, subscription state on the organization, failed-payment and cancel handling, tests with Stripe mocked.
- [ ] Replace the mock checkout in `apps/workspace/billing.py`; keep tool gating on real subscription state.
- [ ] Reprice usage limits (`MARKET_DATA_OWNER_RUNS_PER_30_DAYS`, `SPECIALS_MAX_PER_DAY`) once you pick prices.
- [ ] Cost tracking: set per-unit cost rates (OpenAI, Outscraper, Firecrawl, SerpAPI, Google) from your invoices so every run shows cost; a staff page for cost per report and per customer.
- [ ] Spend alarms: refuse new runs when daily spend passes a cap you choose.

### You need to do
- [ ] Decide prices and what's free vs paid (catalog has $49 competitive, $29 PriceWatcher, $29 Menu, $79 bundle; PriceWatcher and Menu are not built, so don't sell them yet).
- [ ] Open a Stripe account, finish business verification, create products and prices, and put the keys in Railway variables.
- [ ] Decide refund and cancellation policy; sales tax handling (Stripe Tax or an accountant).
- [ ] Look at real cost per report after a few runs and check it leaves margin at your price.
- [ ] Top up or choose plans for providers: OpenAI, Outscraper, SerpAPI, Google Places, and decide on Firecrawl (out of credits until Dec 23). Set low-balance alerts in each dashboard.

## Phase 3: First customers (weeks 2 to 4)

### Claude can do
- [x] Sample report page labeled as an example, for the public site.
- [ ] Privacy-safe product analytics (signup, onboarding, first tool use) using the existing opt-in tracking.
- [ ] Onboarding emails: first-tool nudge, "your report is ready" (exists), week-one check-in.
- [ ] One-question feedback prompt after each report and each Specials draft, stored and shown in admin.
- [ ] Tune Specials, menu prep and report prompts against the real restaurants you test with, using the ops console.
- [x] Landing-page copy and a pricing page that matches the catalog and says "Coming soon" for unbuilt tools.
- [x] Resource articles and free-tool pages for SEO (no invented statistics).

### You need to do
- [ ] Pick the first 10 to 20 restaurants and reach out in person, by phone or email. This is the step only you can do.
- [ ] Run a full signup yourself on production with a fresh account and tell me what's confusing; do 3 to 5 with real owners watching.
- [ ] Decide the launch area (Skagit County and Seattle have been tested) since local research and competitor data are per town.
- [ ] Collect the first testimonials or quotes with permission.
- [ ] Decide the support promise (reply within a day?).

## Later (after paying customers)
- PriceWatcher and Menu Analysis (still "Coming soon").
- Multi-location owners and team seats.
- Cheaper competitor data: lean on the free fetch; reserve Firecrawl for JS-heavy sites.
- Native apps stay out of scope.

## Things I can't verify from here
- Whether `EMAIL_HOST` and other production env vars are set.
- Provider account balances and plan limits.
- Live behavior of Specials and signup menu prep (only tested with mocks and a local copy).
- Legal and tax requirements.
