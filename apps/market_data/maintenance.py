"""Housekeeping and recovery jobs that keep stored data and background work healthy."""
from datetime import timedelta

from django.conf import settings
from django.db import connection
from django.utils import timezone

from apps.accounts.models import RateLimitHit
from apps.integrations.models import IntegrationRequest
from apps.market_data.models import AcquisitionTask, VenueReview, SearchCell


STALE_ACQUISITION_JOB = "market_data.execute_acquisition_task"


def recover_stale_acquisition_jobs(*, now=None, stale_seconds=None, max_recoveries=None):
    """Requeue acquisition jobs whose worker disappeared before acknowledging them.

    Procrastinate can retain a ``doing`` row after a worker/container dies. Its
    normal worker startup cleanup only prunes the worker heartbeat; it does not
    make the orphaned job runnable again. This sweep is deliberately narrow:
    it only handles acquisition jobs, uses the worker heartbeat (or the last
    ``started`` event when the worker row is gone), and caps recovery attempts.
    """
    now = now or timezone.now()
    stale_seconds = stale_seconds if stale_seconds is not None else settings.MARKET_DATA.get("STALE_JOB_TIMEOUT_SECONDS", 120)
    max_recoveries = max_recoveries if max_recoveries is not None else settings.MARKET_DATA.get("STALE_JOB_MAX_RECOVERIES", 2)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s)", [7310])
        if not cursor.fetchone()[0]:
            return {"examined": 0, "requeued": 0, "failed": 0, "skipped": 0}
    examined = requeued = failed = skipped = 0
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT job.id, job.args, job.attempts
                  FROM procrastinate_jobs AS job
             LEFT JOIN procrastinate_workers AS worker ON worker.id = job.worker_id
             LEFT JOIN LATERAL (
                     SELECT MAX(event.at) AS started_at
                       FROM procrastinate_events AS event
                      WHERE event.job_id = job.id AND event.type = 'started'
                   ) AS started ON TRUE
                 WHERE job.status = 'doing'
                   AND job.task_name = %s
                   AND COALESCE(worker.last_heartbeat, started.started_at) < NOW() - (%s || ' seconds')::interval
                ORDER BY job.id
                """,
                [STALE_ACQUISITION_JOB, int(stale_seconds)],
            )
            jobs = cursor.fetchall()
        if not jobs:
            return {"examined": 0, "requeued": 0, "failed": 0, "skipped": 0}

        from procrastinate.contrib.django import app
        from apps.market_data.services.runner import refresh_run

        for job_id, args, job_attempts in jobs:
            examined += 1
            task_id = (args or {}).get("task_id") if isinstance(args, dict) else None
            task = AcquisitionTask.objects.select_related("run").filter(pk=task_id).first() if task_id else None
            if task is None or task.is_terminal:
                skipped += 1
            elif job_attempts >= max_recoveries:
                task.status = AcquisitionTask.Status.FAILED
                task.detail = "Failed safely after repeated worker recovery attempts."
                task.error = "The background worker stopped before this task completed."
                task.finished_at = now
                task.next_check_at = None
                task.save(update_fields=["status", "detail", "error", "finished_at", "next_check_at"])
                refresh_run(task.run)
                failed += 1
            else:
                task.status = AcquisitionTask.Status.QUEUED
                task.detail = "Recovered from a stopped worker; retrying."
                task.error = ""
                task.next_check_at = None
                task.save(update_fields=["status", "detail", "error", "next_check_at"])
                requeued += 1
            try:
                app.job_manager.retry_job_by_id(job_id, retry_at=now)
            except Exception:
                # Another worker or recovery sweep may have claimed the row. If
                # the job really disappeared, put the task back through the
                # normal dispatcher so a queued task cannot become orphaned.
                if task is not None and not task.is_terminal:
                    from apps.market_data.services import dispatch

                    dispatch.enqueue(task, 60)
                continue
        return {"examined": examined, "requeued": requeued, "failed": failed, "skipped": skipped}
    finally:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s)", [7310])


def purge_expired(*, reviews=False, now=None):
    """Counts of what was removed. Raw provider payloads and rate-limit rows are always purged.

    Venue reviews past `content_expires_at` are only deleted with reviews=True: finished reports read them live, so
    purging them also thins old reports. That is a retention decision for the product owner, so it is opt-in."""
    now = now or timezone.now()
    counts = {
        "rate_limit_rows": RateLimitHit.objects.filter(created_at__lt=now - timedelta(days=2)).delete()[0],
        "search_cells": SearchCell.objects.filter(expires_at__lte=now).delete()[0],
        "provider_payloads": IntegrationRequest.objects.filter(retention_expires_at__lte=now).exclude(raw_response={}).update(raw_response={}),
    }
    if reviews:
        counts["reviews"] = VenueReview.objects.filter(content_expires_at__lte=now).delete()[0]
    return counts
