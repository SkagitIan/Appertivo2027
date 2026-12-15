from django.conf import settings
from django.http import HttpResponse
from django.urls import reverse
from django.views.decorators.http import require_GET

# Private or staff areas are kept out of crawlers. (Pages also send noindex where they are reachable.)
DISALLOWED = ["/app/", "/admin/", "/staff/", "/market-data/", "/events/", "/password-reset/", "/offline/", "/l/"]


@require_GET
def robots(request):
    lines = ["User-agent: *"] + [f"Disallow: {path}" for path in DISALLOWED]
    lines += ["", f"Sitemap: {settings.SITE_URL}/sitemap.xml", ""]
    return HttpResponse("\n".join(lines), content_type="text/plain")


def sitemap_entries():
    """(path, lastmod-or-None) for every public, indexable page."""
    from apps.free_tools.catalog import FREE_TOOLS
    from apps.resources.content import ARTICLES

    entries = [(reverse("home"), None), (reverse("about"), None), (reverse("contact"), None), (reverse("privacy"), None), (reverse("terms"), None), (reverse("resources-index"), None)]
    if not settings.STAFF_ONLY_TOOLS:  # these pages are hidden while PriceGap is the one product
        entries += [(reverse("free-tools-index"), None), (reverse("product-delivery"), None), (reverse("product-specials"), None)]
    entries += [(reverse("resources-article", args=[a["slug"]]), a["updated"]) for a in ARTICLES]
    entries += [(reverse(t["url_name"]), None) for t in FREE_TOOLS if t.get("public")]
    from apps.workspace.sample_report import sample_run

    if sample_run() is not None and not settings.STAFF_ONLY_TOOLS:
        entries.append((reverse("sample-report"), None))
    return entries


@require_GET
def sitemap(request):
    rows = []
    for path, lastmod in sitemap_entries():
        row = f"<url><loc>{settings.SITE_URL}{path}</loc>"
        if lastmod:
            row += f"<lastmod>{lastmod}</lastmod>"
        rows.append(row + "</url>")
    xml = '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + "".join(rows) + "</urlset>"
    return HttpResponse(xml, content_type="application/xml")
