"""Staff review queue: see each draft, edit it, send it or schedule a batch. Staff only (404 for everyone else)."""
from urllib.parse import urlencode

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.market_data.models import ExtractedMenu
from apps.staff_console.access import staff_only

from . import build, send, sweep
from .models import DoNotContact, Prospect

TABS = [("review", "To review", [Prospect.Status.DRAFT]), ("scheduled", "Scheduled", [Prospect.Status.APPROVED]), ("sent", "Sent", [Prospect.Status.SENT, Prospect.Status.SIGNED_UP]),
        ("other", "Skipped and blocked", [Prospect.Status.SKIPPED, Prospect.Status.NO_HOOK, Prospect.Status.DNC])]


@staff_only
def home(request):
    tab = request.GET.get("tab", "review")
    statuses = next((s for key, _, s in TABS if key == tab), TABS[0][2])
    rows = Prospect.objects.filter(status__in=statuses).select_related("venue").order_by("-built_at", "-id")[:300]
    counts = {key: Prospect.objects.filter(status__in=s).count() for key, _, s in TABS}
    from django.conf import settings

    return render(request, "staff/prospects.html", {
        "nav": "prospects", "tab": tab, "tabs": [(k, label, counts[k]) for k, label, _ in TABS], "rows": rows, "waiting": len(sweep.candidates()),
        "address_set": bool(settings.PROSPECTS["POSTAL_ADDRESS"].strip()), "per_day": settings.PROSPECTS["MAX_PER_DAY"], "sent_today": send.sent_today(),
        "visited": Prospect.objects.filter(visits__gt=0).count(), "signed_up": Prospect.objects.filter(signed_up_at__isnull=False).count()})


@staff_only
@require_POST
def bulk(request):
    ids = [int(i) for i in request.POST.getlist("ids") if i.isdigit()]
    action = request.POST.get("action", "")
    chosen = list(Prospect.objects.filter(pk__in=ids).select_related("venue").order_by("-built_at"))
    if action == "draft_more":
        from .tasks import backfill

        backfill.defer(limit=200)
        messages.success(request, "Drafting the restaurants we haven't done yet. Refresh in a minute.")
    elif not chosen:
        messages.error(request, "Tick at least one restaurant first.")
    elif action == "schedule":
        try:
            per_day = int(request.POST.get("per_day", "20"))
        except ValueError:
            per_day = 20
        done, skipped = send.schedule([p for p in chosen if p.status == Prospect.Status.DRAFT], per_day)
        messages.success(request, f"Scheduled {done}, {per_day} a day." + (f" Skipped {len(skipped)}: " + "; ".join(f"{p.venue.name} ({why})" for p, why in skipped[:5]) if skipped else ""))
    elif action == "skip":
        Prospect.objects.filter(pk__in=[p.pk for p in chosen], status__in=[Prospect.Status.DRAFT, Prospect.Status.APPROVED]).update(status=Prospect.Status.SKIPPED, scheduled_for=None)
        messages.success(request, f"Skipped {len(chosen)}.")
    elif action == "rebuild":
        for p in chosen:
            if p.status in (Prospect.Status.DRAFT, Prospect.Status.NO_HOOK, Prospect.Status.SKIPPED):
                p.status = Prospect.Status.DRAFT
                p.save(update_fields=["status"])
                build.build(p.venue)
        messages.success(request, f"Rebuilt {len(chosen)} from the latest menus.")
    return redirect(request.META.get("HTTP_REFERER") or "prospects-home")


def _gmail_link(prospect):
    return "https://mail.google.com/mail/?" + urlencode({"view": "cm", "fs": "1", "to": prospect.email, "su": prospect.subject, "body": send.full_text(prospect)})


@staff_only
def detail(request, pk):
    prospect = get_object_or_404(Prospect.objects.select_related("venue"), pk=pk)
    candidates = prospect.findings.get("dishes", [])
    current = ExtractedMenu.current_for(prospect.venue, usable_only=True)
    return render(request, "staff/prospect.html", {
        "nav": "prospects", "p": prospect, "candidates": candidates, "text": send.full_text(prospect), "gmail": _gmail_link(prospect) if prospect.email else "",
        "preview_url": build.public_url(prospect), "problem": send.problem(prospect), "menu_changed": bool(current and current.pk != prospect.menu_id),
        "blocked": send.blocked(prospect.email), "sent_today": send.sent_today(), "editable": prospect.status in (Prospect.Status.DRAFT, Prospect.Status.APPROVED, Prospect.Status.SKIPPED, Prospect.Status.NO_HOOK)})


@staff_only
@require_POST
def act(request, pk):
    prospect = get_object_or_404(Prospect.objects.select_related("venue"), pk=pk)
    action = request.POST.get("action", "")
    post = request.POST
    if action in ("save_text", "test", "send_now", "approve", "mark_sent"):
        prospect.subject = post.get("subject", prospect.subject)[:200]
        prospect.body = post.get("body", prospect.body)
        prospect.email = post.get("email", prospect.email).strip().lower()[:254]
        if prospect.email and not prospect.email_source:
            prospect.email_source = "added by staff"
        prospect.save()
    if action == "save_text":
        messages.success(request, "Saved.")
    elif action == "save_dishes":
        names = [r["name"] for r in prospect.findings.get("dishes", []) if r["name"] in post.getlist("dish")]
        prospect.selected = names
        prospect.hook = post.get("hook") if post.get("hook") in names else (names[0] if names else "")
        prospect.subject, prospect.body = build.compose(prospect)
        prospect.save()
        messages.success(request, "Saved the dishes and rewrote the email from them.")
    elif action == "test":
        why = send.send_test(prospect, request.user.email) if request.user.email else "Your staff account has no email address."
        messages.success(request, f"Test sent to {request.user.email}.") if not why else messages.error(request, why)
    elif action == "send_now":
        why = send.send_now(prospect)
        messages.success(request, f"Sent to {prospect.email}.") if not why else messages.error(request, why)
    elif action == "approve":
        done, skipped = send.schedule([prospect], 1)
        messages.success(request, f"Approved. It goes out {timezone.localtime(prospect.scheduled_for):%a %b %d, %I:%M %p}.") if done else messages.error(request, skipped[0][1])
    elif action == "mark_sent":
        prospect.status, prospect.sent_at, prospect.sent_how, prospect.scheduled_for = Prospect.Status.SENT, timezone.now(), "manual", None
        prospect.save()
        messages.success(request, "Marked as sent. The preview page is now live.")
    elif action == "unschedule":
        prospect.status, prospect.scheduled_for = Prospect.Status.DRAFT, None
        prospect.save(update_fields=["status", "scheduled_for", "updated_at"])
    elif action == "skip":
        prospect.status, prospect.scheduled_for = Prospect.Status.SKIPPED, None
        prospect.save(update_fields=["status", "scheduled_for", "updated_at"])
    elif action == "restore":
        prospect.status = Prospect.Status.DRAFT
        prospect.save(update_fields=["status", "updated_at"])
    elif action == "dnc":
        send.block(prospect)
        messages.success(request, "Blocked. That address will never be emailed.")
    elif action == "rebuild":
        if prospect.status in (Prospect.Status.DRAFT, Prospect.Status.NO_HOOK, Prospect.Status.SKIPPED):
            prospect.status = Prospect.Status.DRAFT
            prospect.save(update_fields=["status"])
            build.build(prospect.venue)
            messages.success(request, "Rebuilt from the latest menus. Your edits to the text were replaced.")
    return redirect("prospects-detail", pk=pk)
