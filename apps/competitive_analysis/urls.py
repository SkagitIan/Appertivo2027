from django.urls import path

from . import views

app_name = "competitive-analysis"
urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("new/", views.new_job, name="new-job"),
    path("places/search/", views.place_search, name="place-search"),
    path("jobs/<uuid:job_id>/", views.job_detail, name="job-detail"),
    path("jobs/<uuid:job_id>/run/", views.run_job, name="run-job"),
    path("jobs/<uuid:job_id>/analysis/start/", views.start_analysis, name="start-analysis"),
    path("analysis/<uuid:run_id>/", views.analysis_detail, name="analysis-detail"),
    path("analysis/<uuid:run_id>/stages/<int:stage_id>/retry/", views.retry_analysis_stage, name="retry-analysis-stage"),
    path("jobs/<uuid:job_id>/stages/<int:execution_id>/retry/", views.retry_stage, name="retry-stage"),
    path("restaurants/<int:restaurant_id>/", views.restaurant_detail, name="restaurant-detail"),
]
