from django.conf import settings
from django.db import models

class AIProviderConfig(models.Model):
    provider = models.CharField(max_length=30, unique=True)
    enabled = models.BooleanField(default=True)
    default_model = models.CharField(max_length=100, blank=True)
    timeout_seconds = models.PositiveSmallIntegerField(default=60)
    max_retries = models.PositiveSmallIntegerField(default=2)
    pricing_per_million_tokens = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.provider

class AIRoutingRule(models.Model):
    task_category = models.CharField(max_length=60, unique=True)
    provider = models.CharField(max_length=30)
    model = models.CharField(max_length=100, blank=True)
    priority = models.PositiveSmallIntegerField(default=100)
    max_input_chars = models.PositiveIntegerField(null=True, blank=True)
    enabled = models.BooleanField(default=True)

    class Meta:
        ordering = ["priority", "task_category"]

class AIRequest(models.Model):
    class Status(models.TextChoices):
        STARTED = "started", "Started"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
    request_id = models.CharField(max_length=80, unique=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    organization = models.ForeignKey("accounts.Organization", null=True, blank=True, on_delete=models.SET_NULL)
    restaurant = models.ForeignKey("restaurants.Restaurant", null=True, blank=True, on_delete=models.SET_NULL)
    provider = models.CharField(max_length=30)
    model = models.CharField(max_length=100)
    task_category = models.CharField(max_length=60, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.STARTED)
    input_summary = models.CharField(max_length=500, blank=True)
    input_tokens = models.PositiveIntegerField(null=True, blank=True)
    output_tokens = models.PositiveIntegerField(null=True, blank=True)
    total_tokens = models.PositiveIntegerField(null=True, blank=True)
    estimated_cost_usd = models.DecimalField(max_digits=12, decimal_places=8, null=True, blank=True)
    duration_ms = models.PositiveIntegerField(null=True, blank=True)
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

class AIResponse(models.Model):
    request = models.OneToOneField(AIRequest, on_delete=models.CASCADE, related_name="response")
    text = models.TextField(blank=True)
    structured_output = models.JSONField(null=True, blank=True)
    provider_response_id = models.CharField(max_length=200, blank=True)
    provider_metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
