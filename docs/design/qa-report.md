# Migration QA

Open **final-review.html** from the extracted review bundle. Select a screen and width. The viewer shows a baseline when a matching capture exists. The standalone highlights file embeds 12 examples at 390 and 1280px. Both use fictional restaurant records. The [inventory](screen-inventory.md) tracks template reuse separately from these rendered examples.

## Results

| Check | Result |
|---|---|
| Django | 818 tests run, 816 passed and two skipped. System and design checks passed. |
| Schema | Dry run proposes an alteration to prospects.ProspectEvent.event_type. No prospects model or migration changed since f08752f. Resolve separately before relying on a clean migration check. |
| Chromium | 102 examples at 375, 390, 768, 1280 and 1440px. No document overflow over 1px, missing requested local assets, page exceptions or console errors recorded. |
| Firefox and WebKit | 17 examples per engine at 375, 768 and 1440px passed the same layout and error checks. |
| Accessibility | 204 axe scans using WCAG 2.0 and 2.1 A and AA tags at 390 and 1280px. No reported violations after retesting product page contrast. |
| Interaction | Chromium exercised gallery confirmation, toast, validation, mobile example, watch, dialog dismissal, onboarding keyboard selection and focus return, scorecard reveal, menu filter/reset, watch sync, search polling, match exclusion and desktop sorting. Long unbroken labels, an expanded price and 120 cloned rows passed the document width check. |
| Source | Node syntax checks passed for changed JavaScript. The new design check and its detection fixture passed. |

The earlier three reference failures were resolved. The navigation assertion now follows the tool catalog and checks keys. Staff prospect detail labels the dish count. Sparse owner highlights can show the existing median and peer count, with no changes to pricing calculations.

## Review boundaries

The fixture suite combines Django client responses with templates rendered directly for hard-to-reach states. It covers public pages and articles, authentication, restaurant setup, owner tools, subscription variants, staff, custom admin pages, transactional messages and errors. See scripts/design/fixtures.py for exact contexts. Snapshot navigation uses local filenames. Anonymous and owner gallery denial, staff access and cache policy are exercised through Django.

Desktop and phone contact sheets were inspected visually. The matrix checks document width, not every internal clip or overlap. Full-page captures may show fixed navigation at the first fold. Automated scans cannot establish WCAG conformance. Hardware, screen readers, live provider responses, payment handoffs, inbox rendering, real map tiles and every conditional interaction remain unverified. No live integrations were needed. Standalone experiments and generated framework CRUD variants are outside this screenshot set.

## Reproduce

Use a development checkout with project dependencies, a disposable PostgreSQL test database and Playwright for Python with Chromium, Firefox and WebKit installed. Optional CHROMIUM, FIREFOX and WEBKIT environment variables select local executables. Set DESIGN_ASSETS to a local directory containing axe.min.js from axe-core 4.10.3, leaflet.js and leaflet.css from Leaflet 1.9.4, and icons.css from the Google Fonts Material Symbols Rounded request in templates/site/_head_assets.html with its matching TrueType font saved as icons.ttf. Use a fresh local snapshot directory for every run. Keep generated HTML private and out of Git.

```sh
python manage.py check
python manage.py check_design
python manage.py makemigrations --check --dry-run
python manage.py test --noinput --keepdb
export DESIGN_SNAPSHOT_DIR="$(mktemp -d)"
python manage.py test scripts.design.fixtures --noinput --keepdb
python -m scripts.design.browser /tmp/final --axe
python -m scripts.design.browser /tmp/controls --pages app-onboarding prices scorecard system --interactions --no-images
for engine in firefox webkit
do
  python -m scripts.design.browser /tmp/check-$engine --browser "$engine" --widths 375 768 1440 --no-images --pages dashboard prices watch system scorecard app-neighborhood app-opportunities app-onboarding app-settings app-subscription login signup home resources staff admin preview
done
python -m scripts.design.review /tmp/final /tmp/highlights.html --compact
```

The browser runner blocks service workers and fulfills unmatched network requests with HTTP 204. See results.json for per-example findings and assets.txt for observed static requests. For a full viewer, copy docs/design into a local bundle, put the Chromium output in screenshots/final inside it and run scripts.design.review without --compact targeting final-review.html in the bundle root.

## Cleanup and future changes

Source references and observed requests were checked together. Removed static/css/site.css and static/css/workspace.css, redundant pg-card rules, the unused free tools field partial and the superseded owner rows partial. The shared field include replaces the auth partial. Watch list uses the tested comparison include. Retained export and compatibility CSS still requested by the rendered pages, framework styles, dynamic chart geometry and email-safe inline styles.

The check_design command compares per-file counts against style-limits.json. It detects growth in inline styling, literal hex and RGB values, fixed type sizes and selected font or icon sources. New files start at zero outside tokens.css. It cannot catch equal-count substitutions, JavaScript styling or every CSS syntax. Review these manually alongside [component and responsive guidance](design-system.md).
