from django.contrib import admin, messages
from django.urls import reverse
from django.utils.html import format_html

from .models import (
    AcquisitionRun, AcquisitionTask, CompetitorChoice, CompetitorEntry, CompetitorSet, CrawlSnapshot, ExtractedMenu, MenuAsset,
    MenuItem, PlatformListing, Region, RegionalFinding, RegionalProfile, SearchResult, SocialProfile, Venue, VenueReview, WebPage, WebsiteEmail,
)
from .services.runner import known_spend


class TaskInline(admin.TabularInline):
    model = AcquisitionTask
    extra = 0
    can_delete = False
    fields = ("kind", "venue", "region", "status", "attempts", "detail", "error", "estimated_cost_usd", "cost_unknown", "started_at", "finished_at")
    readonly_fields = fields


@admin.register(AcquisitionRun)
class AcquisitionRunAdmin(admin.ModelAdmin):
    list_display = ("pk", "subject", "organization", "kind", "owner_review", "status", "report_stage", "known_cost", "started_at", "finished_at")
    list_filter = ("status", "kind", "owner_review")
    search_fields = ("subject__name", "restaurant__name")
    readonly_fields = ("organization", "restaurant", "subject", "competitor_set", "initiated_by", "status", "blocked_reason", "blocked_providers", "budget_usd", "force_refresh", "kind", "owner_review", "confirmed_at", "notified_at", "list_ready_notified_at", "list_reminded_at", "report_stage", "report_note", "started_at", "finished_at", "status_link")
    inlines = (TaskInline,)
    actions = ["resume_report_chain"]

    @admin.action(description="Resume the report chain (stuck or interrupted runs)")
    def resume_report_chain(self, request, queryset):
        """Re-queue the chain for owner runs whose chain was interrupted (stage queued/topup/matching/menu_ai/reviews/synthesis). Steps already paid for are reused."""
        from .services.runner import queue_report_chain

        stuck = [run for run in queryset.filter(owner_review=True) if run.report_stage in ("queued", "topup", "matching", "menu_ai", "reviews", "synthesis")]
        for run in stuck:
            queue_report_chain(run)
        self.message_user(request, f"Queued the report chain again for {len(stuck)} run(s); {len(queryset) - len(stuck)} skipped (not interrupted).", messages.SUCCESS)

    @admin.display(description="Known cost (USD)")
    def known_cost(self, obj):
        return known_spend(obj)

    @admin.display(description="Status JSON")
    def status_link(self, obj):
        return format_html('<a href="{}">Open</a>', reverse("market-data-run-status", args=[obj.pk]))


@admin.register(AcquisitionTask)
class AcquisitionTaskAdmin(admin.ModelAdmin):
    list_display = ("pk", "run", "kind", "venue", "status", "attempts", "detail", "estimated_cost_usd", "cost_unknown")
    list_filter = ("kind", "status")
    search_fields = ("venue__name", "detail", "error")
    actions = ("requeue",)

    @admin.action(description="Requeue selected tasks that failed")
    def requeue(self, request, queryset):
        from .services import dispatch
        from .services.runner import refresh_run

        count = 0
        for task in queryset.filter(status=AcquisitionTask.Status.FAILED):
            task.status, task.attempts, task.error, task.finished_at, task.remote_job_id = AcquisitionTask.Status.QUEUED, 0, "", None, ""
            task.save()
            refresh_run(task.run)
            dispatch.enqueue(task)
            count += 1
        self.message_user(request, f"Requeued {count} failed tasks.", messages.SUCCESS)


class EntryInline(admin.TabularInline):
    model = CompetitorEntry
    extra = 0
    can_delete = False
    fields = ("rank", "ai_name", "ai_address", "occasion", "match_status", "match_score", "distance_meters", "venue", "reason")
    readonly_fields = fields


@admin.register(CompetitorSet)
class CompetitorSetAdmin(admin.ModelAdmin):
    list_display = ("pk", "subject", "status", "model", "created_at", "expires_at")
    readonly_fields = ("subject", "status", "provider", "model", "prompt_version", "search_summary", "ai_request", "created_at", "resolved_at", "expires_at")
    exclude = ("raw_response",)
    inlines = (EntryInline,)


