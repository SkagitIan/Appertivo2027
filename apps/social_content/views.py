from django.conf import settings
from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.staff_console.access import staff_only

from .models import SocialContent
from .services import PLATFORMS, create_request, remaining_today, start


def _platforms(record):
    return [{
        "key": key,
        "label": label,
        "limit": limit,
        **(record.channels.get(key) or {}),
    } for key, label, limit in PLATFORMS]


@staff_only
def home(request):
    records = list(SocialContent.objects.select_related("created_by").defer("image")[:12])
    return render(request, "staff/social_content.html", {
        "nav": "social",
        "records": [{"record": record, "platforms": _platforms(record)} for record in records],
        "working": bool(records and records[0].status in (SocialContent.Status.PENDING, SocialContent.Status.RUNNING)),
        "image_working": bool(records and records[0].image_status in ("pending", "generating")),
        "remaining": remaining_today(),
        "max_per_day": settings.SOCIAL_CONTENT["MAX_PER_DAY"],
        "site_url": settings.SITE_URL,
    })


@staff_only
@require_POST
def generate(request):
    try:
        record = create_request(
            brief=request.POST.get("brief"),
            audience=request.POST.get("audience"),
            tone=request.POST.get("tone"),
            call_to_action=request.POST.get("call_to_action"),
            destination_url=request.POST.get("destination_url"),
            user=request.user,
        )
    except ValueError as error:
        messages.error(request, str(error))
        return redirect("social-content-home")
    start(record)
    messages.success(request, "Your three-platform pack is queued. Refresh in a moment for the copy and image.")
    return redirect("social-content-home")


@staff_only
def image(request, pk):
    record = get_object_or_404(SocialContent, pk=pk, image_status="ready")
    if not record.image:
        raise Http404
    response = HttpResponse(bytes(record.image), content_type=record.image_content_type or "image/jpeg")
    response["Cache-Control"] = "private, max-age=86400"
    if request.GET.get("download") == "1":
        response["Content-Disposition"] = f'attachment; filename="appertivo-social-{pk}.jpg"'
    return response
