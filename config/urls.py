from apps.ops_console.beta import report_page
from django.contrib import admin
from django.urls import include, path
from apps.accounts.views import about, contact, home, privacy, terms
from apps.activity.views import track_event
from apps.workspace import views as workspace_views
from config.health import healthz, sentry_debug
from apps.workspace import pwa
from apps.prospects import views as prospect_views
from apps.seo import views as seo_views
from apps.workspace import links as link_views
from apps.workspace import sample_report
from apps.workspace.design import design_system
from apps.free_tools import views as free_tools_views
from apps.workspace.access import staff_tool
from django.shortcuts import redirect

urlpatterns = [
    path("design-system/", design_system, name="design-system"),
    path("market-data/", include("apps.market_data.urls")),
    path("pricegap/", lambda request: redirect("home", permanent=True), name="pricegap"),  # the home page is the Appertivo page
    path("tools/delivery-menu-autopilot/", staff_tool(free_tools_views.delivery_autopilot), name="product-delivery"),
    path("tools/generate-specials/", staff_tool(free_tools_views.specials_product), name="product-specials"),
    path("tools/generate-specials/photo/<int:request_id>.jpg", staff_tool(free_tools_views.specials_public_photo), name="product-specials-photo"),
    path("tools/restaurant-competitive-analysis/", free_tools_views.comparison, name="product-demo"),
    path("sample-report/", staff_tool(sample_report.sample_report), name="sample-report"),
    path("tools/menu-profit/", free_tools_views.retired, name="menu-profit-preview"),
    path("", home, name="home"),
    path("about/", about, name="about"),
    path("privacy/", privacy, name="privacy"),
    path("terms/", terms, name="terms"),
    path("l/<str:code>/", link_views.follow, name="link-follow"),
    path("healthz", healthz, name="healthz"),
    path("sentry-debug/", sentry_debug, name="sentry-debug"),
    path("contact/", contact, name="contact"),
    path("unsubscribe/<str:token>/", workspace_views.lifecycle_unsubscribe, name="lifecycle-unsubscribe"),
    path("robots.txt", seo_views.robots, name="robots"),
    path("sitemap.xml", seo_views.sitemap, name="sitemap"),
    path("resources/", include("apps.resources.urls")),
    path("free-tools/", include("apps.free_tools.urls")),
    path("", include("apps.billing.urls")),
    path("", include("apps.accounts.urls")),
    path("app/", include("apps.workspace.urls")),
    path("manifest.webmanifest", pwa.manifest, name="pwa-manifest"),
    path("sw.js", pwa.service_worker, name="pwa-service-worker"),
    path("offline/", pwa.offline, name="pwa-offline"),
    path("events/track/", track_event, name="track-event"),
    path("beta/<str:token>/", report_page, name="beta-report"),
    path("ops/", include("apps.ops_console.urls")),
    path("staff/", include("apps.staff_console.urls")),
    path("p/unsubscribe/<str:token>/", prospect_views.unsubscribe, name="prospect-unsubscribe"),
    path("p/<slug:slug>/go/", prospect_views.go, name="prospect-go"),
    path("p/<slug:slug>/", prospect_views.preview, name="prospect-preview"),
    path("admin/", admin.site.urls),
]
