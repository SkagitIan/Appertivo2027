from django.urls import path

from apps.prompt_lab import views as lab
from . import views

urlpatterns = [
    path("", views.home, name="staff-home"),
    path("customers/<int:pk>/", views.customer, name="staff-customer"),
    path("customers/<int:pk>/do/<slug:name>/", views.do, name="staff-do"),
    path("customers/<int:pk>/reset/", views.send_reset, name="staff-reset"),
    path("lab/", lab.home, name="lab-home"),
    path("lab/new/", lab.new, name="lab-new"),
    path("lab/compare/", lab.compare, name="lab-compare"),
    path("lab/<uuid:pk>/", lab.detail, name="lab-detail"),
]
