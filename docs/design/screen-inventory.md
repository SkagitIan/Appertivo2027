# Screen inventory

Baseline f08752f covers 117 Django HTML templates, one standalone Workflow Lab and one documentation prototype. Issues describe the baseline. Shared design includes inherited changes through layouts and styles. See [QA coverage](qa-report.md) for rendered examples. Each row identifies a template or embedded surface. Shared parts inherit the host route and access. Paths with braces require a record or token. Issues include static review risks. See [baseline](screenshots/before/) for rendered coverage and [route register](routes.md) for actions, redirects, JSON and framework admin views.

| Surface | Route or host | Source | Issue | Migration |
|---|---|---|---|---|
| Staff gallery | `/design-system/` | `templates/components/gallery.html` | New private reference | Reference |
| admin_dashboard/index | `/admin/` | `apps/admin_dashboard/templates/admin_dashboard/index.html` | Separate layout and type defaults | Shared design |
| 404 | Unmatched URL (404) | `templates/404.html` | Separate layout and type defaults | Shared design |
| admin/menu_analysis/ingredient_changelist | `/admin/menu_analysis/ingredient/` | `templates/admin/menu_analysis/ingredient_changelist.html` | Separate layout and type defaults | Shared design |
| admin/menu_analysis/overview | `/admin/menu_analysis/ingredient/overview/` | `templates/admin/menu_analysis/overview.html` | Separate layout and type defaults, wide table risk, inline styling | Shared design |
| admin/review_analysis/run_change_form | `/admin/review_analysis/reviewanalysisrun/{id}/change/` | `templates/admin/review_analysis/run_change_form.html` | Separate layout and type defaults | Shared design |
| admin/review_analysis/start | `/admin/review_analysis/reviewanalysisrun/add/` | `templates/admin/review_analysis/start.html` | Separate layout and type defaults, wide table risk | Shared design |
| admin_dashboard/dashboard | `/admin/operations/` | `templates/admin_dashboard/dashboard.html` | Separate layout and type defaults, wide table risk | Shared design |
| auth/_field | `Login, signup and reset` | `templates/auth/_field.html` | Separate form scale and validation layout | Replaced |
| auth/_layout | `Login, signup and reset` | `templates/auth/_layout.html` | Separate form scale and validation layout | Shared design |
| auth/login | `/login/` | `templates/auth/login.html` | Separate form scale and validation layout, inline styling | Shared design |
| auth/password_reset | `/password-reset/` | `templates/auth/password_reset.html` | Separate form scale and validation layout | Shared design |
| auth/password_reset_confirm | `/password-reset/{uid}/{token}/` | `templates/auth/password_reset_confirm.html` | Separate form scale and validation layout | Shared design |
| auth/password_reset_done | `/password-reset/done/` | `templates/auth/password_reset_done.html` | Separate form scale and validation layout | Shared design |
| auth/password_reset_sent | `/password-reset/sent/` | `templates/auth/password_reset_sent.html` | Separate form scale and validation layout | Shared design |
| auth/signup | `/signup/` | `templates/auth/signup.html` | Separate form scale and validation layout | Shared design |
| billing/done | `/billing/done/` | `templates/billing/done.html` | Payment state hierarchy and inline styles, inline styling | Shared design |
| emails/_base | `Email layout` | `templates/emails/_base.html` | Inline colors and type, check dark mode and text parity, wide table risk, inline styling | Shared design |
| emails/_button | `Email layout` | `templates/emails/_button.html` | Inline colors and type, check dark mode and text parity, wide table risk, inline styling | Shared design |
| emails/claim_purchase | `Email · claim_purchase (+ text)` | `templates/emails/claim_purchase.html` | Inline colors and type, check dark mode and text parity, inline styling | Shared design |
| emails/competitive_list | `Email · competitive_list (+ text)` | `templates/emails/competitive_list.html` | Inline colors and type, check dark mode and text parity, inline styling | Shared design |
| emails/competitive_ready | `Email · competitive_ready (+ text)` | `templates/emails/competitive_ready.html` | Inline colors and type, check dark mode and text parity, inline styling | Shared design |
| emails/contact_message | `Email · contact_message (+ text)` | `templates/emails/contact_message.html` | Inline colors and type, check dark mode and text parity, inline styling | Shared design |
| emails/first_tool | `Email · first_tool (+ text)` | `templates/emails/first_tool.html` | Inline colors and type, check dark mode and text parity, inline styling | Shared design |
| emails/password_reset | `Email · password_reset (+ text)` | `templates/emails/password_reset.html` | Inline colors and type, check dark mode and text parity, inline styling | Shared design |
| emails/price_changes | `Email · price_changes (+ text)` | `templates/emails/price_changes.html` | Inline colors and type, check dark mode and text parity, inline styling | Shared design |
| emails/week_one | `Email · week_one (+ text)` | `templates/emails/week_one.html` | Inline colors and type, check dark mode and text parity, inline styling | Shared design |
| emails/welcome | `Email · welcome (+ text)` | `templates/emails/welcome.html` | Inline colors and type, check dark mode and text parity, inline styling | Shared design |
| free_tools/_field | `Calculator forms` | `templates/free_tools/_field.html` | Product-specific button and input rules, inline styling | Replaced |
| free_tools/comparison | `/tools/restaurant-competitive-analysis/` | `templates/free_tools/comparison.html` | Product-specific button and input rules | Shared design |
| free_tools/delivery_autopilot | `/tools/delivery-menu-autopilot/` | `templates/free_tools/delivery_autopilot.html` | Product-specific button and input rules | Shared design |
| free_tools/specials_product | `/tools/generate-specials/` | `templates/free_tools/specials_product.html` | Product-specific button and input rules | Shared design |
| home | `/` | `templates/home.html` | Separate layout and type defaults | Shared design |
| prospects/preview | `/p/{slug}/` | `templates/prospects/preview.html` | Separate outreach stylesheet | Shared design |
| prospects/unsubscribe | `/p/unsubscribe/{token}/` | `templates/prospects/unsubscribe.html` | Separate outreach stylesheet, inline styling | Shared design |
| pwa/offline | `/offline/` | `templates/pwa/offline.html` | Standalone offline branding | Shared design |
| resources/_guides | `Product pages and home` | `templates/resources/_guides.html` | Article reading width and heading rhythm, inline styling | Shared design |
| resources/article | `/resources/{slug}/` | `templates/resources/article.html` | Article reading width and heading rhythm, inline styling | Shared design |
| resources/articles/delivery-app-fees | `/resources/delivery-app-fees/` | `templates/resources/articles/delivery-app-fees.html` | Article reading width and heading rhythm | Shared design |
| resources/articles/food-cost-percentage | `/resources/food-cost-percentage/` | `templates/resources/articles/food-cost-percentage.html` | Article reading width and heading rhythm | Shared design |
| resources/articles/how-to-price-a-menu-item | `/resources/how-to-price-a-menu-item/` | `templates/resources/articles/how-to-price-a-menu-item.html` | Article reading width and heading rhythm | Shared design |
| resources/articles/menu-engineering-basics | `/resources/menu-engineering-basics/` | `templates/resources/articles/menu-engineering-basics.html` | Article reading width and heading rhythm | Shared design |
| resources/articles/menu-markup-for-delivery | `/resources/menu-markup-for-delivery/` | `templates/resources/articles/menu-markup-for-delivery.html` | Article reading width and heading rhythm | Shared design |
| resources/articles/name-and-describe-a-special | `/resources/name-and-describe-a-special/` | `templates/resources/articles/name-and-describe-a-special.html` | Article reading width and heading rhythm | Shared design |
| resources/articles/price-a-special | `/resources/price-a-special/` | `templates/resources/articles/price-a-special.html` | Article reading width and heading rhythm | Shared design |
| resources/articles/prime-cost | `/resources/prime-cost/` | `templates/resources/articles/prime-cost.html` | Article reading width and heading rhythm | Shared design |
| resources/articles/read-a-vendor-invoice | `/resources/read-a-vendor-invoice/` | `templates/resources/articles/read-a-vendor-invoice.html` | Article reading width and heading rhythm | Shared design |
| resources/articles/research-your-local-competitors | `/resources/research-your-local-competitors/` | `templates/resources/articles/research-your-local-competitors.html` | Article reading width and heading rhythm | Shared design |
| resources/articles/run-and-review-specials | `/resources/run-and-review-specials/` | `templates/resources/articles/run-and-review-specials.html` | Article reading width and heading rhythm | Shared design |
| resources/articles/track-marketing-with-qr-codes | `/resources/track-marketing-with-qr-codes/` | `templates/resources/articles/track-marketing-with-qr-codes.html` | Article reading width and heading rhythm | Shared design |
| resources/articles/turn-surplus-into-specials | `/resources/turn-surplus-into-specials/` | `templates/resources/articles/turn-surplus-into-specials.html` | Article reading width and heading rhythm | Shared design |
| resources/articles/use-your-reviews-to-plan | `/resources/use-your-reviews-to-plan/` | `templates/resources/articles/use-your-reviews-to-plan.html` | Article reading width and heading rhythm | Shared design |
| resources/articles/why-daily-specials-matter | `/resources/why-daily-specials-matter/` | `templates/resources/articles/why-daily-specials-matter.html` | Article reading width and heading rhythm | Shared design |
| resources/articles/write-a-restaurant-special | `/resources/write-a-restaurant-special/` | `templates/resources/articles/write-a-restaurant-special.html` | Article reading width and heading rhythm | Shared design |
| resources/index | `/resources/` | `templates/resources/index.html` | Article reading width and heading rhythm, inline styling | Shared design |
| site/_head_assets | `Public shell and product embeds` | `templates/site/_head_assets.html` | Exported typography and mixed CTA colors | Shared design |
| site/_pricegap_map | `Public shell and product embeds` | `templates/site/_pricegap_map.html` | Exported typography and mixed CTA colors | Shared design |
| site/_pricegap_mock | `Public shell and product embeds` | `templates/site/_pricegap_mock.html` | Exported typography and mixed CTA colors, inline styling | Shared design |
| site/about | `/about/` | `templates/site/about.html` | Exported typography and mixed CTA colors | Shared design |
| site/base | `Public shell and product embeds` | `templates/site/base.html` | Exported typography and mixed CTA colors | Shared design |
| site/contact | `/contact/` | `templates/site/contact.html` | Exported typography and mixed CTA colors, inline styling | Shared design |
| site/privacy | `/privacy/` | `templates/site/privacy.html` | Exported typography and mixed CTA colors | Shared design |
| site/sample_report | `/sample-report/` | `templates/site/sample_report.html` | Exported typography and mixed CTA colors | Shared design |
| site/terms | `/terms/` | `templates/site/terms.html` | Exported typography and mixed CTA colors | Shared design |
| site/unsubscribe | `/unsubscribe/{token}/` | `templates/site/unsubscribe.html` | Exported typography and mixed CTA colors, inline styling | Shared design |
| staff/_funnel | `/staff/*` | `templates/staff/_funnel.html` | Dense operational controls at phone widths | Shared design |
| staff/base | `/staff/*` | `templates/staff/base.html` | Dense operational controls at phone widths | Shared design |
| staff/customer | `/staff/customers/{id}/` | `templates/staff/customer.html` | Dense operational controls at phone widths | Shared design |
| staff/home | `/staff/` | `templates/staff/home.html` | Dense operational controls at phone widths, wide table risk | Shared design |
| staff/lab_compare | `/staff/lab/compare/?a=A&b=B` | `templates/staff/lab_compare.html` | Dense operational controls at phone widths, inline styling | Shared design |
| staff/lab_detail | `/staff/lab/{uuid}/` | `templates/staff/lab_detail.html` | Dense operational controls at phone widths | Shared design |
| staff/lab_home | `/staff/lab/` | `templates/staff/lab_home.html` | Dense operational controls at phone widths, wide table risk | Shared design |
| staff/lab_new | `/staff/lab/new/` | `templates/staff/lab_new.html` | Dense operational controls at phone widths | Shared design |
| staff/price_check | `/staff/price-check/` | `templates/staff/price_check.html` | Dense operational controls at phone widths, wide table risk | Shared design |
| staff/price_check_audit | `/staff/price-check/{id}/` | `templates/staff/price_check_audit.html` | Dense operational controls at phone widths, wide table risk | Shared design |
| staff/price_check_detail | `/staff/price-check/{id}/` | `templates/staff/price_check_detail.html` | Dense operational controls at phone widths, wide table risk, inline styling | Shared design |
| staff/prospect | `/staff/prospects/{id}/` | `templates/staff/prospect.html` | Dense operational controls at phone widths, wide table risk | Shared design |
| staff/prospects | `/staff/prospects/` | `templates/staff/prospects.html` | Dense operational controls at phone widths, wide table risk | Shared design |
| staff/social_content | `/staff/content/` | `templates/staff/social_content.html` | Dense operational controls at phone widths | Shared design |
| workspace/_data_check | `/app/*` | `templates/workspace/_data_check.html` | Mixed shell and tool spacing | Shared design |
| workspace/_data_check_tool | `/app/*` | `templates/workspace/_data_check_tool.html` | Mixed shell and tool spacing | Shared design |
| workspace/_feedback | `/app/*` | `templates/workspace/_feedback.html` | Mixed shell and tool spacing | Shared design |
| workspace/_foundation | `/app/*` | `templates/workspace/_foundation.html` | Mixed shell and tool spacing | Shared design |
| workspace/_staff_bar | `/app/*` | `templates/workspace/_staff_bar.html` | Mixed shell and tool spacing, verify focus return | Shared design |
| workspace/_thumbs | `/app/*` | `templates/workspace/_thumbs.html` | Mixed shell and tool spacing | Shared design |
| workspace/base | `/app/*` | `templates/workspace/base.html` | Mixed shell and tool spacing, verify focus return | Shared design |
| workspace/competitive | `/app/competitive-analysis/` | `templates/workspace/competitive.html` | Mixed shell and tool spacing, inline styling | Shared design |
| workspace/competitive_progress | `/app/competitive-analysis/` | `templates/workspace/competitive_progress.html` | Mixed shell and tool spacing, inline styling | Shared design |
| workspace/delivery_builder/page | `/app/delivery/` | `templates/workspace/delivery_builder/page.html` | Mixed shell and tool spacing, inline styling | Shared design |
| workspace/link_detail | `/app/links/{id}/` | `templates/workspace/link_detail.html` | Mixed shell and tool spacing, wide table risk, inline styling | Shared design |
| workspace/link_off | `/l/{code}/` | `templates/workspace/link_off.html` | Mixed shell and tool spacing, inline styling | Shared design |
| workspace/links | `/app/links/` | `templates/workspace/links.html` | Mixed shell and tool spacing, wide table risk | Shared design |
| workspace/menu_page | `/app/menu/` | `templates/workspace/menu_page.html` | Mixed shell and tool spacing | Shared design |
| workspace/neighborhood | `/app/neighborhood/` | `templates/workspace/neighborhood.html` | Mixed shell and tool spacing, inline styling | Shared design |
| workspace/onboarding | `/app/onboarding/` | `templates/workspace/onboarding.html` | Mixed shell and tool spacing | Shared design |
| workspace/opportunities | `/app/opportunities/` | `templates/workspace/opportunities.html` | Mixed shell and tool spacing | Shared design |
| workspace/overview | `/app/` | `templates/workspace/overview.html` | Competing tile actions, weak orange contrast | Reference |
| workspace/price_check/_dish_result | `/app/price-check/dish/{id}/` | `templates/workspace/price_check/_dish_result.html` | Verdict colors, cramped labels and changing grid widths | Shared design |
| workspace/price_check/_rows | `/app/price-check/watchlist/` | `templates/workspace/price_check/_rows.html` | Verdict colors, cramped labels and changing grid widths, verify focus return, inline styling | Replaced |
| workspace/price_check/page | `/app/price-check/` | `templates/workspace/price_check/page.html` | Verdict colors, cramped labels and changing grid widths, verify focus return, inline styling | Reference |
| workspace/price_check/review | `/app/price-check/` | `templates/workspace/price_check/review.html` | Verdict colors, cramped labels and changing grid widths | Shared design |
| workspace/price_check/watchlist | `/app/price-check/watchlist/` | `templates/workspace/price_check/watchlist.html` | Verdict colors, cramped labels and changing grid widths | Shared design |
| workspace/restaurant | `/app/restaurant/` | `templates/workspace/restaurant.html` | Mixed shell and tool spacing | Shared design |
| workspace/scorecard/_report | `/app/competitive-analysis/ and /sample-report/` | `templates/workspace/scorecard/_report.html` | Independent chart and card hierarchy, inline styling | Shared design |
| workspace/scorecard/action | `/app/competitive-analysis/ and /sample-report/` | `templates/workspace/scorecard/action.html` | Independent chart and card hierarchy | Shared design |
| workspace/scorecard/board | `/app/competitive-analysis/ and /sample-report/` | `templates/workspace/scorecard/board.html` | Independent chart and card hierarchy, inline styling | Shared design |
| workspace/scorecard/league | `/app/competitive-analysis/ and /sample-report/` | `templates/workspace/scorecard/league.html` | Independent chart and card hierarchy, inline styling | Shared design |
| workspace/scorecard/moves | `/app/competitive-analysis/ and /sample-report/` | `templates/workspace/scorecard/moves.html` | Independent chart and card hierarchy, inline styling | Shared design |
| workspace/scorecard/signatures | `/app/competitive-analysis/ and /sample-report/` | `templates/workspace/scorecard/signatures.html` | Independent chart and card hierarchy, inline styling | Shared design |
| workspace/scorecard/social | `/app/competitive-analysis/ and /sample-report/` | `templates/workspace/scorecard/social.html` | Independent chart and card hierarchy, inline styling | Shared design |
| workspace/scorecard/talk | `/app/competitive-analysis/ and /sample-report/` | `templates/workspace/scorecard/talk.html` | Independent chart and card hierarchy, inline styling | Shared design |
| workspace/scorecard/wow | `/app/competitive-analysis/ and /sample-report/` | `templates/workspace/scorecard/wow.html` | Independent chart and card hierarchy, inline styling | Shared design |
| workspace/settings | `/app/settings/` | `templates/workspace/settings.html` | Mixed shell and tool spacing | Shared design |
| workspace/specials/_photo | `/app/specials/` | `templates/workspace/specials/_photo.html` | Mixed shell and tool spacing | Shared design |
| workspace/specials/saved | `/app/specials/saved/` | `templates/workspace/specials/saved.html` | Mixed shell and tool spacing, inline styling | Shared design |
| workspace/specials/specials | `/app/specials/` | `templates/workspace/specials/specials.html` | Mixed shell and tool spacing, inline styling | Shared design |
| workspace/subscription | `/app/subscription/` | `templates/workspace/subscription.html` | Mixed shell and tool spacing | Shared design |
| workspace/tool_soon | `/app/tools/{slug}/` | `templates/workspace/tool_soon.html` | Mixed shell and tool spacing | Shared design |
| workflow_experiment/index | `http://127.0.0.1:8011/` (standalone FastAPI) | `workflow_experiment/index.html` | Inline plum theme, separate progress, menu trial and job controls | Separate experiment |
| Delivery planner | No application URL | `docs/prototypes/delivery-menu-planner.html` | Dense pricing tables and independent styles | Prototype |
| 400 | Bad request | `templates/400.html` | Shared rendering | New |
| 403 | Permission denied | `templates/403.html` | Shared rendering | New |
| 500 | Server error | `templates/500.html` | Shared rendering | New |
| admin/base_site | /admin/ | `templates/admin/base_site.html` | Shared rendering | New |
| components/breadcrumb | Product screens and gallery | `templates/components/breadcrumb.html` | Shared rendering | New |
| components/comparison | PriceGap and gallery | `templates/components/comparison.html` | Shared rendering | New |
| components/dish_sheets | PriceGap and gallery | `templates/components/dish_sheets.html` | Shared rendering | New |
| components/error_page | HTTP errors | `templates/components/error_page.html` | Shared rendering | New |
| components/field | Authentication and gallery | `templates/components/field.html` | Shared rendering | New |
| components/heading | Owner app and gallery | `templates/components/heading.html` | Shared rendering | New |
| components/notice | App and gallery | `templates/components/notice.html` | Shared rendering | New |
| components/watch | PriceGap and gallery | `templates/components/watch.html` | Shared rendering | New |
| staff/navigation | /staff/ | `templates/staff/navigation.html` | Shared rendering | New |

