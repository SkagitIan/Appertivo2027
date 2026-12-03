from django.conf import settings
from django.db import models

class ToolInvocation(models.Model):
    request_id = models.CharField(max_length=80, unique=True)
    tool_name = models.CharField(max_length=100)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    organization = models.ForeignKey("accounts.Organization", null=True, blank=True, on_delete=models.SET_NULL)
    restaurant = models.ForeignKey("restaurants.Restaurant", null=True, blank=True, on_delete=models.SET_NULL)
    input_data = models.JSONField(default=dict, blank=True)
    output_summary = models.CharField(max_length=500, blank=True)
    data_source = models.CharField(max_length=80, blank=True)
    estimated_cost_usd = models.DecimalField(max_digits=10, decimal_places=6, null=True, blank=True)
    freshness_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, default="started")
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
