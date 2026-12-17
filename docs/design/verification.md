# Historical reference verification and approval

See [the migration QA report](qa-report.md) for current results and the follow-up to the three baseline failures.

Open [the screenshot comparison](review.html) in a browser with the adjacent screenshots directory. The gallery at `/design-system/` is interactive for authenticated staff. The review file only contains synthetic screenshots.

## Approval decisions

1. **Overview** — approve the compact PriceGap action, secondary staff tools and retained desktop sidebar and mobile account sheet.
2. **My Menu** — approve the finding-first layout, neutral price position, explicitly labeled mobile comparisons, sortable columns and independently operable watch stars.
3. **Component gallery** — approve the tokens, controls, validation, notifications, live comparison and mobile layout example.

| Width | Overview | My Menu | Gallery |
|---|---|---|---|
| 375 | [before](screenshots/before/dashboard-375.jpg) · [after](screenshots/after/dashboard-375.jpg) | [before](screenshots/before/prices-375.jpg) · [after](screenshots/after/prices-375.jpg) | [after](screenshots/after/system-375.jpg) |
| 390 | [before](screenshots/before/dashboard-390.jpg) · [after](screenshots/after/dashboard-390.jpg) | [before](screenshots/before/prices-390.jpg) · [after](screenshots/after/prices-390.jpg) | [after](screenshots/after/system-390.jpg) |
| 768 | [before](screenshots/before/dashboard-768.jpg) · [after](screenshots/after/dashboard-768.jpg) | [before](screenshots/before/prices-768.jpg) · [after](screenshots/after/prices-768.jpg) | [after](screenshots/after/system-768.jpg) |
| 1280 | [before](screenshots/before/dashboard-1280.jpg) · [after](screenshots/after/dashboard-1280.jpg) | [before](screenshots/before/prices-1280.jpg) · [after](screenshots/after/prices-1280.jpg) | [after](screenshots/after/system-1280.jpg) |
| 1440 | [before](screenshots/before/dashboard-1440.jpg) · [after](screenshots/after/dashboard-1440.jpg) | [before](screenshots/before/prices-1440.jpg) · [after](screenshots/after/prices-1440.jpg) | [after](screenshots/after/system-1440.jpg) |

## Browser results

- Playwright with Chromium, reduced motion, matching staff and owner fixtures. Rendered Django responses locally and intercepted external traffic. The price fixture uses eight example rows formatted by the production row builder. The service worker was blocked. Full-page screenshots include the fixed phone navigation at the first fold. Separate phone viewport files show the normal initial view.
- All five widths passed document overflow checks. Filter Below returned three rows, Show all reset the filter, Enter opened dish details and Escape closed them. Add Dish opened the native dialog. Tested account navigation where the tab bar appears, ascending and descending compact sorting, and desktop sorting.
- At 375, 768 and 1440, tested the gallery dialog, toast, number validation, width switch, watch control and shared detail sheet. Verified watch synchronization, search submission, polling and removal with mocked HTTP responses. A stress pass inserted 120 extra comparison rows, long unbroken restaurant and dish labels and an oversized price. No document overflow or browser error was observed in these checks.
- Inspected desktop and phone screenshots, tablet comparisons, first visit, scanning, plans, no data, frozen state, [detail](screenshots/after/pc-sheet-1-390.jpg) and [dish search](screenshots/after/pc-dish-modal-390.jpg). Both review files loaded every image selection.
- The project uses plain JavaScript for these flows. No HTMX endpoints changed. No real payments, provider calls, deliveries, production data or staff operations were used. This is a Chromium review with source inspection of gated states. Other engines, real hardware, screen readers, inbox clients, live Stripe and provider-driven jobs remain unverified.

## Regression results

Django system check and JavaScript syntax checks passed. All eight targeted tests passed, covering gallery permissions, private caching, shared components, the owner redirect, dashboard link and dish endpoints. The serial suite ran 816 tests on PostgreSQL with 811 passes, two skips and three failures. Each remaining failure was reproduced on unchanged development f08752f.

| Test | Observed baseline failure |
|---|---|
| OwnerPageTests.test_the_page_opens_with_one_finding_and_has_no_data_check | The report generates two headline variants. The test expects at least three before rendering the page. |
| PageTests.test_staff_pages_are_staff_only | The staff prospect detail lacks the expected “Dishes shown” copy. The preceding owner access check passes. |
| OverviewTests.test_free_and_paid_tools_are_treated_identically | The catalog produces ten navigation entries. The test expects eleven. |

No extra tool, new headline or prospect content was added to satisfy these expectations. One other baseline failure was resolved by rendering the candidate price position already returned by the dish endpoint. The existing dashboard link assertion now targets the new feature panel.

This branch stops at design approval. No deployment, merge, global shell replacement or legacy stylesheet removal has occurred.

### WCAG contrast spot checks

Relative luminance from the token values. These results cover the selected opaque pairs, not the entire legacy cascade.

| Text | Background | Ratio |
|---|---|---|
| ink | brand | 5.99 |
| ink | canvas | 17.04 |
| secondary | canvas | 6.18 |
| brand-ink | surface | 6.95 |
| chart | chart-soft | 6.14 |
| warning | canvas | 6.25 |
| positive | surface | 7.35 |
| negative | surface | 7.27 |
| info | surface | 8.14 |
