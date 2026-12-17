"""Offline Playwright matrix. See docs/design/qa-report.md for the fixture and artifact contract."""
import argparse
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import django
from playwright.sync_api import sync_playwright

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()
from django.contrib.staticfiles import finders


def exercise(p, name, w):
    """Exercise keyboard and pointer controls without making live requests."""
    if name == "app-onboarding":
        p.route("**/places/autocomplete/**", lambda route: route.fulfill(json={
            "results": [{"name": "Juniper Kitchen", "address": "Austin"}],
            "attribution": "Test",
        }))
        query = p.locator("#onb-query")
        query.fill("juniper")
        p.locator("#onb-results li").first.wait_for()
        query.press("ArrowDown")
        query.press("Enter")
        assert p.locator("#onb-confirm-name").inner_text() == "Juniper Kitchen"
        p.locator("#onb-change").click()
        assert query.evaluate("q => q === document.activeElement")
    elif name == "scorecard":
        card = p.locator(".sc-wow").first
        card.press("Enter")
        assert card.get_attribute("aria-pressed") == "true"
    elif name == "system":
        p.locator('[data-confirm]').first.click()
        p.locator('dialog[open] [value=save]').click()
        p.wait_for_selector('.toast-text')
        p.locator('input[type=number]').fill('12.35')
        assert p.locator('#price-help').is_hidden()
        p.locator('[data-mobile]').click()
        p.locator('.pc-item .pc-watch-toggle').first.click()
        assert p.locator('.pc-item .pc-watch-toggle').first.get_attribute('aria-pressed')=='true'
        p.locator('.ds-dish').first.click()
        p.wait_for_selector('dialog[open]')
        p.keyboard.press('Escape')
    elif name == 'prices':
        p.route('**/price-check/watch/',lambda r:r.fulfill(json=dict(watched=True)))
        p.locator('.pc-item .pc-watch-toggle').first.click()
        p.wait_for_selector('#pc-sheet-1 .is-watched',state='attached')
        p.route('**/price-check/dish/',lambda r:r.fulfill(json=dict(id=7,status='running')))
        p.route('**/price-check/dish/7/',lambda r:r.fulfill(json=dict(status='complete',html='<p>Matched nearby</p><ul><li><button class="pd-remove" data-row="r">Remove</button></li></ul>')))
        p.route('**/price-check/dish/7/remove/',lambda r:r.fulfill(json=dict(html='<b>Removed</b>')))
        p.locator('#pc-quick input').fill('fish')
        p.locator('#pc-quick input').press('Enter')
        p.locator('.pd-remove').click()
        p.get_by_text('Removed',exact=True).wait_for()
        p.keyboard.press('Escape')
        below = p.locator("[data-filter=below]")
        below.click()
        assert p.locator(".pc-item:visible").count() == 3
        below.click()
        assert p.locator(".pc-item:visible").count() == 8
        if w > 1200:
            p.locator('[data-sort=price]').click()
            assert p.locator('.pc-item').first.get_attribute('data-price')=='8.00'
        p.evaluate("""() => {
          const row=document.querySelector('.pc-item');
          row.querySelector('strong').textContent='Roasted'+ 'Vegetables'.repeat(15);
          document.querySelector('.pg-brand > span').textContent='Restaurant'.repeat(12);
          row.querySelector('.ds-money').append('99999999.99');
          for(let i=0;i<120;i++) row.parentNode.append(row.cloneNode(true))
        }""")
        assert not p.evaluate('document.documentElement.scrollWidth>innerWidth')


def check(args):
    source = Path(os.environ["DESIGN_SNAPSHOT_DIR"])
    assets = Path(os.environ["DESIGN_ASSETS"])
    out = args.output
    out.mkdir(parents=True, exist_ok=True)
    paths = sorted(source.glob("*.html"))
    if args.pages:
        paths = [path for path in paths if path.stem in args.pages]
    if not paths:
        raise ValueError("No fixtures found")
    report = {}
    used = set()

    def serve(route):
        url = urlsplit(route.request.url)
        if url.hostname == "fonts.googleapis.com":
            return route.fulfill(path=assets / "icons.css")
        if url.hostname == "fonts.gstatic.com":
            return route.fulfill(path=assets / "icons.ttf", content_type="font/ttf", headers={"Access-Control-Allow-Origin": "*"})
        if url.hostname == "unpkg.com" and url.path in ("/leaflet@1.9.4/dist/leaflet.css", "/leaflet@1.9.4/dist/leaflet.js"):
            return route.fulfill(path=assets / Path(url.path).name)
        if url.hostname == "localhost":
            if url.path.startswith("/static/"):
                filename = url.path[8:]
                file = finders.find(filename)
                if file:
                    used.add(filename)
                    return route.fulfill(path=file)
                errors.append("Missing asset " + filename)
            if url.path == "/" + path.name:
                return route.fulfill(path=path)
        return route.fulfill(status=204)

    with sync_playwright() as pw:
        engine = getattr(pw, args.browser)
        options = {}
        if os.environ.get(args.browser.upper()):
            options["executable_path"] = os.environ[args.browser.upper()]
        browser = engine.launch(**options)
        page = browser.new_page(service_workers="block", reduced_motion="reduce")
        page.route("**/*", serve)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        page.set_default_timeout(15000)
        for path in paths:
            errors = []
            result = report[path.stem] = dict(errors=errors, overflow=[], axe={})
            page.goto("http://localhost/" + path.name)
            if args.axe:
                page.add_script_tag(path=assets / "axe.min.js")
            for width in args.widths:
                page.set_viewport_size({"width": width, "height": 844 if width < 760 else 960})
                page.evaluate("document.fonts.ready")
                if page.evaluate("document.documentElement.scrollWidth > innerWidth + 1"):
                    result["overflow"].append(width)
                if not args.no_images:
                    page.screenshot(path=out / f"{path.stem}-{width}.jpg", quality=74, full_page=True, animations="disabled")
                if args.axe and width in (390, 1280):
                    result["axe"][width] = page.evaluate("""async () => {
                      const audit = await axe.run({runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21a','wcag21aa']}});
                      return audit.violations.map(v => [v.id, v.nodes.map(n => [n.target.join(' '), n.failureSummary])]);
                    }""")
                if args.interactions:
                    page.reload()
                    exercise(page, path.stem, width)
            if errors or result["overflow"]:
                print(path.stem, errors[:2], result["overflow"], flush=True)
            (out / "results.json").write_text(json.dumps(report, indent=2))
        browser.close()
    (out / "assets.txt").write_text("\n".join(sorted(used))+"\n")
    print(len(report), "examples in", args.browser)
    return any(v["errors"] or v["overflow"] or any(v["axe"].values()) for v in report.values())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--browser", choices=["chromium", "firefox", "webkit"], default="chromium")
    parser.add_argument("--widths", nargs="+", type=int, default=[375, 390, 768, 1280, 1440])
    parser.add_argument("--pages", nargs="+")
    parser.add_argument("--interactions", action="store_true")
    parser.add_argument("--axe", action="store_true")
    parser.add_argument("--no-images", action="store_true")
    raise SystemExit(check(parser.parse_args()))
