# Appertivo design system

Use [tokens.css](../../static/site/css/tokens.css) as the source of values. The staff gallery at `/design-system/` renders examples with the production shell. Use these defaults for all application surfaces. See [coverage and tests](qa-report.md).

## Decisions

- Preserve the Appertivo wordmark, orange accent and charcoal navigation. Use dark text on orange and brand ink for links on white. Reserve positive, negative, warning and info for outcomes. A price position is a comparison. Use text, a blue range, dark median mark and blue menu dot for all directions.
- Use system UI for immediate rendering on phones. Compact, caption, small, body, section and title are the type scale. Regular for prose, medium for controls and bold for headings. Use reading line height for content and tight for headings. Keep dollar signs, two decimals, tabular numerals and the original units and precision rules. Never substitute zero for an unknown price.
- Space in four-pixel steps. Use one-pixel separators, small corners for controls, medium for groups and large for sheets. Flat surfaces by default, lift on hover, overlay shadow for dialogs. Use wide for reports and read for forms. Keep page gutters separate from panel padding.
- Use Material Symbols Rounded for icons. Hide decorative glyphs from assistive technology and label icon buttons. Maintain a 44px target. Show focus with a contrasting ring. Use hover fill, active press, persistent selected text and aria-current or aria-pressed. Disable duplicate submits while loading and announce progress. Respect reduced motion. Keep error messages next to their field and success in a live region.
- Keep the existing shell switch at 760px. Below it, reserve space for bottom tabs and safe areas. Use a single column for narrow controls. Switch comparisons by available container width so tablet sidebars cannot crush the table. Keep both labeled prices, sample caveats, direction, watch action and detail access. Allow long labels to wrap. Dialogs scroll independently.

## Implementation map

Extend `components/shell.html` for a standard page or `components/report_shell.html` for a comparison. Inside `app_content`, use one `main.app-main-v2.ds-page`. Load optional local styles with the page assets block and preserve `block.super`. Shared navigation comes from the existing workspace shell and `nav_context`. Never hard-code staff navigation.

| Pattern | Reuse |
|---|---|
| Page and section | Include `components/heading.html` with title and optional label. Use `ds-section` for h2, `ds-stack` for vertical spacing and `ds-panel` for a bounded surface. |
| Navigation | Use a labeled nav for breadcrumbs or `ds-toolbar ds-tabs` links, setting aria-current for the current destination. Use native details for disclosure menus. |
| Actions | Put `ds-action` on a button or link. Add `secondary` or `icon` when appropriate. Preserve the form method and CSRF token. |
| Fields | Include components/field.html for bound Django fields. Otherwise wrap a labeled input, select or textarea with `ds-field`. Use `ds-check` for a checkbox or switch. Associate validation help with aria-describedby. |
| Report | Include `components/comparison.html` once, inside a pc pg wrapper. Pass the existing owner report rows and counts. Keep the watch URL, CSRF, poll URL and signature on the page. Load price-check.js. A venue enables the search form and requires the price-dish dialog and script. |
| Feedback | Include `components/notice.html` with title, optional detail and tone. Use the existing Appertivo.toast function for transient messages, native progress and ds-skeleton for pending data, and dialog.showModal with a labeled dialog for blocking decisions. |

Use the live examples for markup and computed token values. The system uses CSS container queries for comparisons. At 800px of available content width the labeled mobile rows switch to aligned columns. Below 660px search moves above the filters. Compact sorting and desktop sorting share state. A gap chart shows the interval from the menu price to the median. It does not represent the entire competitor distribution.

The site export, compatibility files and older tool styles remain loaded for shared dependencies. Keep new rules scoped under ds. Existing watch list and My Menu share the star and detail sheets. Both use comparison.html. My Menu has a Price a new dish button (not a search box) that opens its own page, which the phone tab bar also links to. No icon package, browser framework, database migration or production setting is required.

## Surface conventions

- Pages with an owner session use the workspace layout. Keep a single main landmark. Use components/breadcrumb.html for parent links and preserve existing permissions when building menus.
- Public pages use site/base.html. Keep calls to action legible against dark sections. Authentication uses auth/_layout.html and components/field.html. Staff consoles use staff/navigation.html. Admin inherits Django controls through admin/base_site.html.
- Include components/error_page.html through the HTTP error templates. Keep transactional messages in emails/_base.html with email-compatible inline styles.
- Test at 375 and 390px with wrapped labels, at 768px near the navigation transition, and at 1280 and 1440px for column alignment. Keep horizontal overflow inside a labeled, focusable table region where columns must remain comparable. Preserve numeric alignment and accessible text for charts. Test dialogs with Escape and check focus returns to the opener.
