# Appertivo design system

Use [tokens.css](../../static/site/css/tokens.css) as the source of values. The staff gallery at `/design-system/` renders examples with the production shell. This system is opt-in until reference approval.

## Decisions

- Preserve the PriceGap wordmark, orange accent and charcoal navigation. Use dark text on orange and brand ink for links on white. Reserve positive, negative, warning and info for outcomes. A price position is a comparison. Use text, a blue range, dark median mark and blue menu dot for all directions.
- Use system UI for immediate rendering on phones. Caption, small, body, section and title are the type scale. Regular for prose, medium for controls and bold for headings. Use reading line height for content and tight for headings. Keep dollar signs, two decimals, tabular numerals and the original units and precision rules. Never substitute zero for an unknown price.
- Space in four-pixel steps. Use one-pixel separators, small corners for controls, medium for groups and large for sheets. Flat surfaces by default, lift on hover, overlay shadow for dialogs. Use wide for reports and read for forms. Keep page gutters separate from panel padding.
- Use Material Symbols Rounded for icons. Hide decorative glyphs from assistive technology and label icon buttons. Maintain a 44px target. Show focus with a contrasting ring. Use hover fill, active press, persistent selected text and aria-current or aria-pressed. Disable duplicate submits while loading and announce progress. Respect reduced motion. Keep error messages next to their field and success in a live region.
- Keep the existing shell switch at 760px. Below it, reserve space for bottom tabs and safe areas. Use a single column for narrow controls. Switch comparisons by available container width so tablet sidebars cannot crush the table. Keep both labeled prices, sample caveats, direction, watch action and detail access. Allow long labels to wrap. Dialogs scroll independently.
