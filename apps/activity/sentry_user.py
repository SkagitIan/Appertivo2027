"""Tag Sentry events with the signed-in user's id only (no email, name or IP)."""


class SentryUserMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            try:
                import sentry_sdk

                sentry_sdk.set_user({"id": str(user.pk)})
            except Exception:
                pass
        return self.get_response(request)
