"""Offline presentation examples. No organization, billing or provider lookups."""
from datetime import date

from django import forms
from django.http import Http404
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from .navigation import nav_context


class ExampleForm(forms.Form):
    dish = forms.CharField(label="Dish name", initial="House burger", max_length=120)


@never_cache
@require_safe
def design_system(request):
    if not request.user.is_authenticated or not request.user.is_active or not request.user.is_staff:
        raise Http404
    rows = [
        dict(name="Smoked brisket sandwich", category="Dinner", menu_order=0, sheet_index=1, price=16, median=19, position="below",
             gap_pct=.1579, gap_text="-$3.00", short=3, upside=90, pill="$3.00 below", you_pct=20),
        dict(name="Wild salmon", category="Dinner", menu_order=1, sheet_index=2, price=29, median=26, position="above",
             gap_pct=.1154, gap_text="+$3.00", pill="$3.00 above", you_pct=80),
        dict(name="House burger", category="Lunch", menu_order=2, sheet_index=3, price=18, median=18, position="in_line",
             gap_pct=0, gap_text="$0.00", pill="In line", you_pct=50, watched=True),
    ]
    for row in rows:
        row.update(peer_count=3, seg_left=min(50, row["you_pct"]), seg_width=abs(50 - row["you_pct"]), median_pct=50, peers=[
            dict(venue=venue, dish=row["name"], price=row["median"] + offset, kind="Exact")
            for venue, offset in [("Harbor Grill", -4), ("Pine Cafe", 0), ("River House", 4)]
        ])
    seen = dict(status="below", own_price=16, reference_price=19, gap=-3, gap_percent=-15.8, match_count=3, checked_at=date(2026, 1, 12),
                changes=["Harbor Grill raised its price from $14.00 to $15.00."], get_status_display="Below")
    watched = dict(dish=dict(pk=0, dish_name="Smoked brisket sandwich", status="active", note=""), latest=seen, changed=seen, baseline=seen,
                   history=[seen], unseen=True, review=[], confidence="Good")
    dishes = [("Example Diner", 22, "similar"), ("Example Pizzeria", 24, "exact"), ("Example Trattoria", 26, "exact"), ("Example Kitchen", 28, "related")]
    places = [dict(dish="Chicken Parmesan", venue_name=v, price=p, match=m, miles=2, rating=4.5, row=v, counted=True, description="Breaded chicken, marinara",
                   reason="Breaded chicken, marinara") for v, p, m in dishes]
    new_dish = dict(places=places, median=25, low=22, high=28, peers=4)
    new_extra = dict(menus_read=12, dots=[i < 4 for i in range(12)], plate=[dict(name="mozzarella", count=3)], quotes=[],
                     groups=[dict(name=name, rows=[p for p in places if p["match"] == kind]) for kind, name in [("exact", "Same dish"), ("similar", "Similar"), ("related", "Related style")]],
                     line=dict(start=25, rivals=[dict(price=p["price"], name=p["venue_name"], out=False) for p in places], mains=[dict(name="Wild salmon", price=29)]))
    new_history = [dict(record=dict(pk=0, text="Chicken Parmesan", created_at=date(2026, 1, 12)), found=4, data=new_dish)]
    return render(request, "components/gallery.html", {
        "new_dish": new_dish, "new_extra": new_extra, "new_history": new_history, "new_record": {"text": "Chicken Parmesan"},
        "watch_example": watched,
        **nav_context("design", request.user),
        "restaurant_name": "Juniper Kitchen", "avatar_initial": "J",
        "example": ExampleForm(),
        "rows": rows, "groups": [{"name": "Lunch", "rows": [rows[2]]}, {"name": "Dinner", "rows": rows[:2]}], "below": 1, "above": 1, "inline": 1,
        "colors": "brand brand-ink canvas surface ink secondary border positive negative warning info chart".split(),
        "steps": [1, 2, 3, 4, 5, 6, 8],
    })
