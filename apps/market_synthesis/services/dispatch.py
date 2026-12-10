"""Hands a synthesis run to the job queue. The paid call never runs inside a web request."""
from django.conf import settings
from django.db import transaction

from apps.market_synthesis.models import SynthesisRun
from apps.market_synthesis.services.runner import _note, run_synthesis


def execute(run_id):
    run = SynthesisRun.objects.get(pk=run_id)
    if run.status != SynthesisRun.Status.PENDING:
        return run  # never start a second paid call for the same row
    try:
        return run_synthesis(run)
    except Exception as exc:
        run.refresh_from_db()
        _note(run, f"Run stopped: {type(exc).__name__}: {exc}")
        run.status = SynthesisRun.Status.FAILED
        run.save()
        return run


def start(run):
    if settings.MARKET_SYNTHESIS["DISPATCH"] == "inline":
        return execute(run.pk)

    def defer():
        from apps.market_synthesis.tasks import run_synthesis_job

        run_synthesis_job.defer(run_id=str(run.pk))

    transaction.on_commit(defer)
