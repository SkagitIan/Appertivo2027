from django.conf import settings
from django.db import models


class SpecialRequest(models.Model):
    """One round of special ideas for one restaurant. Kept so the owner can come back to them and so identical asks are never re-sent."""
    restaurant = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="special_requests")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    ingredients = models.TextField()
    notes = models.CharField(max_length=300, blank=True)
    input_hash = models.CharField(max_length=64, db_index=True)
    ideas = models.JSONField(default=list, blank=True)  # [{name, description, price, why, uses}]
    menu_source = models.CharField(max_length=10, blank=True)  # owner / website / "" (what the ideas were checked against)
    ai_request_id = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
