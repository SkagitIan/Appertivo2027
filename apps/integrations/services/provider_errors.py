"""Shared error classification and request logging for provider adapters."""
import json
import uuid
from decimal import Decimal, InvalidOperation

import requests
from django.utils import timezone

from apps.integrations.models import IntegrationRequest

# Phrases providers use when an account is out of money or quota. These stop work instead of retrying.
BLOCKING_PHRASES = (
    "insufficient_quota", "credit_balance_exhausted", "no credits remaining", "you have no credits",
    "insufficient credits", "payment required", "billing_hard_limit",
)


class ProviderError(RuntimeError):
    """A provider call failed. `retryable` means try again later; `blocking` means stop and tell a person."""

    def __init__(self, message, *, provider, status_code=None, retryable=False, blocking=False, retry_after=None):
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code
        self.retryable = retryable
        self.blocking = blocking
        self.retry_after = retry_after


def bounded_text(value, limit=1000):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text[:limit]


def _retry_after_seconds(response):
    value = response.headers.get("Retry-After") if response is not None else None
    if not value:
        return None
    try:
        return max(1, int(float(value)))
    except ValueError:
        return None


def error_from_response(provider, response, operation=""):
    """Classify an HTTP error response without logging any credential."""
    status = response.status_code
    try:
        body = bounded_text(response.json(), 800)
    except ValueError:
        body = bounded_text(response.text or "", 800)
    lowered = body.lower()
    blocking = status in {401, 402, 403} or any(phrase in lowered for phrase in BLOCKING_PHRASES)
    retry_later = "too many requests" in lowered or "try again later" in lowered  # Outscraper sends its rate limit as a 400
    retryable = not blocking and (status in {408, 409, 425, 429} or status >= 500 or retry_later)
    label = f"{provider} {operation}".strip()
    return ProviderError(
        f"{label} failed ({status}): {body}", provider=provider, status_code=status,
        retryable=retryable, blocking=blocking, retry_after=_retry_after_seconds(response),
    )


def error_from_exception(provider, exc, operation=""):
    if isinstance(exc, ProviderError):
        return exc
    label = f"{provider} {operation}".strip()
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        return error_from_response(provider, exc.response, operation)
    if isinstance(exc, (requests.Timeout, requests.ConnectionError)):
        return ProviderError(f"{label} network error: {bounded_text(str(exc), 300)}", provider=provider, retryable=True)
    return ProviderError(f"{label} failed: {bounded_text(str(exc), 300)}", provider=provider)


def configured_cost(value):
    """Return a Decimal rate from configuration, or None when pricing is not configured."""
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError):
        return None


def start_log(provider, operation, request_metadata, *, estimated_cost=None, fields=None, cache_key=""):
    return IntegrationRequest.objects.create(
        provider=provider, operation=operation, request_id=str(uuid.uuid4()), cache_key=cache_key,
        fields_requested=fields or [], request_metadata=request_metadata, estimated_cost_usd=estimated_cost,
    )


def finish_log(log, status, *, response_metadata=None, raw=None, error=None, estimated_cost=None):
    log.status = status
    if response_metadata is not None:
        log.response_metadata = response_metadata
    if raw is not None:
        log.raw_response = raw
    if error is not None:
        log.error_message = bounded_text(str(error), 2000)
    if estimated_cost is not None:
        log.estimated_cost_usd = estimated_cost
    log.completed_at = timezone.now()
    log.save()
    return log
