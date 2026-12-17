from django.urls import path

from apps.price_check import views as price
from apps.prompt_lab import views as lab
from apps.prospects import staff_views as prospects
from apps.social_content import views as social
from . import views

urlpatterns = [
    path("", views.home, name="staff-home"),
    path("customers/<int:pk>/", views.customer, name="staff-customer"),
    path("customers/<int:pk>/do/<slug:name>/", views.do, name="staff-do"),
    path("customers/<int:pk>/reset/", views.send_reset, name="staff-reset"),
    path("price-check/", price.home, name="price-check-home"),
    path("price-check/start/", price.start, name="price-check-start"),
    path("price-check/<int:pk>/", price.detail, name="price-check-detail"),
    path("price-check/<int:pk>/add/", price.add, name="price-check-add"),
    path("price-check/<int:pk>/match/", price.match, name="price-check-match"),
    path("prospects/", prospects.home, name="prospects-home"),
    path("prospects/bulk/", prospects.bulk, name="prospects-bulk"),
    path("prospects/<int:pk>/", prospects.detail, name="prospects-detail"),
    path("prospects/<int:pk>/do/", prospects.act, name="prospects-act"),
    path("content/", social.home, name="social-content-home"),
    path("content/generate/", social.generate, name="social-content-generate"),
    path("content/<int:pk>/image/", social.image, name="social-content-image"),
    path("lab/", lab.home, name="lab-home"),
    path("lab/new/", lab.new, name="lab-new"),
    path("lab/compare/", lab.compare, name="lab-compare"),
    path("lab/<uuid:pk>/", lab.detail, name="lab-detail"),
]
