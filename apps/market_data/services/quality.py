"""Read-only data-quality scoring for acquisition runs.

The scorecard deliberately evaluates stored acquisition output only. It never
starts a provider request, repairs a row, or changes the run being assessed.
"""

from collections import Counter

from apps.market_data.models import AcquisitionRun, AcquisitionTask, ExtractedMenu, VenueReview


HEALTHY_TASK_STATUSES = {
    AcquisitionTask.Status.SUCCEEDED,
    AcquisitionTask.Status.CACHED,
    AcquisitionTask.Status.SKIPPED,
}
ACTIVE_TASK_STATUSES = {
    AcquisitionTask.Status.QUEUED,
    AcquisitionTask.Status.RUNNING,
    AcquisitionTask.Status.WAITING,
}
RETIRED_TASK_KINDS = {AcquisitionTask.Kind.YELP, AcquisitionTask.Kind.TRIPADVISOR}
CORE_TASK_KINDS = {
    AcquisitionTask.Kind.DISCOVER,
    AcquisitionTask.Kind.RESOLVE,
    AcquisitionTask.Kind.DETAILS,
    AcquisitionTask.Kind.CRAWL,
    AcquisitionTask.Kind.MENU,
    AcquisitionTask.Kind.REVIEWS,
    AcquisitionTask.Kind.SEARCH,
    AcquisitionTask.Kind.REGION,
    AcquisitionTask.Kind.REGION_PROFILE,
}


def _ignored_site_block(task, run):
    """A blocked competitor website is a data gap, not a failed run lane.

    PriceGap already excludes venues marked ``pricegap_site_blocked`` from its
    competitor roster. Keep the scorecard aligned with that behavior: the
    subject's own crawl/menu failures still count, but an excluded rival's
    failed crawl does not make the whole run fail.
    """
    return (
        task.kind == AcquisitionTask.Kind.CRAWL
        and task.venue_id
        and task.venue_id != run.subject_id
        and task.venue is not None
        and task.venue.pricegap_site_blocked
        and task.status in {AcquisitionTask.Status.FAILED, AcquisitionTask.Status.BLOCKED}
    )


def _grade(key, label, grade, weight, score, detail, evidence=None):
    return {
        "key": key,
        "label": label,
        "grade": grade,
        "weight": weight,
        "score": score,
        "detail": detail,
        "evidence": evidence or {},
    }


def _threshold_grade(ratio, *, pass_at=1.0, warn_at=0.9):
    if ratio >= pass_at:
        return "pass"
    if ratio >= warn_at:
        return "warn"
    return "fail"


def _menu_snapshot(venue_ids):
    """Return the newest usable menu for each venue, following current_for semantics."""
    menus = {}
    for venue_id in venue_ids:
        owner = ExtractedMenu.objects.filter(
            venue_id=venue_id,
            origin="owner",
            status__in=[ExtractedMenu.Status.COMPLETE, ExtractedMenu.Status.PARTIAL],
        ).order_by("-extracted_at").first()
        if owner:
            menus[venue_id] = owner
            continue
        website = ExtractedMenu.objects.filter(venue_id=venue_id).order_by("-extracted_at").first()
        if website:
            menus[venue_id] = website
    return menus


