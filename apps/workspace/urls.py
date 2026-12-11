from django.urls import path

from . import competitive, links, onboarding, staff_tools, views
from apps.delivery_menu import views as delivery_menu_views
from apps.specials import views as specials_views

urlpatterns = [
    path("", views.overview, name="app-overview"),
    path("feedback/", views.feedback, name="app-feedback"),
    path("competitive-analysis/", competitive.page, name="app-competitive"),
    path("competitive-analysis/start/", competitive.start, name="app-competitive-start"),
    path("competitive-analysis/status/", competitive.status, name="app-competitive-status"),
    path("competitive-analysis/add/", competitive.add, name="app-competitive-add"),
    path("competitive-analysis/confirm/", competitive.confirm, name="app-competitive-confirm"),
    path("competitive-analysis/menu/", competitive.menu_upload, name="app-competitive-menu"),
    path("competitive-analysis/menu/skip/", competitive.menu_skip, name="app-competitive-menu-skip"),
    path("settings/export/", views.account_export, name="app-account-export"),
    path("settings/delete/", views.account_delete, name="app-account-delete"),
    path("specials/", specials_views.page, name="app-specials"),
    path("specials/generate/", specials_views.generate, name="app-specials-generate"),
    path("delivery/", delivery_menu_views.page, name="app-delivery"),
    path("delivery/import/", delivery_menu_views.import_menu, name="app-delivery-import"),
    path("delivery/website-menu/", delivery_menu_views.use_website_menu, name="app-delivery-website"),
    path("delivery/assumptions/", delivery_menu_views.update_assumptions, name="app-delivery-assumptions"),
    path("delivery/apply/", delivery_menu_views.apply_plan, name="app-delivery-apply"),
    path("links/", links.links_page, name="app-links"),
    path("links/<int:pk>/", links.link_detail, name="app-link-detail"),
    path("links/<int:pk>/qr.svg", links.link_qr, name="app-link-qr"),
    path("links/<int:pk>/toggle/", links.link_toggle, name="app-link-toggle"),
    path("tools/<slug:slug>/", views.tool_soon, name="app-tool"),
    path("restaurant/", views.my_restaurant, name="app-restaurant"),
    path("settings/", views.settings_page, name="app-settings"),
    path("restaurant/foundation/", views.refresh_foundation, name="app-foundation-refresh"),
    path("staff/<slug:name>/", staff_tools.action, name="app-staff-action"),
    path("onboarding/", onboarding.page, name="onboarding"),
    path("onboarding/places/autocomplete/", onboarding.autocomplete, name="onboarding-autocomplete"),
    path("onboarding/places/confirm/", onboarding.confirm, name="onboarding-confirm"),
    path("onboarding/foundation/", onboarding.foundation, name="onboarding-foundation"),
    path("onboarding/manual/", onboarding.manual, name="onboarding-manual"),
    path("onboarding/tools/", onboarding.tools, name="onboarding-tools"),
]

