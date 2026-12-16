from django.urls import path

from . import views, webhook

urlpatterns = [
    path("sentry/", webhook.sentry_repair, name="sentry-repair"),
    path("query/", views.query, name="ops-query"),
]
