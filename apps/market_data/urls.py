from django.urls import path

from . import views

urlpatterns = [
    path("webhooks/firecrawl/", views.firecrawl_webhook, name="market-data-firecrawl-webhook"),
    path("runs/<int:run_id>/status/", views.run_status, name="market-data-run-status"),
    path("runs/<int:run_id>/report/", views.run_report_view, name="market-data-run-report"),
    path("runs/<int:run_id>/data/", views.run_data_view, name="market-data-run-data"),
]
