import json

from django.conf import settings
from django.http import Http404
from django.shortcuts import render


from .content import ARTICLES, ARTICLES_BY_SLUG, CATEGORIES, TAGS, with_display_label


def index(request):
    tag = request.GET.get("tag", "")
    shown = [with_display_label(a) for a in ARTICLES if tag in a.get("tags", [])] if tag in TAGS else [with_display_label(a) for a in ARTICLES]
    counts = {key: sum(1 for a in ARTICLES if key in a.get("tags", [])) for key in TAGS}
    return render(request, "resources/index.html", {"articles": shown, "categories": CATEGORIES, "tags": [(k, TAGS[k], counts[k]) for k in TAGS if counts[k]],
                                                    "active_tag": tag if tag in TAGS else "", "active_tag_name": TAGS.get(tag, "")})


def article(request, slug):
    article_meta = ARTICLES_BY_SLUG.get(slug)
    if article_meta is None:
        raise Http404
    meta = with_display_label(article_meta)
    site = settings.SITE_URL
    url = f"{site}/resources/{slug}/"
    share_image = f"{site}/static/site/img/guides/{slug}.svg"
    meta["share_image"] = share_image
    graph = {"@context": "https://schema.org", "@graph": [
        {"@type": "Article", "headline": meta["title"], "description": meta["description"],
         "dateModified": meta["updated"], "datePublished": meta["updated"], "mainEntityOfPage": url,
         "author": {"@type": "Organization", "name": "Appertivo"},
         "publisher": {"@type": "Organization", "name": "Appertivo", "logo": {"@type": "ImageObject", "url": f"{site}/static/site/icons/icon-512.png"}},
         "image": share_image},
        {"@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Appertivo", "item": f"{site}/"},
            {"@type": "ListItem", "position": 2, "name": "Resources", "item": f"{site}/resources/"},
            {"@type": "ListItem", "position": 3, "name": meta["title"], "item": url},
        ]},
    ]}
    mine = set(meta.get("tags", []))
    related = [a for a in ARTICLES if a["slug"] != slug and mine & set(a.get("tags", []))]
    related += [a for a in ARTICLES if a["slug"] != slug and a["category"] == meta["category"] and a not in related]
    related += [a for a in ARTICLES if a["slug"] != slug and a not in related]
    context = {
        "meta": meta, "tag_links": [(k, TAGS[k]) for k in meta.get("tags", []) if k in TAGS], "article_template": f"resources/articles/{slug}.html", "related": related[:3],
        "jsonld": json.dumps(graph).replace("<", "\\u003c"),
    }
    return render(request, "resources/article.html", context)
