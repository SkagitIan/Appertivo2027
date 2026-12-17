"""Public side: the preview page, the call to action, and the one-click unsubscribe."""
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from . import build, send
from .events import record
from .flow import LIVE, SESSION_KEY, remember_prospect_place, session_prospect
from .models import Prospect


def _bars(row):
    items = [{"label": "You", "price": row["price"], "kind": "you", "sub": ""}]
    for i, peer in enumerate(row["peers"][:5], start=1):
        items.append({"label": f"Nearby menu {i}", "price": peer["price"], "kind": "peer",
                      "sub": " · ".join(part for part in ((f"{peer['miles']} mi" if peer["miles"] is not None else ""), ("similar dish" if peer["similar"] else "")) if part)})
    items.sort(key=lambda i: -i["price"])
    top = max(i["price"] for i in items + [{"price": row["median"]}]) * 1.05
    for i in items:
        i["pct"] = round(i["price"] / top * 100, 1)
    return items, round(row["median"] / top * 100, 1)


def _display(row):
    bars, median_pct = _bars(row)
    gap = ("+" if row["gap"] > 0 else "−") + build.money(abs(row["gap"]))
    exact_peers = []
    seen = set()
    for peer in row.get("peers", []):
        name = (peer.get("name") or "").strip()
        if not name or peer.get("similar") or name in seen:
            continue
        seen.add(name)
        exact_peers.append({
            "name": name,
            "distance": f"{peer['miles']:g} mi" if peer.get("miles") is not None else "",
        })
    competitors = exact_peers[:3]
    if row["position"] == "above":
        headline = f"Your {row['name']} sits {build.money(abs(row['gap']))} above the nearby median."
        insight = "You are charging more than the nearby median."
    elif row["position"] == "below":
        headline = f"Your {row['name']} sits {build.money(abs(row['gap']))} below the nearby median."
        insight = "You are charging less than the nearby median."
    else:
        headline = f"Your {row['name']} is in line with the nearby median."
        insight = "Your price is close to the nearby median."
    basis_label = "same dishes nearby" if row.get("basis") == "exact" else "similar dishes nearby"
    return {
        **row,
        "bars": bars,
        "median_pct": median_pct,
        "gap_text": gap,
        "price_text": build.money(row["price"]),
        "median_text": build.money(row["median"]),
        "headline": headline,
        "insight": insight,
        "basis_label": basis_label,
        "competitors": competitors,
        "competitor_more": max(0, row["peer_count"] - len(competitors)) if competitors else 0,
    }


@never_cache
def preview(request, slug):
    """The personalised page. Live once staff approve the prospect; staff can open drafts. The hidden rows are never sent to the browser, only counted."""
    prospect = Prospect.objects.select_related("venue").filter(slug=slug).first()
    if prospect is None or (prospect.status not in LIVE and not request.user.is_staff):
        raise Http404
    rows = build.selected_rows(prospect)
    if not rows:
        raise Http404
    if not request.user.is_staff:
        now = timezone.now()
        source = request.GET.get("src", "")
        if source not in {"email", "preview", ""}:
            source = ""
        prospect.visits += 1
        prospect.first_visit_at = prospect.first_visit_at or now
        prospect.last_visit_at = now
        prospect.save(update_fields=["visits", "first_visit_at", "last_visit_at"])
        record(prospect, "preview_visited", source=source or "direct")
    total = len(prospect.findings.get("dishes", []))
    hidden = max(0, total - len(rows))
    display_rows = [_display(r) for r in rows]
    return render(request, "prospects/preview.html", {
        "prospect": prospect, "venue": prospect.venue, "hero": display_rows[0], "rows": display_rows, "rest_rows": display_rows[1:], "hidden": hidden, "skeletons": range(min(hidden, 4)),
        "counts": prospect.findings.get("counts", {}), "total": total, "nearby": prospect.findings.get("nearby", 0),
        "read_on": prospect.built_at, "draft": prospect.status not in LIVE})


def go(request, slug):
    """The button on the page: remember which preview they came from, then sign up."""
    prospect = Prospect.objects.filter(slug=slug).first()
    if prospect is None or (prospect.status not in LIVE and not request.user.is_staff):
        raise Http404
    if not request.user.is_staff:
        request.session[SESSION_KEY] = prospect.pk
        remember_prospect_place(request, prospect)
        if prospect.clicked_at is None:
            prospect.clicked_at = timezone.now()
            prospect.save(update_fields=["clicked_at"])
        record(prospect, "cta_clicked", source="preview")
    return redirect("signup")


def unsubscribe(request, token):
    prospect = send.prospect_from_token(token)
    if prospect is None:
        raise Http404
    if request.method == "POST":
        send.block(prospect, "unsubscribed from the email")
        record(prospect, "unsubscribed", source="email")
        return render(request, "prospects/unsubscribe.html", {"done": True})
    return render(request, "prospects/unsubscribe.html", {"done": False, "prospect": prospect})


def note_signup(request):
    """Called by signup: if this visitor came from a preview, record it."""
    prospect = session_prospect(request)
    if prospect is not None:
        prospect.signed_up_at = timezone.now()
        prospect.status = Prospect.Status.SIGNED_UP
        prospect.save(update_fields=["signed_up_at", "status", "updated_at"])
        record(prospect, "signed_up", source="preview")