def score_run(run):
    """Return a JSON-safe scorecard for one :class:`AcquisitionRun`.

    Thresholds are intentionally conservative: a run with any failed core task
    is not safe to treat as a clean dataset, even when most independent tasks
    succeeded.
    """
    if not isinstance(run, AcquisitionRun):
        run = AcquisitionRun.objects.get(pk=run)
    tasks = list(run.tasks.select_related("venue", "region").order_by("created_at", "pk"))
    ignored_site_blocks = [task for task in tasks if _ignored_site_block(task, run)]
    considered = [task for task in tasks if task.kind not in RETIRED_TASK_KINDS and task not in ignored_site_blocks]
    healthy = [task for task in considered if task.status in HEALTHY_TASK_STATUSES]
    active = [task for task in considered if task.status in ACTIVE_TASK_STATUSES]
    unhealthy = [task for task in considered if task.status not in HEALTHY_TASK_STATUSES and task.status not in ACTIVE_TASK_STATUSES]
    core = [task for task in considered if task.kind in CORE_TASK_KINDS]
    core_unhealthy = [task for task in core if task.status not in HEALTHY_TASK_STATUSES]

    checks = []
    if run.status == AcquisitionRun.Status.COMPLETE:
        checks.append(_grade("completion", "Run completed", "pass", 25, 25, "The acquisition run is marked complete."))
    elif run.status == AcquisitionRun.Status.PARTIAL:
        checks.append(_grade("completion", "Run completed", "warn", 25, 12, "The run finished with known gaps; do not treat it as a clean baseline.", {"status": run.status}))
    else:
        checks.append(_grade("completion", "Run completed", "fail", 25, 0, f"The run is {run.status}; it is not ready for analysis.", {"status": run.status}))

    task_ratio = len(healthy) / len(considered) if considered else 0
    task_grade = _threshold_grade(task_ratio, pass_at=1.0, warn_at=0.9)
    task_score = 20 if task_grade == "pass" else 14 if task_grade == "warn" else 0
    checks.append(_grade(
        "task_health", "Task health", task_grade, 20, task_score,
        f"{len(healthy)} of {len(considered)} non-retired tasks are succeeded, cached, or skipped.",
        {"healthy": len(healthy), "considered": len(considered), "failed_or_blocked": len(unhealthy), "active": len(active),
         "retired_ignored": sum(task.kind in RETIRED_TASK_KINDS for task in tasks),
         "site_blocked_competitor_ignored": len(ignored_site_blocks),
         "site_blocked_competitors": [task.venue.name for task in ignored_site_blocks]},
    ))

    if not core:
        checks.append(_grade("core_lanes", "Core lanes", "warn", 20, 10, "No core acquisition lanes were recorded for this run."))
    elif not core_unhealthy:
        checks.append(_grade("core_lanes", "Core lanes", "pass", 20, 20, "Every recorded core lane finished cleanly."))
    elif len(core_unhealthy) == 1:
        checks.append(_grade("core_lanes", "Core lanes", "warn", 20, 10, "One core lane failed or was blocked.",
                             {"issues": [{"kind": t.kind, "status": t.status, "error": t.error[:300]} for t in core_unhealthy]}))
    else:
        checks.append(_grade("core_lanes", "Core lanes", "fail", 20, 0, f"{len(core_unhealthy)} core lanes failed or were blocked.",
                             {"issues": [{"kind": t.kind, "status": t.status, "error": t.error[:300]} for t in core_unhealthy]}))

    menu_tasks = [task for task in considered if task.kind == AcquisitionTask.Kind.MENU and task.venue_id]
    menu_venues = {task.venue_id for task in menu_tasks}
    if not menu_tasks:
        checks.append(_grade("menu_integrity", "Menu integrity", "warn", 20, 10, "No menu tasks were recorded; this check is not applicable to this run."))
        checks.append(_grade("provenance", "Menu source provenance", "warn", 10, 5, "No menu items were recorded; this check is not applicable to this run."))
    else:
        menus = _menu_snapshot(menu_venues)
        usable = 0
        item_rows = []
        for venue_id, menu in menus.items():
            count = menu.items.count()
            if menu.status in (ExtractedMenu.Status.COMPLETE, ExtractedMenu.Status.PARTIAL) and count:
                usable += 1
            item_rows.extend(menu.items.values("source_url", "price_options", "variants", "included_items", "ingredients_explicit", "ingredients_inferred"))
        menu_ratio = usable / len(menu_venues) if menu_venues else 0
        null_field_rows = sum(
            any(row[field] is None for field in ("price_options", "variants", "included_items", "ingredients_explicit", "ingredients_inferred"))
            for row in item_rows
        )
        if null_field_rows:
            menu_grade, menu_score = "fail", 0
            menu_detail = f"{null_field_rows} menu items contain NULL JSON fields that should be arrays."
        else:
            menu_grade = _threshold_grade(menu_ratio, pass_at=1.0, warn_at=0.8)
            menu_score = 20 if menu_grade == "pass" else 12 if menu_grade == "warn" else 0
            menu_detail = f"{usable} of {len(menu_venues)} menu-task venues have a usable extracted menu with items."
        checks.append(_grade("menu_integrity", "Menu integrity", menu_grade, 20, menu_score, menu_detail,
                             {"venues_with_usable_menu": usable, "menu_task_venues": len(menu_venues), "items": len(item_rows), "null_field_rows": null_field_rows}))

        sourced = sum(bool(row["source_url"]) for row in item_rows)
        source_ratio = sourced / len(item_rows) if item_rows else 0
        source_grade = _threshold_grade(source_ratio, pass_at=0.95, warn_at=0.8) if item_rows else "fail"
        source_score = 10 if source_grade == "pass" else 6 if source_grade == "warn" else 0
        checks.append(_grade("provenance", "Menu source provenance", source_grade, 10, source_score,
                             f"{sourced} of {len(item_rows)} menu items retain a source URL.",
                             {"sourced_items": sourced, "items": len(item_rows)}))

    review_tasks = [task for task in considered if task.kind == AcquisitionTask.Kind.REVIEWS and task.venue_id]
    if review_tasks:
        review_venue_ids = {task.venue_id for task in review_tasks}
        text_counts = Counter(
            VenueReview.objects.filter(venue_id__in=review_venue_ids).exclude(text="").values_list("venue_id", flat=True)
        )
        venues_with_text = sum(venue_id in text_counts for venue_id in review_venue_ids)
        review_ratio = venues_with_text / len(review_venue_ids) if review_venue_ids else 0
        review_grade = _threshold_grade(review_ratio, pass_at=1.0, warn_at=0.5)
        review_score = 5 if review_grade == "pass" else 3 if review_grade == "warn" else 0
        checks.append(_grade("review_coverage", "Review text coverage", review_grade, 5, review_score,
                             f"{venues_with_text} of {len(review_venue_ids)} review-task venues have stored review text.",
                             {"venues_with_text": venues_with_text, "review_task_venues": len(review_venue_ids), "text_reviews": sum(text_counts.values())}))

    if run.finished_at and not active:
        checks.append(_grade("closure", "Run closure", "pass", 5, 5, "The run has a finish time and no active acquisition tasks."))
    elif active:
        checks.append(_grade("closure", "Run closure", "fail", 5, 0, f"{len(active)} acquisition tasks are still active."))
    else:
        checks.append(_grade("closure", "Run closure", "fail", 5, 0, "The run has no finish time."))

    applicable_weight = sum(check["weight"] for check in checks)
    earned = sum(check["score"] for check in checks)
    score = round(earned / applicable_weight * 100) if applicable_weight else 0
    failures = [check for check in checks if check["grade"] == "fail"]
    warnings = [check for check in checks if check["grade"] == "warn"]
    overall = "fail" if failures else "warn" if warnings else "pass"
    if failures:
        recommendation = "Hold this run out of owner-facing analysis until the failed checks are repaired or explicitly waived."
    elif warnings:
        recommendation = "Usable with documented gaps; review the warnings before comparing this run with another market."
    else:
        recommendation = "Suitable for owner-facing analysis and comparison."

    return {
        "run": {
            "id": run.pk,
            "subject": run.subject.name,
            "kind": run.kind,
            "status": run.status,
            "started_at": run.started_at.isoformat() if run.started_at else None,
            "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        },
        "overall": {
            "grade": overall,
            "score": score,
            "earned": earned,
            "weight": applicable_weight,
            "passed": len(checks) - len(failures) - len(warnings),
            "warnings": len(warnings),
            "failures": len(failures),
            "recommendation": recommendation,
        },
        "checks": checks,
        "metrics": {
            "tasks": len(tasks),
            "considered_tasks": len(considered),
            "healthy_tasks": len(healthy),
            "active_tasks": len(active),
            "failed_or_blocked_tasks": len(unhealthy),
            "site_blocked_competitor_tasks_ignored": len(ignored_site_blocks),
        },
    }
