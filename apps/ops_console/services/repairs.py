import re
from datetime import timedelta

import requests
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.urls import Resolver404, resolve
from django.utils import timezone

from ..models import Repair

RULES = {"codex-new", "codex-regressed"}


def report(payload):
    if payload.get("action") != "triggered":
        return
    data = payload["data"]
    event = data["event"]
    names = data.get("triggered_rule_names", [])
    if data.get("triggered_rule") not in RULES and not RULES.intersection(names):
        return
    if str(event["project"]) != settings.REPAIR_PROJECT or event["level"] not in ("error", "fatal"):
        return
    tags = dict(event.get("tags") or [])
    if (event.get("environment") or tags.get("environment")) != "production":
        return
    issue = str(event["issue_id"])
    release = event.get("release") or tags.get("release")
    if isinstance(release, dict):
        release = release.get("version")
    if not re.fullmatch("[0-9]{1,24}", issue) or not re.fullmatch("[a-f0-9]{40}", release or ""):
        return

    # Never forward the message, raw path, frame locals or exception value.
    route = "unknown"
    path = event.get("transaction") or tags.get("transaction", "")
    if path.startswith("/") and len(path) < 500:
        try:
            route = resolve(path).view_name
        except Resolver404:
            pass
    if route == "sentry-repair":
        return
    kind = (event.get("metadata") or {}).get("type", "")
    if not re.fullmatch(r"[A-Z][a-zA-Z]{0,60}(Error|Exception|Failure)", kind):
        kind = "Unhandled event"
    location = "unknown"
    values = (event.get("exception") or {}).get("values") or []
    for exception in reversed(values):
        frames = (exception.get("stacktrace") or {}).get("frames") or []
        for frame in reversed(frames):
            filename = frame.get("filename") or ""
            line = frame.get("lineno")
            if re.fullmatch(r"(apps|config)/[a-z_0-9/]{1,150}\.py", filename) and type(line) is int:
                location = f"{filename}:{line}"
                break
        if location != "unknown":
            break
    return {
        "issue": issue,
        "release": release,
        "report": (
            f"https://sentry.io/organizations/{settings.REPAIR_ORG}/issues/{issue}/\n"
            f"Production {event['level']} | {kind}\nRelease {release}\n"
            f"View {route}\nSource {location}"
        ),
    }


def publish():
    # Commit the lease before I/O. A crashed worker leaves a recoverable row.
    now = timezone.now()
    with transaction.atomic():
        item = (
            Repair.objects.select_for_update(skip_locked=True)
            .filter(Q(retry_at=None) | Q(retry_at__lte=now), github_number=None, attempts__lt=6)
            .order_by("created")
            .first()
        )
        if not item:
            return
        item.attempts += 1
        item.retry_at = now + timedelta(minutes=2**item.attempts)
        item.save()
    url = f"https://api.github.com/repos/{settings.REPAIR_QUEUE}/issues"
    headers = {"Authorization": f"Bearer {settings.REPAIR_TOKEN}"}
    repository = requests.get(url.removesuffix("/issues"), headers=headers, timeout=10)
    repository.raise_for_status()
    if repository.json()["private"] is not True:
        raise ValueError("Repair queue must be private")
    title = f"Sentry {item.issue} / {item.release}"
    if item.attempts > 1:
        # A timeout may have occurred after GitHub accepted the POST.
        params = {
            "state": "all",
            "since": (item.created - timedelta(minutes=5)).isoformat(),
            "per_page": 100,
        }
        while True:
            response = requests.get(url, headers=headers, params=params, timeout=10)
            response.raise_for_status()
            for candidate in response.json():
                if candidate["title"] == title and candidate["body"] == item.report:
                    return Repair.objects.filter(pk=item.pk).update(
                        github_number=candidate["number"]
                    )
            if "next" not in response.links:
                break
            params["page"] = params.get("page", 1) + 1
    response = requests.post(
        url,
        headers=headers,
        timeout=10,
        json={
            "title": title,
            "body": item.report,
            "labels": ["codex-fix"],
        },
    )
    response.raise_for_status()
    Repair.objects.filter(pk=item.pk).update(github_number=response.json()["number"])
