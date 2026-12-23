# Design guide for the signed-in app and public pages

Use [the design system](design/design-system.md) for all UI work. The historical notes below explain existing product behavior. Shared tokens and components take precedence.

Read this before you add or change any page. The goal: every tool looks like the same product. If something here is out of date, fix the guide in the same change.

## Appertivo owner flow

In single-product mode the owner opens My Menu directly. Watch list is a dedicated destination for starred dishes; the main `Price a new dish` search opens its own compact progress modal. Account holds settings and other links. Staff retain the overview. Appertivo and restaurant search use `static/site/css/pricegap.css` for forest surfaces and coral accents. Keep the report takeaway bold and static for the page load; live scan counts and relative positions come from acquisition tasks and stored menus. Detail sheets show observed comparisons only; they do not simulate a target price or let owners toggle matches in and out.

## Where things live

| What | File |
|---|---|
| Signed-in shell (header, dark sidebar, toasts) | `templates/workspace/base.html`, blocks `extra_head`, `title`, `app_content` |
| Sidebar items | built from `apps/workspace/tool_catalog.py` by `apps/workspace/navigation.py` (`nav_context("<key>")`) |
| Shared styles for tool pages | `static/site/css/free-tools-app.css` (`ft-*` classes). Use these first. |
| Older simple pages (My restaurant, Settings, Coming soon) | `.simple-page`, `.simple-page-card`, aligned to the `ft-*` look in `django-compat.css` |
| Overview tiles | `app-tiles.css` (`tool-tile*`) |
| Competitive report | `scorecard.css` (`sc-*`), partials in `templates/workspace/scorecard/` |
| Public site layout | `templates/site/base.html`; page CSS is `appertivo.css` (an export, avoid editing; put overrides in `django-compat.css`) |
| Delivery builder list | `db-*` classes at the end of `free-tools-app.css` (ranked dishes, badge) |

## Tokens (the signed-in app)

- Primary action color: orange `#ff5b35` (buttons `button button-green` render orange inside the app; the name is historical). On the public site the same class renders green. Do not hard-code a button color.
- Text: `#111416`. Muted text: `#697176`. Borders: `#e4e7e7`. Soft fill: `#f3f5f5`. Page background: `#f4f6f5`.
- Good/ready: text `#2f6b27` on `#eaf5e4` (`ft-chip green`).
- Cards: white, 1px `#e4e7e7`, radius 16px, padding 24px (`ft-card`). Inner items: radius 12 to 14px.
- Type: page title 32px bold (`h1`), card title 20px (`h2`), body 16px, hints 13 to 14px. The `eyebrow` (small caps label above the title) names the tool, with "Free" for free tools.
- Icons: Material Symbols Rounded, `<span class="material-symbols-rounded">name</span>`. The tool's icon is in `tool_catalog.py`.
- Spacing: 20px between cards, 14px between form fields.

## Page skeleton (copy this)

```django
{% extends "workspace/base.html" %}
{% load static %}
{% block extra_head %}<link rel="stylesheet" href="{% static 'site/css/free-tools-app.css' %}">{% endblock %}
{% block title %}Tool name | Appertivo{% endblock %}
{% block app_content %}
<main class="app-main-v2 ft-main">
  <div class="detail-breadcrumb"><a href="{% url 'app-overview' %}">Overview</a><span>/</span><span>Tool name</span></div>
  <div class="ft-head"><div>
    <p class="eyebrow">Tool name · Free</p>
    <h1>What the owner gets, in a sentence.</h1>
    <p>One or two lines on what it does and what it needs.</p>
  </div></div>
  <section class="ft-card"> ... </section>
</main>
{% endblock %}
```

## Components

- Form field: `<label class="ft-field"><span>Label</span><input ...></label>`; primary button `button button-green`, secondary `button`.
- Result cards: `ft-grid` of `ft-idea` (title, description, price, chips, a muted "why" line).
- Numbers: `ft-stats` of `ft-stat` (big number, small label).
- Tables: `ft-table`. Wrap in a scroll div on narrow screens.
- Notes and hints: `ft-note` (icon + muted sentence), `ft-hint` (inline muted text).
- Empty state: `<div class="ft-empty">` with one honest sentence and the next step.
- Copy buttons: `<button class="ft-copy ft-chip" data-copy="...">Copy</button>` (see `templates/workspace/links.html` for the 1-line script).
- Charts: plain CSS bars (`ft-bars`); no chart library.
- Messages: Django `messages` (they render as toasts). Success is short and specific; errors say what to do next.

## Rules

1. **Honest labels.** A tool that isn't built stays "Coming soon" in `tool_catalog.py` (sidebar badge and tile follow automatically). Example numbers are labeled as examples. The app shows real data or an honest empty state, never invented figures.
2. **One source of truth for tools.** Add or change a tool in `tool_catalog.py` first. The home page, free-tools page, overview and sidebar must agree with it; `apps/workspace/tests.py` and `apps/free_tools/tests.py` check part of this.
3. **No inline styles** except a one-off layout tweak. New styles go in `free-tools-app.css` (tool pages) or `scorecard.css` (report).
4. **AI output is labeled** ("drafts from AI; check them") and sits next to the data it was based on.
5. **Cost-bearing buttons** say so in the page copy, show what is left (for example "10 drafts left today"), and are rate limited (`apps/accounts/ratelimit.py`).
6. **Mobile first check.** Open the page at 390px wide. Tables scroll, buttons stay reachable, nothing overflows.
7. **Accessibility basics.** Every input has a label, buttons are `<button>`, color is never the only signal (decisions have text), images and charts have `aria-label` or text.
8. **Public pages** extend `site/base.html`, set `title` and `description`, and are added to the sitemap in `apps/seo/views.py` if they should be indexed.
9. **Copy voice.** Plain, direct, written for a busy owner. No "revolutionary", no invented statistics, no promises about results.

## Checklist before you finish a UI change

- [ ] Uses the skeleton, `ft-*` classes and tokens above
- [ ] Appears correctly in the sidebar, overview tile and (if public) home and free-tools pages
- [ ] Empty, error and "limit reached" states exist
- [ ] Tests cover the view (permissions, org scoping) and any cost cap
- [ ] Looked at it in a browser at desktop and 390px (Playwright screenshot is fine)

## Product pages and tool artwork

- Public product pages use `pp-*` classes (`static/site/css/product-page.css`) inside a `.pp` wrapper. Links inside `.pp` are orange except `.button`.
- `static/site/img/delivery-menu-mark.svg` is the Delivery tool mark: hero visual, and subtle tile background via `.tool-tile[data-tool="delivery"]`. Add other tools' marks the same way.

## Thumbs, data check and public layout

- Put `{% thumbs "<tool>" "<kind of thing>" subject ref %}` (load `thumbs`) next to anything a tool produced. Never put it inside a `<button>`; flip cards get a `.sc-rate-row` under them. Use `_feedback.html` once per page for the whole-page thumb.
- Every tool page that reads stored data starts with `{% tool_data_check "<tool>" %}` (load `datacheck`) and its tile shows the same list. Update `TOOL_NEEDS` in `apps/workspace/data_check.py`.
- Public marketing pages copy the home page layout: dark `hero homepage-hero`, `problem-section`, `insight-section`, `how-it-works-visual`, `faq-section`, orange `cta`. A tool's mark is an SVG in `static/site/img/`.

