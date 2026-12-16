import hashlib
import hmac
import json

from django.conf import settings
from django.core.exceptions import RequestDataTooBig
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .models import Repair
from .services.repairs import report


@csrf_exempt
@require_POST
def sentry_repair(request):
    if not all((settings.REPAIR_SECRET, settings.REPAIR_PROJECT, settings.REPAIR_ORG)):
        return HttpResponse(status=404)
    try:
        body = request.body
    except RequestDataTooBig:
        return HttpResponse(status=413)
    signature = hmac.new(settings.REPAIR_SECRET.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(
        signature.encode(), request.headers.get("Sentry-Hook-Signature", "").encode()
    ):
        return HttpResponse(status=403)
    if request.headers.get("Sentry-Hook-Resource") != "event_alert":
        return HttpResponse(status=204)
    try:
        fields = report(json.loads(body))
    except (AttributeError, KeyError, ValueError, TypeError, RecursionError):
        return HttpResponse(status=400)
    if not fields:
        return HttpResponse(status=204)
    summary = fields.pop("report")
    Repair.objects.get_or_create(**fields, defaults={"report": summary})
    return HttpResponse(status=202)
