import json

from django.conf import settings
from django.contrib.admin.views.decorators import staff_member_required
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from apps.integrations.services.firecrawl import verify_webhook_signature
from apps.market_data.models import AcquisitionRun, AcquisitionTask
from apps.market_data.services import dispatch
from apps.market_data.services.report import run_data, run_report
from apps.market_data.services.runner import run_summary


@csrf_exempt  # Firecrawl cannot send a CSRF token; the HMAC signature authenticates the request instead.
@require_POST
def firecrawl_webhook(request):
    """Wake the crawl task when Firecrawl reports completion. Unsigned or unverifiable requests are refused."""
    if not verify_webhook_signature(request.body, request.headers.get("X-Firecrawl-Signature", ""), settings.FIRECRAWL_WEBHOOK_SECRET):
        return HttpResponseForbidden("Invalid signature.")
    try:
        payload = json.loads(request.body or b"{}")
    except ValueError:
        return HttpResponse(status=400)
    event = str(payload.get("type", ""))
    job_id = str(payload.get("id", ""))[:200]
    if job_id and event in {"crawl.completed", "crawl.failed"}:
        for task in AcquisitionTask.objects.filter(kind=AcquisitionTask.Kind.CRAWL, remote_job_id=job_id).exclude(status__in=list(AcquisitionTask.TERMINAL)):
            dispatch.enqueue(task, 0)
    return HttpResponse(status=204)


@staff_member_required
@require_GET
def run_status(request, run_id):
    run = get_object_or_404(AcquisitionRun.objects.select_related("subject"), pk=run_id)
    return JsonResponse(run_summary(run))


@staff_member_required
@require_GET
def run_report_view(request, run_id):
    run = get_object_or_404(AcquisitionRun.objects.select_related("subject", "competitor_set"), pk=run_id)
    return JsonResponse(run_report(run))


@staff_member_required
@require_GET
def run_data_view(request, run_id):
    run = get_object_or_404(AcquisitionRun.objects.select_related("subject"), pk=run_id)
    return JsonResponse(run_data(run))
