from django.db import models

class DataSource(models.Model):
    key = models.SlugField(unique=True)
    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=40)
    is_enabled = models.BooleanField(default=True)
    attribution = models.CharField(max_length=300, blank=True)
    retention_days = models.PositiveIntegerField(null=True, blank=True)
    configuration = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class ProviderDataPolicy(models.Model):
    """Explicit permissions for retaining and reusing provider content."""
    provider = models.CharField(max_length=60, unique=True)
    allow_query = models.BooleanField(default=False)
    allow_store_content = models.BooleanField(default=False)
    allow_ai_processing = models.BooleanField(default=False)
    allow_customer_display = models.BooleanField(default=False)
    allow_derived_retention = models.BooleanField(default=False)
    allow_indefinite_retention = models.BooleanField(default=False)
    retention_days = models.PositiveIntegerField(null=True, blank=True)
    attribution = models.CharField(max_length=300, blank=True)
    policy_reference = models.URLField(blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.provider} data policy"

class EnrichmentRule(models.Model):
    provider = models.CharField(max_length=40)
    operation = models.CharField(max_length=80)
    enabled = models.BooleanField(default=True)
    fields_requested = models.JSONField(default=list, blank=True)
    cache_seconds = models.PositiveIntegerField(default=86400)
    estimated_cost_usd = models.DecimalField(max_digits=10, decimal_places=6, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["provider", "operation"], name="unique_enrichment_rule")]

    def __str__(self):
        return f"{self.provider}: {self.operation}"

class IntegrationRequest(models.Model):
    provider = models.CharField(max_length=40)
    operation = models.CharField(max_length=80)
    request_id = models.CharField(max_length=80, unique=True)
    cache_key = models.CharField(max_length=64, blank=True, db_index=True)
    status = models.CharField(max_length=24, default="started")
    fields_requested = models.JSONField(default=list, blank=True)
    request_metadata = models.JSONField(default=dict, blank=True)
    response_metadata = models.JSONField(default=dict, blank=True)
    raw_response = models.JSONField(default=dict, blank=True)
    error_message = models.TextField(blank=True)
    estimated_cost_usd = models.DecimalField(max_digits=10, decimal_places=6, null=True, blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    cache_expires_at = models.DateTimeField(null=True, blank=True)
    retention_expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
