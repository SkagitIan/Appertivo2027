import ipaddress
import socket
import uuid
from datetime import timedelta
from urllib.parse import urljoin, urlparse

import requests
from django.conf import settings
from django.utils import timezone

from apps.competitive_analysis.services.policies import require_provider_permission
from apps.integrations.models import IntegrationRequest


class RestaurantWebsiteResearch:
    """Small, bounded, same-site HTML collector. Never follows redirects."""
    max_pages = 4
    max_bytes = 1_000_000

    def __init__(self, timeout=12):
        self.timeout = timeout

    def _validate_url(self, url):
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Only public HTTPS restaurant websites are supported.")
        if parsed.port not in (None, 443):
            raise ValueError("Only the standard HTTPS port is supported.")
        host = parsed.hostname.lower()
        if host == "localhost" or host.endswith(".local"):
            raise ValueError("Private hosts are not permitted.")
        try:
            addresses = {item[4][0] for item in socket.getaddrinfo(host, None)}
        except OSError as exc:
            raise ValueError("Website host could not be resolved.") from exc
        if not addresses or any(not ipaddress.ip_address(address).is_global for address in addresses):
            raise ValueError("Private or reserved network addresses are not permitted.")
        return parsed

    def collect_menu_pages(self, website_url, *, research_job_id=None):
        policy = require_provider_permission("website", "allow_store_content")
        requests_today = IntegrationRequest.objects.filter(provider="website", operation="menu_discovery", started_at__date=timezone.localdate()).count()
        if research_job_id:
            job_requests = IntegrationRequest.objects.filter(provider="website", operation="menu_discovery", request_metadata__research_job_id=str(research_job_id)).count()
            if job_requests >= settings.RESEARCH_MAX_WEB_RESEARCH_OPERATIONS:
                raise ValueError("Maximum website research requests for this job reached.")
        elif requests_today >= settings.RESEARCH_MAX_WEB_RESEARCH_OPERATIONS:
            raise ValueError("Daily website research request limit reached.")
        origin = self._validate_url(website_url)
        host = origin.hostname.lower()
        request_id = str(uuid.uuid4())
        log = IntegrationRequest.objects.create(provider="website", operation="menu_discovery", request_id=request_id, request_metadata={"host": host, "page_limit": self.max_pages, "research_job_id": str(research_job_id) if research_job_id else ""})
        urls = [website_url]
        pages = []
        try:
            while urls and len(pages) < self.max_pages:
                url = urls.pop(0)
                with requests.get(url, timeout=self.timeout, allow_redirects=False, stream=True, headers={"User-Agent": "AppertivoResearchBot/1.0"}) as response:
                    if response.status_code >= 300:
                        continue
                    content_type = response.headers.get("Content-Type", "").split(";", 1)[0].lower()
                    if content_type != "text/html":
                        continue
                    chunks = []
                    byte_count = 0
                    for chunk in response.iter_content(8192):
                        byte_count += len(chunk)
                        if byte_count > self.max_bytes:
                            break
                        chunks.append(chunk)
                    text = b"".join(chunks).decode(response.encoding or "utf-8", errors="replace")
                pages.append((url, text, content_type))
                for link in self._links(text):
                    absolute = urljoin(url, link)
                    parsed = urlparse(absolute)
                    if parsed.hostname and parsed.hostname.lower() == host and any(word in (parsed.path + " " + parsed.query).lower() for word in ("menu", "food", "order")) and absolute not in urls and absolute not in [page[0] for page in pages]:
                        urls.append(absolute)
            log.status = "succeeded"
            log.response_metadata = {"page_count": len(pages)}
            log.cache_expires_at = timezone.now() + timedelta(days=policy.retention_days) if policy.retention_days else None
            return pages
        except Exception as exc:
            log.status = "failed"
            log.error_message = str(exc)[:2000]
            raise
        finally:
            log.completed_at = timezone.now()
            log.save()

    def discover_public_sources(self, website_url, *, research_job_id=None):
        """Inspect one public homepage and classify linked menu/order/reservation/social sources."""
        policy = require_provider_permission("website", "allow_store_content")
        requests_today = IntegrationRequest.objects.filter(provider="website", operation="source_discovery", started_at__date=timezone.localdate()).count()
        if research_job_id:
            job_requests = IntegrationRequest.objects.filter(provider="website", operation="source_discovery", request_metadata__research_job_id=str(research_job_id)).count()
            if job_requests >= settings.RESEARCH_MAX_WEB_RESEARCH_OPERATIONS:
                raise ValueError("Maximum website source-discovery requests for this job reached.")
        elif requests_today >= settings.RESEARCH_MAX_WEB_RESEARCH_OPERATIONS:
            raise ValueError("Daily website source-discovery request limit reached.")
        origin = self._validate_url(website_url)
        host = origin.hostname.lower()
        request_id = str(uuid.uuid4())
        log = IntegrationRequest.objects.create(
            provider="website", operation="source_discovery", request_id=request_id,
            request_metadata={"host": host, "research_job_id": str(research_job_id) if research_job_id else ""},
        )
        try:
            with requests.get(website_url, timeout=self.timeout, allow_redirects=False, stream=True, headers={"User-Agent": "AppertivoResearchBot/1.0"}) as response:
                if response.status_code >= 300:
                    raise ValueError(f"Homepage returned HTTP {response.status_code}.")
                content_type = response.headers.get("Content-Type", "").split(";", 1)[0].lower()
                if content_type != "text/html":
                    raise ValueError("Homepage did not return HTML.")
                chunks, byte_count = [], 0
                for chunk in response.iter_content(8192):
                    byte_count += len(chunk)
                    if byte_count > self.max_bytes:
                        break
                    chunks.append(chunk)
                html = b"".join(chunks).decode(response.encoding or "utf-8", errors="replace")
            parser = self._link_details(html)
            discovered = [(website_url, "official_website", "")]
            for href, anchor_text in parser:
                absolute = urljoin(website_url, href)
                parsed = urlparse(absolute)
                if parsed.scheme != "https" or not parsed.hostname:
                    continue
                if parsed.hostname.lower() != host and parsed.hostname.lower() not in {"facebook.com", "www.facebook.com", "instagram.com", "www.instagram.com", "tiktok.com", "www.tiktok.com", "youtube.com", "www.youtube.com", "x.com", "www.x.com"}:
                    continue
                source_type = self._classify_link(absolute, anchor_text)
                if (absolute, source_type, anchor_text) not in discovered:
                    discovered.append((absolute, source_type, anchor_text))
            log.status = "succeeded"
            log.response_metadata = {"source_count": len(discovered)}
            log.cache_expires_at = timezone.now() + timedelta(days=policy.retention_days) if policy.retention_days else None
            log.retention_expires_at = timezone.now() + timedelta(days=policy.retention_days) if policy.retention_days else None
            return discovered
        except Exception as exc:
            log.status = "failed"
            log.error_message = str(exc)[:2000]
            raise
        finally:
            log.completed_at = timezone.now()
            log.save()

    def _links(self, html):
        from html.parser import HTMLParser

        class LinkParser(HTMLParser):
            def __init__(self):
                super().__init__()
                self.items = []
            def handle_starttag(self, tag, attrs):
                if tag.lower() == "a":
                    href = dict(attrs).get("href")
                    if href:
                        self.items.append(href)
        parser = LinkParser()
        parser.feed(html)
        return parser.items

    def _link_details(self, html):
        from html.parser import HTMLParser

        class LinkParser(HTMLParser):
            def __init__(self):
                super().__init__()
                self.items = []
                self.href = ""
                self.text = []
            def handle_starttag(self, tag, attrs):
                if tag.lower() == "a":
                    self.href = dict(attrs).get("href", "")
                    self.text = []
            def handle_data(self, data):
                if self.href:
                    self.text.append(" ".join(data.split()))
            def handle_endtag(self, tag):
                if tag.lower() == "a" and self.href:
                    self.items.append((self.href, " ".join(self.text)))
                    self.href, self.text = "", []
        parser = LinkParser()
        parser.feed(html)
        return parser.items

    def _classify_link(self, url, anchor_text):
        from apps.competitive_analysis.services.sources import classify_source

        return classify_source(url, anchor_text)
