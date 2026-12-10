"""One JSON document with everything a review analysis run produced, for staff to download and share."""
from apps.review_analysis.models import MarketReport, VenueReviewSummary
from apps.review_analysis.services.quality import check_export

EXPORT_VERSION = 2


def build_export(run):
    report = MarketReport.objects.filter(run=run).first()
    summaries = VenueReviewSummary.objects.filter(run=run).select_related("venue").order_by("role", "venue__name")
    data = {
        "export_version": EXPORT_VERSION,
        "run": {
            "id": str(run.pk), "status": run.status, "ai_calls": run.ai_calls, "notes": run.notes,
            "period_start": run.period_start.isoformat() if run.period_start else None,
            "period_end": run.period_end.isoformat() if run.period_end else None,
            "started_at": run.started_at.isoformat() if run.started_at else None,
            "finished_at": run.finished_at.isoformat() if run.finished_at else None,
            "subject": {"id": run.subject_id, "name": run.subject.name, "google_place_id": run.subject.google_place_id},
            "competitors": [{"id": v.pk, "name": v.name, "google_place_id": v.google_place_id} for v in run.competitors.order_by("name")],
        },
        "venue_summaries": [{"venue_id": s.venue_id, "venue": s.venue.name, "role": s.role, "reviews_analyzed": s.reviews_analyzed, "summary": s.payload} for s in summaries],
        "market_report": None if report is None else {
            "rejected_findings": report.rejected_findings, "adjusted_findings": report.adjusted_findings,
            "facts": report.facts, "ingredient_section": report.ingredient_section, "menu_context": report.menu_context, "report": report.payload,
        },
    }
    data["quality_checks"] = check_export(data)  # general rules, see services/quality.py; errors mean a finding is wrong or unsupported
    return data
