"""Django email backend that sends through Cloudflare Email Service's REST API (HTTPS, no SMTP port needed).

Uses CLOUDFLARE_API_KEY (an API token with the "Email Sending: Edit" permission). The account id comes from
CLOUDFLARE_ACCOUNT_ID, or is looked up once when the token can see exactly one account.
"""
import logging
from email.utils import parseaddr

import requests
from django.conf import settings
from django.core.mail.backends.base import BaseEmailBackend

logger = logging.getLogger(__name__)
API = "https://api.cloudflare.com/client/v4"
_account_id_cache = {}


class CloudflareEmailError(Exception):
    pass


def _headers():
    """An API token goes in a Bearer header. The legacy Global API Key is not a token: Cloudflare wants it with the
    account email in X-Auth-Email / X-Auth-Key, so it is used that way when CLOUDFLARE_AUTH_EMAIL is set."""
    if settings.CLOUDFLARE_AUTH_EMAIL:
        return {"X-Auth-Email": settings.CLOUDFLARE_AUTH_EMAIL, "X-Auth-Key": settings.CLOUDFLARE_API_KEY, "Content-Type": "application/json"}
    return {"Authorization": f"Bearer {settings.CLOUDFLARE_API_KEY}", "Content-Type": "application/json"}


def account_id():
    if settings.CLOUDFLARE_ACCOUNT_ID:
        return settings.CLOUDFLARE_ACCOUNT_ID
    if "id" not in _account_id_cache:
        response = requests.get(f"{API}/accounts", headers=_headers(), timeout=settings.EMAIL_TIMEOUT)
        accounts = (response.json().get("result") or []) if response.ok else []
        if len(accounts) != 1:
            raise CloudflareEmailError(f"Set CLOUDFLARE_ACCOUNT_ID: the token sees {len(accounts)} accounts (HTTP {response.status_code}).")
        _account_id_cache["id"] = accounts[0]["id"]
    return _account_id_cache["id"]


def _address(value):
    name, address = parseaddr(value)
    return {"address": address, "name": name} if name else address


def build_payload(message):
    payload = {"from": _address(message.from_email), "to": [_address(a) for a in message.to], "subject": message.subject}
    if message.body:
        payload["text"] = message.body
    for content, mimetype in getattr(message, "alternatives", []):
        if mimetype == "text/html":
            payload["html"] = content
    if message.cc:
        payload["cc"] = [_address(a) for a in message.cc]
    if message.bcc:
        payload["bcc"] = [_address(a) for a in message.bcc]
    if message.reply_to:
        payload["reply_to"] = _address(message.reply_to[0])
    return payload


class EmailBackend(BaseEmailBackend):
    def send_messages(self, email_messages):
        sent = 0
        for message in email_messages:
            try:
                self._send(message)
                sent += 1
            except Exception:
                if not self.fail_silently:
                    raise
        return sent

    def _send(self, message):
        url = f"{API}/accounts/{account_id()}/email/sending/send"
        response = requests.post(url, json=build_payload(message), headers=_headers(), timeout=settings.EMAIL_TIMEOUT)
        if not response.ok:
            detail = f"Cloudflare Email returned HTTP {response.status_code}: {response.text[:300]}"
            if response.status_code in (401, 403):
                detail += " | " + self._diagnose()
            raise CloudflareEmailError(detail)

    def _diagnose(self):
        """Say which checks the token passes (status codes only, never the token) so a 401 can be traced."""
        parts = []
        try:
            accounts = requests.get(f"{API}/accounts", headers=_headers(), timeout=settings.EMAIL_TIMEOUT)
            parts.append(f"list accounts HTTP {accounts.status_code}")
            result = (accounts.json().get("result") or []) if accounts.ok else []
            parts.append(f"{len(result)} account(s) visible; sending to account id from {'CLOUDFLARE_ACCOUNT_ID' if settings.CLOUDFLARE_ACCOUNT_ID else 'lookup'}")
            if result:
                verify = requests.get(f"{API}/accounts/{result[0]['id']}/tokens/verify", headers=_headers(), timeout=settings.EMAIL_TIMEOUT)
                status = (verify.json().get("result") or {}).get("status") if verify.ok else None
                parts.append(f"account token verify HTTP {verify.status_code} status={status}")
        except Exception as error:
            parts.append(f"diagnosis failed: {type(error).__name__}")
        return "; ".join(parts)
