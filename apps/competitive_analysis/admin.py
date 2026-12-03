from django.contrib import admin

from .models import (
    CompetitorCandidate, DataCoverage, EvidenceRecord, MarketingActivity, Menu, MenuItem,
    RegionalMarket, ResearchJob, ReviewAcquisition, RestaurantProfile, RestaurantSource,
    WorkflowExecution, AnalysisInput, AnalysisRun, AnalysisStage, DemandSignal,
    Finding, Metric, ProductMatch, Recommendation, ReviewTopicClassification,
)


class WorkflowExecutionInline(admin.TabularInline):
    model = WorkflowExecution
    extra = 0
    readonly_fields = ("workflow_name", "stage", "status", "attempt_count", "started_at", "completed_at", "error_message", "usage", "coverage")
    can_delete = False


@admin.register(ResearchJob)
class ResearchJobAdmin(admin.ModelAdmin):
    list_display = ("subject", "status", "current_stage", "research_budget_usd", "estimated_cost_usd", "actual_cost_usd", "created_at")
    list_filter = ("status", "created_at")
    search_fields = ("subject__name", "id", "error_summary")
    readonly_fields = ("started_at", "completed_at", "estimated_cost_usd", "actual_cost_usd", "coverage", "error_summary")
    inlines = (WorkflowExecutionInline,)


@admin.register(WorkflowExecution)
class WorkflowExecutionAdmin(admin.ModelAdmin):
    list_display = ("workflow_name", "job", "restaurant", "stage", "status", "attempt_count", "created_at")
    list_filter = ("status", "workflow_name", "stage")
    search_fields = ("job__subject__name", "restaurant__name", "error_message")
    readonly_fields = ("job", "workflow_name", "stage", "restaurant", "attempt_count", "started_at", "completed_at", "input_references", "output_references", "usage", "coverage", "error_message")


@admin.register(RestaurantSource)
class RestaurantSourceAdmin(admin.ModelAdmin):
    list_display = ("restaurant", "source_type", "provider", "is_authoritative", "status", "last_checked_at", "expires_at")
    list_filter = ("source_type", "provider", "is_authoritative", "status")
    search_fields = ("restaurant__name", "url")


@admin.register(MarketingActivity)
class MarketingActivityAdmin(admin.ModelAdmin):
    list_display = ("restaurant", "activity_type", "title", "starts_at", "ends_at", "status", "observed_at")
    list_filter = ("activity_type", "status", "observed_at")
    search_fields = ("restaurant__name", "title", "description", "source_url")


@admin.register(EvidenceRecord)
class EvidenceRecordAdmin(admin.ModelAdmin):
    list_display = ("restaurant", "provider", "domain", "classification", "verification_status", "observed_at", "expires_at")
    list_filter = ("provider", "domain", "classification", "verification_status", "may_store_content", "may_send_to_ai")
    search_fields = ("restaurant__name", "source_reference", "fact_key", "source_url")


@admin.register(CompetitorCandidate)
class CompetitorCandidateAdmin(admin.ModelAdmin):
    list_display = ("name", "job", "classification", "selected", "confidence", "discovered_at")
    list_filter = ("classification", "selected", "provider")
    search_fields = ("name", "address", "job__subject__name")
    readonly_fields = ("discovered_at",)


for model in (RestaurantProfile, DataCoverage, Menu, MenuItem, ReviewAcquisition, RegionalMarket):
    admin.site.register(model)


@admin.register(AnalysisRun)
class AnalysisRunAdmin(admin.ModelAdmin):
    list_display = ("subject", "status", "research_job", "effective_observation_date", "created_at", "published_at")
    list_filter = ("status", "algorithm_version", "created_at")
    search_fields = ("subject__name", "id", "research_job__id", "error_summary")
    readonly_fields = ("started_at", "completed_at", "published_at", "coverage", "validation_errors", "frozen_input_summary")


@admin.register(AnalysisStage)
class AnalysisStageAdmin(admin.ModelAdmin):
    list_display = ("run", "name", "status", "attempt_count", "started_at", "completed_at")
    list_filter = ("status", "name")
    search_fields = ("run__subject__name", "run__id", "name")
    readonly_fields = ("run", "name", "stage_order", "dependencies", "attempt_count", "input_references", "output_references", "errors", "coverage", "started_at", "completed_at")


for model in (AnalysisInput, Metric, Finding, Recommendation, ProductMatch, ReviewTopicClassification, DemandSignal):
    admin.site.register(model)
