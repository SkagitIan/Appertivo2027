"""Transactional email. Plain-text plus a simple HTML version; failures never break the request."""
import logging

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string

logger = logging.getLogger(__name__)


def send_templated_email(to_email, subject, template, context=None, headers=None):
    """Render emails/<template>.txt and .html and send. Returns True when handed to the mail backend."""
    context = {"site_url": settings.SITE_URL, "site_name": settings.SITE_NAME, **(context or {})}
    text_body = render_to_string(f"emails/{template}.txt", context)
    html_body = render_to_string(f"emails/{template}.html", context)
    message = EmailMultiAlternatives(subject, text_body, settings.DEFAULT_FROM_EMAIL, [to_email], headers=headers)
    message.attach_alternative(html_body, "text/html")
    try:
        message.send()
    except Exception as error:  # a mail outage must not block signup or a page load
        from apps.activity.errors import report_error

        report_error(error, "email.send", template=template)
        return False
    return True


def send_welcome_email(user):
    if not user.email:
        return False
    name = (user.display_name or "").split(" ")[0]
    return send_templated_email(
        user.email, "Welcome to Appertivo", "welcome",
        {"first_name": name, "app_url": f"{settings.SITE_URL}/app/"},
    )
