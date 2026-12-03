import json
from uuid import uuid4
from django.http import JsonResponse
from django.views.decorators.http import require_POST
from .models import ActivityEvent

@require_POST
def track_event(request):
    try:
        payload = json.loads(request.body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    event_type = payload.get("event_type", "")
    allowed = {"cta_click", "navigation_click", "feature_interest"}
    if event_type not in allowed:
        return JsonResponse({"error": "Unsupported event"}, status=400)
    event = ActivityEvent.objects.create(
        event_type=event_type,
        user=request.user if request.user.is_authenticated else None,
        request_id=request.headers.get("X-Request-ID", str(uuid4()))[:80],
        metadata={"element": str(payload.get("element", ""))[:80]},
    )
    return JsonResponse({"ok": True, "id": event.pk})
