"""Installable-app support. The service worker only caches the offline page, never account data."""
from django.http import JsonResponse
from django.shortcuts import render
from django.templatetags.static import static


def manifest(request):
    data = {
        "id": "/app/",
        "name": "Appertivo",
        "short_name": "Appertivo",
        "description": "Restaurant intelligence tools for independent restaurant owners.",
        "start_url": "/app/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#151b1d",
        "theme_color": "#151b1d",
        "categories": ["business", "productivity"],
        "icons": [
            {"src": static("site/icons/icon-192.png"), "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": static("site/icons/icon-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": static("site/icons/icon-maskable-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }
    return JsonResponse(data, content_type="application/manifest+json")


def service_worker(request):
    response = render(request, "pwa/sw.js", content_type="application/javascript")
    response["Cache-Control"] = "no-cache"
    response["Service-Worker-Allowed"] = "/"
    return response


def offline(request):
    return render(request, "pwa/offline.html")
