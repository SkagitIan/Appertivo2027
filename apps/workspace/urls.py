from django.urls import path

from . import competitive, links, menu_page, review_topup, onboarding, staff_tools, views
from apps.delivery_builder import views as delivery_builder_views
from apps.price_check import owner_views as price_check_views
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
    path("specials/<int:request_id>/image.jpg", specials_views.image, name="app-specials-image"),
    path("specials/<int:request_id>/image-status/", specials_views.image_status, name="app-specials-image-status"),
    path("specials/<int:request_id>/dismiss/", specials_views.dismiss, name="app-specials-dismiss"),
    path("specials/saved/", specials_views.saved, name="app-specials-saved"),
    path("specials/save/<int:request_id>/<int:index>/", specials_views.save, name="app-specials-save"),
    path("specials/saved/<int:pk>/edit/", specials_views.edit_saved, name="app-specials-edit"),
    path("delivery/", delivery_builder_views.page, name="app-delivery"),
    path("delivery/build/", delivery_builder_views.build, name="app-delivery-build"),
    path("price-check/", price_check_views.page, name="app-pricecheck"),
    path("price-check/start/", price_check_views.start, name="app-pricecheck-start"),
    path("price-check/status/", price_check_views.status, name="app-pricecheck-status"),
    path("price-check/add/", price_check_views.add, name="app-pricecheck-add"),
    path("price-check/menu/<int:venue_id>/", price_check_views.menu, name="app-pricecheck-menu"),
    path("menu/", menu_page.page, name="app-menu"),
    path("menu/upload/", menu_page.submit, name="app-menu-upload"),
    path("reviews/more/", review_topup.more, name="app-reviews-more"),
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

