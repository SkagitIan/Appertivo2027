from django.conf import settings


class NoIndexNonProductionMiddleware:
    """Keep staging and local hosts out of search engines without changing canonical URLs."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        host = request.get_host().split(":", 1)[0].lower().rstrip(".")
        if host not in settings.PUBLIC_INDEX_HOSTS:
            response["X-Robots-Tag"] = "noindex, nofollow"
        return response
