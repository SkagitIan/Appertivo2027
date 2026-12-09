"""Hands tasks to the job queue.

Production (DISPATCH="queue") defers a Procrastinate job after the current transaction commits.
Tests and the `--inline` command (DISPATCH="inline") collect tasks in memory and run them in-process.
"""
import time

from django.conf import settings
from django.db import transaction

QUEUE_FOR_KIND = {"crawl": "firecrawl", "discover": "openai", "menu": "openai", "region_profile": "openai"}
_inline_queue = []  # (due_monotonic, task_id)


def queue_for(kind):
    return QUEUE_FOR_KIND.get(kind, "default")


def enqueue(task, delay_seconds=0):
    delay_seconds = max(0, int(delay_seconds or 0))
    if settings.MARKET_DATA.get("DISPATCH") == "inline":
        _inline_queue.append((time.monotonic() + delay_seconds, task.pk))
        return
    task_id, kind, priority = task.pk, task.kind, task.priority

    def defer():
        from apps.market_data.tasks import execute_acquisition_task

        options = {"queue": queue_for(kind), "priority": max(0, 1000 - priority)}
        if delay_seconds:
            options["schedule_in"] = {"seconds": delay_seconds}
        execute_acquisition_task.configure(**options).defer(task_id=task_id)

    transaction.on_commit(defer)


def pending_inline():
    return list(_inline_queue)


def clear_inline():
    _inline_queue.clear()


def drain_inline(*, honor_delays=False, max_steps=500, sleep=time.sleep):
    """Run queued tasks in-process until none remain. Returns the number of executions."""
    from apps.market_data.services.runner import execute_task

    steps = 0
    while _inline_queue and steps < max_steps:
        _inline_queue.sort()
        due, task_id = _inline_queue.pop(0)
        if honor_delays:
            wait = due - time.monotonic()
            if wait > 0:
                sleep(wait)
        execute_task(task_id)
        steps += 1
    return steps
