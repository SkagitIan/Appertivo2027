"""Public sample report: a real finished competitive analysis with every restaurant name hidden.

Off until SAMPLE_REPORT_RUN_ID names a run. The names are replaced on the server (the page never contains the
real ones) and shown blurred. Review quotes are not part of this report. The owner should open /sample-report/
once and read it before turning it on for visitors.
"""
import re

from django.conf import settings
from django.http import Http404
from django.shortcuts import render
from django.template.loader import render_to_string
from django.utils.safestring import mark_safe

from apps.market_data.models import AcquisitionRun
from apps.market_synthesis.api import wow_moments

from .scorecard import _host, build, gather

GENERIC = {"restaurant", "grill", "bar", "kitchen", "cafe", "café", "bistro", "tavern", "house", "steakhouse", "steak", "pub", "eatery", "and", "the", "&", "of"}
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def sample_run():
    run_id = getattr(settings, "SAMPLE_REPORT_RUN_ID", "")
    if not str(run_id).isdigit():
        return None
    return AcquisitionRun.objects.filter(pk=int(run_id), status__in=[AcquisitionRun.Status.COMPLETE, AcquisitionRun.Status.PARTIAL]).select_related("subject").first()


def _variants(name):
    """The full name plus shorter forms the report uses (without 'The', before the first generic word)."""
    name = " ".join(name.split())
    forms = {name}
    words = name.split()
    if words and words[0].lower() == "the" and len(words) > 1:
        forms.add(" ".join(words[1:]))
        words = words[1:]
    kept = []
    for word in words:
        if kept and word.lower().strip(",") in GENERIC:
            break
        kept.append(word)
    if kept:
        forms.add(" ".join(kept))
        if len(kept) > 2:
            forms.add(" ".join(kept[:2]))
    return {f for f in forms if len(f) >= 4}


APOSTROPHE = r"(?:'|’|&#x27;|&#39;|&rsquo;)"


def _pattern(form):
    form = form.replace("’", "'")
    parts = [APOSTROPHE.join(re.escape(piece) for piece in word.split("'")) for word in form.split()]
    return r"\s+".join(parts)


def anonymize(html, replacements, hosts):
    """Swap every known name for its placeholder, longest first, then wrap placeholders in a blur span (text nodes only)."""
    pairs = sorted(((form, label) for form, label in replacements), key=lambda p: -len(p[0]))
    for form, label in pairs:
        html = re.sub(r"(?<![\w])" + _pattern(form) + r"(?![\w])", label, html, flags=re.IGNORECASE)
    for host in sorted(hosts, key=len, reverse=True):
        html = re.sub(re.escape(host), "example.com", html, flags=re.IGNORECASE)

    def wrap(match):
        text = match.group(0)
        return re.sub(r"Competitor [A-Z]\b", lambda m: f'<span class="sample-blur">{m.group(0)}</span>', text)

    return re.sub(r"(?<=>)[^<]+", wrap, html)


def build_sample():
    run = sample_run()
    if run is None:
        return None
    data = gather(run)
    card = build(data)
    cards = wow_moments(run.subject)
    replacements, hosts = [], set()
    for index, venue in enumerate(data["venues"]):
        label = "Your restaurant" if index == 0 else f"Competitor {LETTERS[(index - 1) % 26]}"
        for form in _variants(venue["name"]) | {venue.get("short") or ""}:
            if form:
                replacements.append((form, label))
        for key in ("website", "website_host", "url"):
            if venue.get(key):
                hosts.add(_host(venue[key]) or str(venue[key]))
    card["run"] = run
    return card, cards, replacements, hosts


def sample_report(request):
    built = build_sample()
    if built is None:
        raise Http404("No sample report is published.")
    card, cards, replacements, hosts = built
    inner = render_to_string("workspace/scorecard/_report.html", {"card": card, "wow": cards, "request": request, "no_thumbs": True}, request=request)
    inner = anonymize(inner, replacements, hosts)
    return render(request, "site/sample_report.html", {"report": mark_safe(inner), "city": card["city"]})


def legacy_demo(request):
    """Old demo URLs: the sample report when one is published, else the home page."""
    from django.shortcuts import redirect

    from django.conf import settings

    return redirect("sample-report" if sample_run() is not None and not settings.STAFF_ONLY_TOOLS else "home")
