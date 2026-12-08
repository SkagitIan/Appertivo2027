from django.urls import path

from . import views

urlpatterns = [
    path("", views.overview, name="app-overview"),
    path("competitive-analysis/", views.competitive, name="app-competitive"),
    path("tools/<slug:slug>/", views.tool_soon, name="app-tool"),
    path("restaurant/", views.my_restaurant, name="app-restaurant"),
    path("settings/", views.settings_page, name="app-settings"),
]
