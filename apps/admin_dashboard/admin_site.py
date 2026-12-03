from django.contrib.admin import AdminSite
from django.db.models import Count, Sum
from django.template.response import TemplateResponse
from django.urls import path
from apps.accounts.models import User
from apps.activity.models import ActivityEvent
from apps.ai_engine.models import AIRequest
from apps.documents.models import UploadedDocument
from apps.integrations.models import IntegrationRequest
from apps.restaurants.models import PlaceSnapshot, Restaurant, Review

class AppertivoAdminSite(AdminSite):
    site_header = "Appertivo operations"
    site_title = "Appertivo admin"
    index_title = "Platform administration"
    index_template = "admin_dashboard/index.html"

    def get_urls(self):
        custom_urls = [path("operations/", self.admin_view(self.operations_dashboard), name="operations-dashboard")]
        return custom_urls + super().get_urls()

    def operations_dashboard(self, request):
        ai_requests = AIRequest.objects.all()
        integrations = IntegrationRequest.objects.all()
        context = {
            **self.each_context(request),
            "title": "Appertivo operations",
            "total_users": User.objects.count(),
            "total_restaurants": Restaurant.objects.count(),
            "recent_activity": ActivityEvent.objects.select_related("user", "restaurant")[:12],
            "recent_ai": ai_requests.order_by("-created_at").select_related("user", "restaurant")[:10],
            "provider_usage": list(ai_requests.values("provider").annotate(total=Count("id"))),
            "estimated_ai_cost": ai_requests.aggregate(total=Sum("estimated_cost_usd"))["total"],
            "places_requests": integrations.filter(provider="google_places").count(),
            "outscraper_requests": integrations.filter(provider="outscraper").count(),
            "failed_requests": integrations.filter(status="failed").count() + ai_requests.filter(status="failed").count(),
            "latest_place_snapshot": PlaceSnapshot.objects.order_by("-retrieved_at").first(),
            "latest_review": Review.objects.order_by("-retrieved_at").first(),
            "recent_documents": UploadedDocument.objects.order_by("-uploaded_at").select_related("restaurant", "uploaded_by")[:10],
        }
        return TemplateResponse(request, "admin_dashboard/dashboard.html", context)
