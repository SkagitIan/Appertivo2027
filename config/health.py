from django.db import connection
from django.http import JsonResponse
from django.views.decorators.cache import never_cache


@never_cache
def healthz(request):
    """For uptime monitors: 200 when the web process can reach the database, 503 otherwise. Reveals nothing else."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except Exception:
        return JsonResponse({"ok": False}, status=503)
    return JsonResponse({"ok": True})


def sentry_debug(request):
    """Staff only: raises on purpose so the error tracker can be checked end to end. 404 for everyone else."""
    from django.http import Http404

    if not (request.user.is_authenticated and request.user.is_staff):
        raise Http404
    1 / 0
