"""Async Outscraper requests for acquisition tasks: submit in a limited slot, then poll until the result is ready.

Outscraper recommends async=true and reading /requests/{id} after the expected run time (usually 1-3 minutes).
At most MARKET_DATA_OUTSCRAPER_MAX_ACTIVE requests are in flight across all runs; Outscraper answers bursts with
"Too many requests". A task's remote_job_id holds "<stage>:<outscraper request id>" while it waits.
"""
from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from apps.integrations.services.outscraper import get_request_result
from apps.integrations.services.provider_errors import ProviderError
from apps.market_data.models import AcquisitionTask
from apps.market_data.services.outcomes import CostTally, StopTask, Wait

Kind = AcquisitionTask.Kind
Status = AcquisitionTask.Status
OUTSCRAPER_KINDS = (Kind.REVIEWS, Kind.YELP, Kind.TRIPADVISOR)
SLOT_LOCK_KEY = 73_027_301
RESERVED = "reserving"


def _setting(name):
    return settings.MARKET_DATA[name]


def _in_flight(task):
    return (AcquisitionTask.objects.filter(kind__in=OUTSCRAPER_KINDS).exclude(pk=task.pk).exclude(remote_job_id="")
            .exclude(status__in=list(AcquisitionTask.TERMINAL)).count())


def release(task):
    task.remote_job_id = ""
    task.save(update_fields=["remote_job_id"])


def submit(task, send, *, stage, detail):
    """Reserve a slot, call send() -> (request_id, log), and wait for the result. Returns a Wait outcome."""
    limit = _setting("OUTSCRAPER_MAX_ACTIVE")
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [SLOT_LOCK_KEY])
        if _in_flight(task) >= limit:
            return Wait(_setting("OUTSCRAPER_POLL_SECONDS"), f"Waiting for a free Outscraper slot ({limit} at a time).")
        task.remote_job_id = RESERVED  # holds the slot; the request itself is sent outside the lock so its log is kept
        task.save(update_fields=["remote_job_id"])
    try:
        request_id, log = send()
    except Exception:
        release(task)
        raise
    tally = CostTally()
    tally.add_log(log)
    tally.apply(task)
    task.remote_job_id, task.remote_started_at = f"{stage}:{request_id}", timezone.now()
    task.save(update_fields=["remote_job_id", "remote_started_at", "estimated_cost_usd", "cost_unknown"])
    return Wait(_setting("OUTSCRAPER_POLL_SECONDS"), detail)


def poll(task):
    """Return (stage, payload); payload is None while Outscraper is still working."""
    stage, _, request_id = task.remote_job_id.partition(":")
    if task.remote_job_id == RESERVED or not request_id:  # the worker stopped between reserving and sending
        release(task)
        raise ProviderError("Outscraper request was not sent; retrying.", provider="outscraper", retryable=True)
    try:
        payload = get_request_result(request_id)
    except ProviderError as error:
        if error.status_code == 204 or "finished with failure" in str(error):
            release(task)  # resubmit on retry; polling a failed request again would never succeed
        raise
    if payload is None:
        waited = (timezone.now() - task.remote_started_at).total_seconds() if task.remote_started_at else 0
        if waited > _setting("OUTSCRAPER_MAX_WAIT_SECONDS"):
            release(task)
            raise StopTask(f"Outscraper did not finish within {_setting('OUTSCRAPER_MAX_WAIT_SECONDS')}s.")
    return stage, payload
