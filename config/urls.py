from django.contrib import admin
from django.urls import include, path
from apps.accounts.views import home
from apps.competitive_analysis.views import demo_report, menu_profit_preview
from apps.activity.views import track_event
from apps.workspace import pwa

urlpatterns = [
    path("staff/research/", include("apps.competitive_analysis.urls")),
    path("market-data/", include("apps.market_data.urls")),
    path("tools/restaurant-competitive-analysis/", demo_report, name="product-demo"),
    path("tools/menu-profit/", menu_profit_preview, name="menu-profit-preview"),
    path("", home, name="home"),
    path("", include("apps.accounts.urls")),
    path("app/", include("apps.workspace.urls")),
    path("manifest.webmanifest", pwa.manifest, name="pwa-manifest"),
    path("sw.js", pwa.service_worker, name="pwa-service-worker"),
    path("offline/", pwa.offline, name="pwa-offline"),
    path("events/track/", track_event, name="track-event"),
    path("admin/", admin.site.urls),
]
