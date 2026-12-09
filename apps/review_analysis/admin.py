from django.contrib import admin

from apps.review_analysis.models import MarketReport, ReviewAnalysisRun, VenueReviewSummary


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(ReviewAnalysisRun)
class ReviewAnalysisRunAdmin(ReadOnlyAdmin):
    list_display = ("subject", "status", "ai_calls", "period_start", "period_end", "created_at")
    list_filter = ("status",)
    readonly_fields = ("notes",)


@admin.register(VenueReviewSummary)
class VenueReviewSummaryAdmin(ReadOnlyAdmin):
    list_display = ("venue", "run", "role", "reviews_analyzed", "created_at")


@admin.register(MarketReport)
class MarketReportAdmin(ReadOnlyAdmin):
    list_display = ("run", "rejected_findings", "adjusted_findings", "updated_at")