@admin.register(Venue)
class VenueAdmin(admin.ModelAdmin):
    list_display = ("name", "city", "business_status", "website", "places_fetched_at", "reviews_fetched_at", "reviews_with_text")
    search_fields = ("name", "google_place_id", "city")
    exclude = ("places_raw",)

    @admin.display(description="Reviews with text")
    def reviews_with_text(self, obj):
        return obj.reviews.exclude(text="").count()


@admin.register(VenueReview)
class VenueReviewAdmin(admin.ModelAdmin):
    """Read-only view of stored reviews: filter by venue to check a backfill (Venue reviews → filter → newest first)."""
    list_display = ("venue", "rating", "published_at", "provider", "short_text", "retrieved_at")
    list_filter = ("provider", "venue")
    search_fields = ("venue__name", "text")
    date_hierarchy = "published_at"
    ordering = ("-retrieved_at",)
    exclude = ("raw",)

    @admin.display(description="Text")
    def short_text(self, obj):
        return obj.text[:90]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(CrawlSnapshot)
class CrawlSnapshotAdmin(admin.ModelAdmin):
    list_display = ("venue", "status", "page_count", "credits_used", "started_at", "finished_at", "expires_at")
    list_filter = ("status",)


@admin.register(WebPage)
class WebPageAdmin(admin.ModelAdmin):
    list_display = ("venue", "kind", "url", "fetched_at")
    list_filter = ("kind",)
    search_fields = ("venue__name", "url", "title")


@admin.register(WebsiteEmail)
class WebsiteEmailAdmin(admin.ModelAdmin):
    list_display = ("venue", "address", "usable", "source_kind", "source_url", "last_seen_at")
    list_filter = ("usable", "source_kind")
    search_fields = ("venue__name", "address", "source_url")
    readonly_fields = ("venue", "page", "address", "source_url", "source_kind", "usable", "first_seen_at", "last_seen_at")


class MenuItemInline(admin.TabularInline):
    model = MenuItem
    extra = 0
    fields = ("category", "name", "price_text", "price_min", "price_max", "price_options", "source_kind", "source_url")
    readonly_fields = fields


@admin.register(ExtractedMenu)
class ExtractedMenuAdmin(admin.ModelAdmin):
    list_display = ("venue", "status", "model", "extracted_at")
    list_filter = ("status",)
    inlines = (MenuItemInline,)


admin.site.register(MenuAsset, list_display=("venue", "status", "content_type", "byte_size", "source_url"), list_filter=("status",))
admin.site.register(PlatformListing, list_display=("venue", "platform", "status", "rating", "review_count", "ranking_text", "fetched_at"), list_filter=("platform", "status"), search_fields=("venue__name",))
admin.site.register(SocialProfile, list_display=("venue", "platform", "handle", "source", "found_at"), list_filter=("platform", "source"), search_fields=("venue__name", "handle"))


class FindingInline(admin.TabularInline):
    model = RegionalFinding
    extra = 0
    fields = ("section", "title", "detail", "dishes", "venues_named", "months", "evidence_date", "basis", "source_urls")
    readonly_fields = fields
    can_delete = False


@admin.register(RegionalProfile)
class RegionalProfileAdmin(admin.ModelAdmin):
    list_display = ("region", "model", "prompt_version", "created_at", "expires_at")
    readonly_fields = ("region", "anchor_venue", "provider", "model", "prompt_version", "area_summary", "trade_area", "ai_request", "created_at", "expires_at")
    exclude = ("raw_response",)
    inlines = (FindingInline,)
admin.site.register(SearchResult, list_display=("venue", "region", "engine", "query", "position", "title"), list_filter=("engine",))
admin.site.register(Region, list_display=("city", "region", "last_fetched_at"))


@admin.register(CompetitorChoice)
class CompetitorChoiceAdmin(admin.ModelAdmin):
    list_display = ("restaurant", "venue", "choice", "created_by", "updated_at")
    list_filter = ("choice",)
    search_fields = ("restaurant__name", "venue__name")
    raw_id_fields = ("restaurant", "venue", "created_by")
