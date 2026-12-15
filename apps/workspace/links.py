"""Track Links: create short links, count visits, redirect. Owner pages are organization-scoped."""
import re
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib import messages
from django.db.models import Count, Q
from django.http import Http404, HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.crypto import get_random_string
from django.views.decorators.http import require_POST
from django import forms

from .access import owner_app
from .models import LinkClick, TrackedLink
from .navigation import nav_context
from .services import primary_restaurant

MAX_ACTIVE_LINKS = 100
CODE_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no look-alike characters
SOURCE_PATTERN = re.compile(r"^[a-z0-9_-]{1,40}$")


class LinkForm(forms.Form):
    name = forms.CharField(max_length=120, label="Name", widget=forms.TextInput(attrs={"placeholder": "Spring flyer"}))
    destination_url = forms.URLField(max_length=2000, label="Where should it go?", assume_scheme="https", widget=forms.TextInput(attrs={"placeholder": "https://yourrestaurant.com/menu"}))

    def clean_destination_url(self):
        url = self.cleaned_data["destination_url"]
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https"):
            raise forms.ValidationError("Use a web address starting with http:// or https://.")
        if parts.hostname == urlsplit(settings.SITE_URL).hostname:
            raise forms.ValidationError("Link to your own page, not an Appertivo address.")
        return url


def short_url(link):
    return f"{settings.SITE_URL}/l/{link.code}/"


SOURCE_PRESETS = [("flyer", "Flyer"), ("receipt", "Receipt"), ("table-card", "Table card"), ("instagram", "Instagram"), ("email", "Email"), ("window-sign", "Window sign")]


def qr_svg(url, *, scale=4):
    """A QR code for the link as an SVG string (pure Python, nothing sent anywhere)."""
    import io

    import segno

    buffer = io.BytesIO()
    segno.make(url, error="m").save(buffer, kind="svg", scale=scale, border=2, xmldecl=False, svgns=True, dark="#111416")
    return buffer.getvalue().decode()


def daily_counts(link, days=14):
    """Visits per day for the last `days` days, oldest first, zeros included."""
    from collections import Counter

    today = timezone.localdate()
    start = today - timezone.timedelta(days=days - 1)
    counts = Counter(timezone.localtime(c).date() for c in link.clicks.filter(clicked_at__date__gte=start - timezone.timedelta(days=1)).values_list("clicked_at", flat=True))
    series = [(start + timezone.timedelta(days=i)) for i in range(days)]
    top = max([counts.get(d, 0) for d in series] + [1])
    return [{"day": d, "n": counts.get(d, 0), "pct": round(100 * counts.get(d, 0) / top)} for d in series]


def _new_code():
    while True:
        code = get_random_string(7, CODE_ALPHABET)
        if not TrackedLink.objects.filter(code=code).exists():
            return code


def _owner_links(request):
    restaurant = primary_restaurant(request.user)
    if restaurant is None:
        return None, TrackedLink.objects.none()
    return restaurant.organization, TrackedLink.objects.filter(organization=restaurant.organization)


def _context(request, **extra):
    restaurant = primary_restaurant(request.user)
    name = restaurant.name if restaurant else ""
    return {"restaurant_name": name or "Your restaurant", "avatar_initial": (name or request.user.get_username() or "A")[:1].upper(),
            **nav_context("links", request.user), **extra}


@owner_app
def links_page(request):
    organization, links = _owner_links(request)
    form = LinkForm(request.POST or None)
    if request.method == "POST":
        if organization is None:
            messages.error(request, "Finish setting up your restaurant first.")
            return redirect("app-links")
        if links.filter(is_active=True).count() >= MAX_ACTIVE_LINKS:
            form.add_error(None, f"You can have up to {MAX_ACTIVE_LINKS} active links. Turn one off first.")
        elif form.is_valid():
            TrackedLink.objects.create(organization=organization, created_by=request.user, code=_new_code(),
                                       name=form.cleaned_data["name"].strip(), destination_url=form.cleaned_data["destination_url"])
            messages.success(request, "Link created.")
            return redirect("app-links")
    rows = list(links.annotate(total=Count("clicks"), last_7=Count("clicks", filter=Q(clicks__clicked_at__gte=timezone.now() - timezone.timedelta(days=7)))))
    for row in rows:
        row.short_url = short_url(row)
    return render(request, "workspace/links.html", _context(request, form=form, links=rows))


@owner_app
def link_detail(request, pk):
    _organization, links = _owner_links(request)
    link = get_object_or_404(links, pk=pk)
    by_source = list(link.clicks.values("source").annotate(n=Count("pk")).order_by("-n"))
    for row in by_source:
        row["label"] = row["source"] or "No source label"
    link.short_url = short_url(link)
    series = daily_counts(link)
    variants = [{"label": label, "url": f"{link.short_url}?src={code}", "n": next((r["n"] for r in by_source if r["source"] == code), 0)} for code, label in SOURCE_PRESETS]
    return render(request, "workspace/link_detail.html", _context(
        request, link=link, total=link.clicks.count(), by_source=by_source, recent=list(link.clicks.all()[:15]),
        series=series, series_total=sum(d["n"] for d in series), variants=variants, qr=qr_svg(link.short_url)))


@owner_app
def link_qr(request, pk):
    _organization, links = _owner_links(request)
    link = get_object_or_404(links, pk=pk)
    response = HttpResponse(qr_svg(short_url(link), scale=10), content_type="image/svg+xml")
    response["Content-Disposition"] = f'attachment; filename="{link.code}-qr.svg"'
    return response


@owner_app
@require_POST
def link_toggle(request, pk):
    _organization, links = _owner_links(request)
    link = get_object_or_404(links, pk=pk)
    link.is_active = not link.is_active
    link.save(update_fields=["is_active"])
    messages.success(request, "Link turned on." if link.is_active else "Link turned off. Visitors will see a notice instead.")
    return redirect("app-link-detail", pk=link.pk)


def follow(request, code):
    """Public redirect. Counts GET visits only (not HEAD or link-preview probes) and stores nothing about the visitor."""
    link = get_object_or_404(TrackedLink, code=code)
    if not link.is_active:
        return render(request, "workspace/link_off.html", status=410)
    if request.method == "GET":
        source = (request.GET.get("src") or "").strip().lower()
        LinkClick.objects.create(link=link, source=source if SOURCE_PATTERN.match(source) else "")
    elif request.method != "HEAD":
        raise Http404
    response = HttpResponseRedirect(link.destination_url)
    response["Referrer-Policy"] = "no-referrer"
    response["Cache-Control"] = "no-store"
    return response
