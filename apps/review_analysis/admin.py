from django import forms
from django.contrib import admin, messages
from django.db.models import Count, Q
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.html import format_html, format_html_join

from apps.market_data.models import Venue
from apps.review_analysis.models import MarketReport, ReviewAnalysisRun, VenueReviewSummary
from apps.review_analysis.services import dispatch, runner


class StartForm(forms.Form):
    venue = forms.ChoiceField(label="Venue to analyze")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        venues = Venue.objects.annotate(n=Count("reviews", filter=~Q(reviews__text=""))).filter(n__gt=0).order_by("name")
        self.fields["venue"].choices = [("", "Choose a venue")] + [(v.pk, f"{v.name} ({v.n} reviews with text)") for v in venues]


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(ReviewAnalysisRun)
class ReviewAnalysisRunAdmin(admin.ModelAdmin):
    list_display = ("subject", "status", "ai_calls", "period_start", "period_end", "created_at")
    list_filter = ("status",)
    fields = ("subject", "status", "ai_calls", "period_start", "period_end", "started_at", "finished_at", "competitor_list", "notes", "findings")
    readonly_fields = fields

    def has_change_permission(self, request, obj=None):
        return False

    @admin.display(description="Competitors")
    def competitor_list(self, obj):
        return ", ".join(v.name for v in obj.competitors.all()) or "None"

    @admin.display(description="Market findings")
    def findings(self, obj):
        report = MarketReport.objects.filter(run=obj).first()
        if report is None:
            return "No market report yet."
        items = report.payload.get("market_findings", [])
        if not items:
            return "The report has no findings."
        return format_html("<ul>{}</ul>", format_html_join("", "<li>[{}] {}</li>", ((i["pattern"], i["finding"]) for i in items)))

    def add_view(self, request, form_url="", extra_context=None):
        """Staff page: preview what an analysis would cost (no AI calls), then queue it."""
        if not self.has_add_permission(request):
            from django.core.exceptions import PermissionDenied
            raise PermissionDenied
        form = StartForm(request.POST or None)
        context = {**self.admin_site.each_context(request), "title": "Start a review analysis", "opts": self.model._meta, "form": form}
        if request.method == "POST" and form.is_valid():
            subject = Venue.objects.get(pk=form.cleaned_data["venue"])
            competitors = runner.competitors_from_latest_set(subject)
            if not competitors:
                messages.error(request, "This venue has no matched competitors yet. Run market data acquisition first.")
                return render(request, "admin/review_analysis/start.html", context)
            run = runner.create_run(subject, competitors, organization=None, user=request.user)
            if "start" in request.POST:
                dispatch.start(run)
                messages.success(request, "Queued. Refresh this run to see its status; it can take a few minutes.")
                return redirect(reverse("admin:review_analysis_reviewanalysisrun_change", args=[run.pk]))
            context.update(plan=runner.plan_run(run), competitors=competitors, subject=subject)
            run.delete()  # a preview leaves nothing behind
        return render(request, "admin/review_analysis/start.html", context)


@admin.register(VenueReviewSummary)
class VenueReviewSummaryAdmin(ReadOnlyAdmin):
    list_display = ("venue", "run", "role", "reviews_analyzed", "created_at")


@admin.register(MarketReport)
class MarketReportAdmin(ReadOnlyAdmin):
    list_display = ("run", "rejected_findings", "adjusted_findings", "updated_at")
