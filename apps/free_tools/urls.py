from django.urls import path

from . import views

urlpatterns = [
    path("", views.retired, name="free-tools-index"),
    path("delivery-fee-calculator/", views.retired, name="free-delivery-calculator"),
    path("menu-price-calculator/", views.retired, name="free-menu-price-calculator"),
]