## Reference components

Both references use `templates/components/shell.html` and the shared heading style. My Menu and the staff gallery use `templates/components/report_shell.html`, `comparison.html`, `watch.html` and `dish_sheets.html` in that directory. Watch list also uses comparison.html and suppresses the search action. Match review and search results are embedded states with changes scoped to the reference page.

## Conditional screens and overlays

- Public home and calculator switch between plan availability, form errors, comparison and demo states. Resources filter by tag. Login and signup include validation. Reset distinguishes valid, expired and completed links. Paid return requires a Stripe session. Claim links hand off to auth. Unsubscribe has confirmation, completion and invalid-token variants.
- Staff-only in production include the overview, competitive report, sample report, legacy product pages, links, specials, delivery and coming-soon catalog. Owners without a restaurant enter onboarding (search, suggestion, confirmation, manual, relink and tools). Account and Explore sheets, feedback, toasts and staff links live in the shell.
- My Menu covers disconnected, blocked, start, exhausted quota, reading, matching, failed, missing prices, unmatched, partial, stale, frozen, monitoring changes and results. Match review, detail sheets, thumb feedback, watch toggles and dish-search loading, error, suggestions and exclusions are embedded. Watch list reuses rows with separate empty copy. Neighborhood and opportunities depend on stored reports and job status.
- Restaurant, menu and settings include upload, extraction, validation, export and deletion. Subscription depends on pass, renewal, lapse, cancellation and portal availability. Reports include empty, progress and completed data, tool prerequisites, competitor selection and upload. Specials include generating, image pending, saved, dismissed and tag search. Links include empty, detail, QR and disabled states.
- Staff consoles require staff and often a specific customer, prospect, run or prompt pair. Admin CRUD, history and delete confirmations use installed Django templates and model permissions unless overridden above. 400, 403 and 500 use the shared error page. CSRF failures retain Django handling. The standalone delivery planner in docs is a prototype without a route.
