from django.conf import settings


def site(request):
    """Absolute URLs for canonical and social tags. Built from SITE_URL, never from the Host header."""
    return {
        "SITE_URL": settings.SITE_URL,
        "SITE_NAME": settings.SITE_NAME,
        "contact_email": settings.CONTACT_EMAIL,
        "canonical_url": f"{settings.SITE_URL}{request.path}",
        "default_og_image": f"{settings.SITE_URL}/static/site/img/hero-owner.jpg",
    }
