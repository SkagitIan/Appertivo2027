from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="free-tools-index"),  # hidden (redirects home) while PriceGap is the one product
    path("delivery-fee-calculator/", views.delivery_calculator, name="free-delivery-calculator"),
    path("menu-price-calculator/", views.menu_price_calculator, name="free-menu-price-calculator"),
]
