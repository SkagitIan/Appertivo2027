import json

from django.conf import settings
from django.http import Http404
from django.shortcuts import render

from apps.free_tools.catalog import FREE_TOOLS_BY_KEY

from .content import ARTICLES, ARTICLES_BY_SLUG, CATEGORIES


def index(request):
    return render(request, "resources/index.html", {"articles": ARTICLES, "categories": CATEGORIES})


def article(request, slug):
    meta = ARTICLES_BY_SLUG.get(slug)
    if meta is None:
        raise Http404
    site = settings.SITE_URL
    url = f"{site}/resources/{slug}/"
    graph = {
        "@context": "https://schema.org", "@type": "Article", "headline": meta["title"], "description": meta["description"],
        "dateModified": meta["updated"], "datePublished": meta["updated"], "mainEntityOfPage": url,
        "author": {"@type": "Organization", "name": "Appertivo"},
        "publisher": {"@type": "Organization", "name": "Appertivo", "logo": {"@type": "ImageObject", "url": f"{site}/static/site/icons/icon-512.png"}},
        "image": f"{site}/static/site/img/hero-owner.jpg",
    }
    related = [a for a in ARTICLES if a["slug"] != slug and a["category"] == meta["category"]]
    related += [a for a in ARTICLES if a["slug"] != slug and a not in related]
    context = {
        "meta": meta, "article_template": f"resources/articles/{slug}.html", "related": related[:3], "tool": FREE_TOOLS_BY_KEY.get(meta["tool"]),
        "jsonld": json.dumps(graph).replace("<", "\\u003c"),
    }
    return render(request, "resources/article.html", context)
