"""Hands a review analysis run to the job queue. Paid AI calls never run inside a web request."""
from django.conf import settings
from django.db import transaction

from apps.review_analysis.models import ReviewAnalysisRun
from apps.review_analysis.services.runner import _note, run_review_analysis


def execute(run_id):
    """Run one analysis; any unexpected error is recorded on the run instead of lost in the worker log."""
    run = ReviewAnalysisRun.objects.get(pk=run_id)
    if run.status not in {ReviewAnalysisRun.Status.PENDING, ReviewAnalysisRun.Status.FAILED}:
        return run  # already running or finished: never start a second paid run for the same row
    try:
        return run_review_analysis(run)
    except Exception as exc:
        run.refresh_from_db()
        _note(run, f"Run stopped: {type(exc).__name__}: {exc}")
        run.status = ReviewAnalysisRun.Status.FAILED
        run.save()
        return run


def start(run):
    """Queue the run (or run it here when REVIEW_ANALYSIS_DISPATCH is "inline", used by tests)."""
    if settings.REVIEW_ANALYSIS_DISPATCH == "inline":
        return execute(run.pk)

    def defer():
        from apps.review_analysis.tasks import run_analysis_job

        run_analysis_job.defer(run_id=str(run.pk))

    transaction.on_commit(defer)
