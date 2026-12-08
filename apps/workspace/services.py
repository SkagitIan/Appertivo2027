"""Organization-scoped lookups for the signed-in owner app.

Every query here starts from the user's own organization memberships, so a user can never
reach another organization's restaurant or research jobs through these helpers.
"""
from apps.competitive_analysis.models import ResearchJob
from apps.restaurants.models import Restaurant


def user_restaurants(user):
    return Restaurant.objects.filter(organization__memberships__user=user).order_by("created_at", "pk")


def primary_restaurant(user):
    return user_restaurants(user).first()


def recent_research_jobs(user, limit=5):
    return (
        ResearchJob.objects.filter(subject__organization__memberships__user=user)
        .select_related("subject")
        .order_by("-created_at")[:limit]
    )
