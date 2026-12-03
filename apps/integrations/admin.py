from django.contrib import admin
from .models import DataSource, EnrichmentRule, IntegrationRequest, ProviderDataPolicy

admin.site.register(DataSource)
admin.site.register(IntegrationRequest)
admin.site.register(EnrichmentRule)


@admin.register(ProviderDataPolicy)
class ProviderDataPolicyAdmin(admin.ModelAdmin):
    list_display = ("provider", "allow_query", "allow_store_content", "allow_ai_processing", "allow_customer_display", "allow_derived_retention", "allow_indefinite_retention", "retention_days", "reviewed_at")
    list_filter = ("allow_query", "allow_store_content", "allow_ai_processing", "allow_customer_display", "allow_derived_retention", "allow_indefinite_retention")
    search_fields = ("provider", "policy_reference", "notes")
