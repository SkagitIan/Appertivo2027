from django.urls import path as _path

from .access import staff_tool

from . import competitive, links, menu_page, review_topup, onboarding, staff_tools, views
from apps.delivery_builder import views as delivery_builder_views
from apps.monitoring import views as monitoring_views
from apps.price_check import owner_views as price_check_views
from apps.price_check import watch_views
from apps.price_check import insights_views as price_insights_views
from apps.specials import views as specials_views

def path(route, view, name=None):
    """Tools other than PriceGap are staff-only (see `staff_tool`)."""
    return _path(route, view, name=name)


def staff_path(route, view, name=None):
    return _path(route, staff_tool(view), name=name)


urlpatterns = [
    path("", views.overview, name="app-overview"),
    path("feedback/", views.feedback, name="app-feedback"),
    path("preview/switch/", views.switch_preview, name="app-preview-switch"),
    path("preview/customer-switch/", views.switch_customer_preview, name="app-customer-preview-switch"),
    path("preview/exit/", views.exit_preview, name="app-preview-exit"),
    staff_path("competitive-analysis/", competitive.page, name="app-competitive"),
    staff_path("competitive-analysis/start/", competitive.start, name="app-competitive-start"),
    staff_path("competitive-analysis/status/", competitive.status, name="app-competitive-status"),
    staff_path("competitive-analysis/add/", competitive.add, name="app-competitive-add"),
    staff_path("competitive-analysis/confirm/", competitive.confirm, name="app-competitive-confirm"),
    staff_path("competitive-analysis/menu/", competitive.menu_upload, name="app-competitive-menu"),
    staff_path("competitive-analysis/menu/skip/", competitive.menu_skip, name="app-competitive-menu-skip"),
    path("settings/export/", views.account_export, name="app-account-export"),
    path("settings/delete/", views.account_delete, name="app-account-delete"),
    staff_path("specials/", specials_views.page, name="app-specials"),
    staff_path("specials/generate/", specials_views.generate, name="app-specials-generate"),
    staff_path("specials/<int:request_id>/image.jpg", specials_views.image, name="app-specials-image"),
    staff_path("specials/<int:request_id>/image-status/", specials_views.image_status, name="app-specials-image-status"),
    staff_path("specials/<int:request_id>/dismiss/", specials_views.dismiss, name="app-specials-dismiss"),
    staff_path("specials/saved/", specials_views.saved, name="app-specials-saved"),
    staff_path("specials/save/<int:request_id>/<int:index>/", specials_views.save, name="app-specials-save"),
    staff_path("specials/saved/<int:pk>/edit/", specials_views.edit_saved, name="app-specials-edit"),
    staff_path("delivery/", delivery_builder_views.page, name="app-delivery"),
    staff_path("delivery/build/", delivery_builder_views.build, name="app-delivery-build"),
    path("price-check/", price_check_views.page, name="app-pricecheck"),
    path("neighborhood/", price_insights_views.neighborhood, name="app-neighborhood"),
    path("opportunities/", price_insights_views.opportunities, name="app-opportunities"),
    path("opportunities/start/", price_insights_views.start_opportunities, name="app-opportunities-start"),
    path("opportunities/save/", price_insights_views.save_opportunity, name="app-opportunity-save"),
    path("price-check/watchlist/", watch_views.page, name="app-pricecheck-watchlist"),
    path("price-check/watchlist/add/", watch_views.add, name="app-watch-add"),
    path("price-check/watchlist/refresh/", watch_views.refresh, name="app-watch-refresh"),
    path("price-check/watchlist/settings/", watch_views.save_settings, name="app-watch-settings"),
    path("price-check/watchlist/<int:watched_id>/<str:action>/", watch_views.item, name="app-watch-item"),
    path("price-check/watch/", price_check_views.watch, name="app-pricecheck-watch"),
    path("price-check/review/<int:match_id>/", price_check_views.review_pair, name="app-pricecheck-review"),
    path("price-check/rematch/", price_check_views.rematch, name="app-pricecheck-rematch"),
    path("price-check/start/", price_check_views.start, name="app-pricecheck-start"),
    path("price-check/status/", price_check_views.status, name="app-pricecheck-status"),
    path("price-check/new-dish/", price_check_views.new_dish, name="app-pricecheck-newdish"),
    path("price-check/dish/", price_check_views.dish_start, name="app-pricecheck-dish"),
    path("price-check/dish/<int:query_id>/", price_check_views.dish_status, name="app-pricecheck-dish-status"),
    path("price-check/dish/<int:query_id>/remove/", price_check_views.dish_remove, name="app-pricecheck-dish-remove"),
    path("price-check/recheck/", monitoring_views.recheck, name="app-pricecheck-recheck"),
    path("price-check/add/", price_check_views.add, name="app-pricecheck-add"),
    path("price-check/menu/<int:venue_id>/", price_check_views.menu, name="app-pricecheck-menu"),
    path("menu/", menu_page.page, name="app-menu"),
    path("menu/upload/", menu_page.submit, name="app-menu-upload"),
    path("reviews/more/", review_topup.more, name="app-reviews-more"),
    staff_path("links/", links.links_page, name="app-links"),
    staff_path("links/<int:pk>/", links.link_detail, name="app-link-detail"),
    staff_path("links/<int:pk>/qr.svg", links.link_qr, name="app-link-qr"),
    staff_path("links/<int:pk>/toggle/", links.link_toggle, name="app-link-toggle"),
    staff_path("tools/<slug:slug>/", views.tool_soon, name="app-tool"),
    path("restaurant/", views.my_restaurant, name="app-restaurant"),
    path("settings/", views.settings_page, name="app-settings"),
    path("subscription/", views.subscription, name="app-subscription"),
    path("restaurant/foundation/", views.refresh_foundation, name="app-foundation-refresh"),
    path("staff/<slug:name>/", staff_tools.action, name="app-staff-action"),
    path("onboarding/", onboarding.page, name="onboarding"),
    path("onboarding/places/autocomplete/", onboarding.autocomplete, name="onboarding-autocomplete"),
    path("onboarding/places/confirm/", onboarding.confirm, name="onboarding-confirm"),
    path("onboarding/foundation/", onboarding.foundation, name="onboarding-foundation"),
    path("onboarding/manual/", onboarding.manual, name="onboarding-manual"),
    path("onboarding/tools/", onboarding.tools, name="onboarding-tools"),
]

