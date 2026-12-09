from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="resources-index"),
    path("<slug:slug>/", views.article, name="resources-article"),
]
