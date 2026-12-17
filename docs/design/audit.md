# Appertivo design audit

Development f08752f · Django templates, CSS and native JS. [Inventory](screen-inventory.md) · [Route register](routes.md) · [Source counts](style-inventory.md) · [Captures](screenshots/before/)

## Owner journey

1. [Login](screenshots/before/login-390.jpg) and [onboarding](screenshots/before/app-onboarding-390.jpg) have the strongest focus. One heading and one obvious task work well on a phone. Keep their restraint. The public home extends over many screens and uses a separate demonstration animation.
2. [Overview](screenshots/before/dashboard-1280.jpg) mixes a narrow gradient banner, green labels, outlined actions and six large tool tiles. The banner stops short of the grid edge. White on brand orange has roughly 3:1 contrast, too low for ordinary text. Prioritize one action and compact staff tools. [Mobile](screenshots/before/dashboard-390.jpg) requires a long scroll.
3. [My Menu](screenshots/before/prices-1280.jpg) already aligns prices and exposes sorting, but the headline dominates and filter counts wrap into two lines. Red, green and amber suggest a judgment about prices. Use labels, consistent neutral ranges and separate status colors. The nested watch control inside a button role risks being lost to assistive technology.
4. [Phone comparison](screenshots/before/prices-375.jpg) fits substantial information but the two amounts have no explicit labels. Preserve the tap-to-inspect pattern, label both amounts and make the star independently operable. [Tablet](screenshots/before/prices-768.jpg) switches layout just above the phone threshold, before the full table fits. Use content width for the table decision.
5. [Scan](screenshots/before/state-scan-390.jpg), [empty](screenshots/before/state-empty-390.jpg) and [plan](screenshots/before/state-plan-390.jpg) alternate between a dark display and generic cards. Keep the live counts, distinguish missing information from errors and centralize action styling.

## Architecture and priorities

- The exported appertivo stylesheet concatenates successive themes. Django compatibility, app tiles, product and app layout styles then load globally. Tool CSS adds more overrides. No Tailwind build or HTMX dependency is needed. Two older static/css files and legacy dashboard selectors are candidates for runtime tracing before deletion.
- The [literal inventory](style-inventory.md) shows 28 media conditions, 41 radius values, 81 shadow strings and 82 size strings including prototype and mail styles. Font shorthands hide additional sizes. Counts include fallback and historical declarations. Material Symbols Rounded is the main icon set alongside inline SVG, emoji and text arrows. Font loading depends on Google.
- The same button-green name means different colors across shells. Card families include simple-page, ft, tool-tile, pg and scorecard. Forms mix Django field includes and hand-written controls. Reports combine SVG, inline percentages and CSS bars. Retain dynamic geometry. Consolidate colors, units, keyboard behavior and button targets first. Respect reduced motion for progress and staged results.
- [Staff customer](screenshots/before/staff-customers-1-390.jpg) and [admin](screenshots/before/admin-390.jpg) have the greatest density and navigation risk outside the two references. Public resources use a separate reading layout. Email clients require inline styles and independent tests.

## Evidence limits

Playwright Chromium rendered Django test-client responses with local assets and a cached Material font. 83 examples including the separate [Workflow Lab](screenshots/before/workflow-lab-390.jpg) and [delivery prototype](screenshots/before/prototype-1280.jpg) at 390 and 1280, plus three extra widths per reference and four phone viewport captures. The price fixtures were refreshed against the unchanged baseline commit with the production row formatter for direct comparison. Review used contact sheets for breadth and focused inspection for the references. Staff and owner accounts use isolated PostgreSQL data. The comparison report and scan states are synthetic. Email HTML uses partial contexts, not inbox delivery. Full-page screenshots show fixed bars at viewport boundaries. No remote service calls, charges or outgoing mail.

Source review only for valid purchase returns, published sample, prospect links, specific prompt runs and comparisons, completed legacy analyses, signed success links, most admin record forms and provider-dependent transitions. The URL register includes action endpoints that do not present screens. No claim of full interaction or assistive technology coverage.
