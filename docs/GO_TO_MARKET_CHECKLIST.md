# Go-to-market checklist

Status as of 2026-12-11. Items marked (unverified) are things I could not check from the dev sandbox.

## Must do before the first real customer

**Money and legal**
- [ ] Billing. Checkout is a mock (`apps/workspace/billing.py`). Add Stripe Checkout, webhooks, failed-payment handling, cancel/refund flow. AGENTS.md currently forbids this; needs your go-ahead.
- [ ] Lift or reprice the competitive analysis limit (`MARKET_DATA_OWNER_RUNS_PER_30_DAYS`=1) to match what a paying customer gets.
- [ ] Terms of service, privacy policy, cookie notice. Pages and links in signup and footer.
- [ ] Google Places retention (30 days) was your choice and is not reviewed against Google's current terms. Same for displaying Outscraper review text to owners. Get this checked.
- [ ] AI disclosure on Specials, Delivery and report text (drafts, not advice). Specials already says it.

**Reliability**
- [ ] Email: confirm `EMAIL_HOST` etc. are set on Railway (unverified). Without it, "your report is ready" and password reset only print to a console. Set up a sending domain with SPF/DKIM.
- [ ] Provider credits and alerts: Firecrawl is out of credits until 2026-12-23. Decide on a plan or rely on the free fetch. Add low-balance alerts for OpenAI, Outscraper, Firecrawl, SerpAPI, Google.
- [ ] Spend visibility: set `OUTSCRAPER_ESTIMATED_COST_USD` and Firecrawl cost rates so run cost is not "unknown". Know your cost per report before pricing.
- [ ] Deploys kill running report chains (watchdogs resume them). Avoid deploying during customer runs, or add a deploy window.
- [ ] Postgres backups and a tested restore. Railway health check, uptime monitor, error tracking (Sentry or similar).
- [ ] Production settings pass: `DEBUG=false`, unique secret key, HTTPS/secure cookies, allowed hosts, CSRF origins, `SITE_URL`, `OPS_TOKEN` kept secret.
- [ ] Rate limiting on login, signup, password reset, and the Specials and menu-upload endpoints.
- [ ] Remove or rotate the stale orphan job 1574 and old "started" IntegrationRequest rows.

**Product quality**
- [ ] Regression set for competitive analysis: thin menu, big chain (bot-blocked site), few text reviews, Firecrawl-needed site, needs-menu case. Run before each prompt or pipeline change.
- [ ] Chains (Ruth's Chris, Capital Grille, El Gaucho, AQUA) block our free fetch: decide on Firecrawl budget or accept "no menu, ask owner to upload".
- [ ] Review top-up returns few text reviews for some places (Stevie's: 4 in 180 days). Make sure the report copy is honest about thin data (it states counts).
- [ ] Tune Specials and menu-prep output on 5 to 10 real restaurants. Not tried live yet.
- [ ] Walk the full signup on production once with a fresh account: signup, onboarding, Places, menu prep, Delivery prefill, Specials, links, competitive run, emails.
- [ ] Mobile pass on all owner pages (owners use phones). PWA install check.
- [ ] Accessibility basics: contrast, labels, keyboard use on forms.

**Support and operations**
- [ ] Support inbox and a contact page. Where do owners report a wrong result?
- [ ] Staff runbook: how to resume a stuck chain, retry crawls, read an API response (`scripts/ops.py`).
- [ ] Account basics: delete account and data, export, change email.
- [ ] Data retention jobs: provider raw responses (30 days) and reviews actually purged.

## Should do for launch

- [ ] Public site: pricing page matches `tool_catalog.py`; free tools (`/free-tools/`, resources) have analytics and a signup call to action.
- [ ] Product analytics (opt-in, privacy-safe): signup to onboarding to first tool use.
- [ ] Onboarding emails: welcome (exists), first-tool nudge, report-ready (exists).
- [ ] Sample or demo report so visitors see the value before signing up (label as example).
- [ ] SEO: sitemap and canonical check on production, a few resource articles per week.
- [ ] Decide who the first 10 to 20 customers are and how you reach them (local restaurant groups, chambers of commerce, direct outreach). Get them on free tools first.
- [ ] Feedback loop: a one-question prompt after each report ("was this useful?"), stored.

## Later

- PriceWatcher and Menu Analysis (still "Coming soon").
- Native or app store presence (currently PWA only; non-goal for now).
- Multi-location owners and team seats.
- Cheaper competitor data: free fetch covers most static sites; Firecrawl only for JS-heavy ones.
