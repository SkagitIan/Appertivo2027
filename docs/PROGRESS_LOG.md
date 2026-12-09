# Progress log

## 2026-12-09 (overnight session)

Everything below is committed on `claude/project-progress-work-08j0dp`. `python manage.py test apps` passes (172 tests). The tests under `workflow_experiment/` need `fastapi` and `pytest`, which are not in `requirements.txt`; they error on import and were already failing before this session.

### Built

| Area | What | Where |
|---|---|---|
| Transactional email | Welcome email on signup. Password reset flow (request, sent, confirm, done) with branded emails. SMTP via env vars; console backend when `EMAIL_HOST` is blank. Mail failures never break signup. Links use `SITE_URL`, not the Host header. | `apps/accounts/emails.py`, `forms.py`, `urls.py`, `templates/emails/`, `templates/auth/password_reset*.html` |
| SEO | Canonical, Open Graph, Twitter tags on every public page. Home page JSON-LD (Organization, WebSite, FAQPage that matches the visible FAQ). `robots.txt` and `sitemap.xml`. `noindex` on login, signup, and the signed-in app. Site footer with internal links. | `apps/seo/`, `templates/site/base.html`, `apps/accounts/views.py` |
| Resource center | `/resources/` with 8 guides (food cost, prime cost, menu pricing, delivery fees, vendor invoices, menu engineering, competitor research, specials). Article JSON-LD. Each guide links to related guides and, where it exists, a free calculator. | `apps/resources/`, `templates/resources/` |
| Free calculators (public) | Delivery fee calculator and menu price / food cost calculator. No account, nothing stored, results shareable by URL. | `apps/free_tools/` |
| Track Links (app) | Create short links, `/l/<code>/` redirect, visit counts by `?src=` label. Stores only a timestamp and the label. Org-scoped, 100 active links per org, destinations must be http(s). Migration `workspace/0002`. | `apps/workspace/links.py`, `models.py` |
| Delivery Menu Autopilot (app) | Import a restaurant menu into the reusable menu house file, score every item, and save an owner-approved delivery menu plan. | `apps/menu_acquisition/` and `apps/delivery_menu/` |

Track Links remains an early version. Delivery Menu Autopilot is the first reusable menu intake tool; Generate Specials, PriceWatcher, and Menu Analysis remain "Coming soon".

### Things to decide or check

- **Set `SITE_URL`** in Railway (for example `https://yourdomain.com`). Until then canonical tags, the sitemap, and email links point at `http://localhost:8000`.
- **Choose an email provider** and set `EMAIL_HOST`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL`. Any SMTP service works. The default from-address is a placeholder.
- **Article accuracy.** The guides use standard formulas and made-up example numbers, and avoid benchmark statistics. They were written by an AI and should be read by someone who runs a restaurant before you promote them. The rule-of-thumb ranges (food cost, prime cost) are hedged but are still my wording.
- **Link shortener abuse.** Any signed-in owner can create a link on your domain that redirects anywhere on the web. Mitigations in place: login required, 100-link cap, own-domain destinations blocked. Consider a staff review or a safe-browsing check before promoting it widely.
- **Search engines:** after launch, submit `/sitemap.xml` in Google Search Console and Bing Webmaster Tools.

### Not built, and why

- **Generate Specials** needs an AI call through `AIGateway`. `AGENTS.md` says to add budget safeguards before user-facing generation, so it was left alone. A reasonable first version: per-organization daily call cap in the database, input and output limits, mocked tests, and the result saved as an AI-generated draft the owner edits.
- **PriceWatcher / Menu Analysis** need document upload handling (size, type, and access checks) that the platform rules require before it is enabled.
- **Distribution research** was not done with live sources, so no market claims are made here. Ideas to evaluate (unverified): publish the calculators and guides for search traffic; local restaurant associations and their newsletters; vendor and supplier partnerships; short how-to posts that link to a calculator; a printable QR flyer that points at Track Links as a demo.

### Ideas for next steps

1. Add an email-capture or "email me this result" option to the free calculators (needs consent copy and a model).
2. Use Track Links on Appertivo's own marketing to measure which channel brings signups.
3. More guides: tip pooling basics, inventory counting routine, setting up a price log in a spreadsheet, reading a Google Business profile for competitors.
4. Add a "Resources" row to the signed-in overview that links guides relevant to the tools the owner picked.

