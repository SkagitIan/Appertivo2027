from django.urls import path

from . import onboarding, views

urlpatterns = [
    path("", views.overview, name="app-overview"),
    path("competitive-analysis/", views.competitive, name="app-competitive"),
    path("tools/<slug:slug>/", views.tool_soon, name="app-tool"),
    path("restaurant/", views.my_restaurant, name="app-restaurant"),
    path("settings/", views.settings_page, name="app-settings"),
    path("restaurant/foundation/", views.refresh_foundation, name="app-foundation-refresh"),
    path("onboarding/", onboarding.page, name="onboarding"),
    path("onboarding/places/autocomplete/", onboarding.autocomplete, name="onboarding-autocomplete"),
    path("onboarding/places/confirm/", onboarding.confirm, name="onboarding-confirm"),
    path("onboarding/foundation/", onboarding.foundation, name="onboarding-foundation"),
    path("onboarding/manual/", onboarding.manual, name="onboarding-manual"),
    path("onboarding/tools/", onboarding.tools, name="onboarding-tools"),
]
