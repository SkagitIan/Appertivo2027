"""Small database-backed rate limit for forms that cost money or invite abuse. Shared by every web worker."""
from datetime import timedelta
from functools import wraps

from django.http import HttpResponse
from django.utils import timezone

from .models import RateLimitHit


def client_key(request):
    """The signed-in user, else the address the proxy saw (last X-Forwarded-For entry is the one our proxy added)."""
    if getattr(request, "user", None) is not None and request.user.is_authenticated:
        return f"u{request.user.pk}"
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    address = forwarded.split(",")[-1].strip() if forwarded else request.META.get("REMOTE_ADDR", "")
    return f"ip{address}"[:80]


def too_many(request, scope, limit, window_seconds):
    """Record this attempt and say whether the caller is over the limit for the window."""
    key = client_key(request)
    since = timezone.now() - timedelta(seconds=window_seconds)
    if RateLimitHit.objects.filter(scope=scope, key=key, created_at__gte=since).count() >= limit:
        return True
    RateLimitHit.objects.create(scope=scope, key=key)
    return False


def rate_limit(scope, limit, window_seconds, methods=("POST",)):
    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if request.method in methods and too_many(request, scope, limit, window_seconds):
                response = HttpResponse("Too many attempts. Please wait a few minutes and try again.", status=429, content_type="text/plain")
                response["Retry-After"] = str(window_seconds)
                return response
            return view(request, *args, **kwargs)

        return wrapped

    return decorator
