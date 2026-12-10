from django import forms
from django.contrib import admin, messages
from django.db.models import Count, Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import path, reverse
from django.utils.text import slugify
from django.utils.html import format_html, format_html_join

from apps.market_data.models import Venue
from apps.review_analysis.models import MarketReport, ReviewAnalysisRun, VenueReviewSummary
from apps.review_analysis.services import dispatch, export, runner


def _is_uuid(value):
    import uuid
    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True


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
    change_form_template = "admin/review_analysis/run_change_form.html"
    fields = ("subject", "status", "ai_calls", "period_start", "period_end", "started_at", "finished_at", "competitor_list", "notes", "findings")
    readonly_fields = fields

    def has_change_permission(self, request, obj=None):
        return False

    @admin.display(description="Competitors")
    def competitor_list(self, obj):
        return ", ".join(v.name for v in obj.competitors.all()) or "None"

    def get_urls(self):
        custom = [path("<path:object_id>/export/", self.admin_site.admin_view(self.export_view), name="review_analysis_reviewanalysisrun_export")]
        return custom + super().get_urls()

    def export_view(self, request, object_id):
        """Download the whole run as JSON: summaries, facts, findings and opportunities."""
        if not self.has_view_permission(request):
            from django.core.exceptions import PermissionDenied
            raise PermissionDenied
        run = ReviewAnalysisRun.objects.select_related("subject").filter(pk=object_id).first() if _is_uuid(object_id) else None
        if run is None:
            raise Http404
        response = JsonResponse(export.build_export(run), json_dumps_params={"indent": 2})
        response["Content-Disposition"] = f'attachment; filename="review-analysis-{slugify(run.subject.name)}-{run.created_at:%Y%m%d}.json"'
        return response

    @admin.display(description="Market findings")
    def findings(self, obj):
        report = MarketReport.objects.filter(run=obj).first()
        if report is None:
            return "No market report yet."
        items = report.payload.get("market_findings", [])
        ideas = report.payload.get("subject_opportunities", [])
        menu = report.payload.get("menu_findings", [])
        if not items and not ideas and not menu:
            return "The report has no findings."
        out = format_html("<ul>{}</ul>", format_html_join("", "<li>[{}] {}</li>", ((i["pattern"], i["finding"]) for i in items)))
        if ideas:
            out = format_html("{}<strong>Opportunities (hypotheses to test)</strong><ul>{}</ul>", out,
                              format_html_join("", "<li>[{}, {}] {}</li>", ((i["pattern"], i["interpretation"], i["opportunity"]) for i in ideas)))
        if menu:
            out = format_html("{}<strong>Menu, price and local findings</strong><ul>{}</ul>", out,
                              format_html_join("", "<li>[{}, {}{}] {}</li>", ((i["kind"], i["interpretation"], ", partly inferred" if i["partly_inferred"] else "", i["finding"]) for i in menu)))
        return out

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
