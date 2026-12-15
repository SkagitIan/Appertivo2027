from django.urls import path

from . import views

urlpatterns = [
    path("billing/buy/<str:plan>/", views.buy, name="billing-buy"),
    path("billing/done/", views.done, name="billing-done"),
    path("billing/claim/<str:token>/", views.claim_link, name="billing-claim"),
    path("billing/canceled/", views.canceled, name="billing-canceled"),
    path("billing/portal/", views.portal, name="billing-portal"),
    path("stripe/webhook/", views.webhook, name="stripe-webhook"),
]
