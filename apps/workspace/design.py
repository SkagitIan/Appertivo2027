"""Offline presentation examples. No organization, billing or provider lookups."""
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
        dict(name="Smoked brisket sandwich", price=16, median=19, position="below",
             gap_pct=.1579, gap_text="−$3.00", pill="$3.00 below", you_pct=20, status_key="strong", display_label="Strong signal"),
        dict(name="Wild salmon", price=29, median=26, position="above",
             gap_pct=.1154, gap_text="+$3.00", pill="$3.00 above", you_pct=80, status_key="strong", display_label="Strong signal"),
        dict(name="House burger", price=18, median=18, position="in_line",
             gap_pct=0, gap_text="$0.00", pill="In line", you_pct=50, watched=True, status_key="within_range", display_label="Within range"),
    ]
    for index, row in enumerate(rows):
        row.update(peer_count=3, seg_left=min(50, row["you_pct"]), seg_width=abs(50 - row["you_pct"]), median_pct=50, peers=[
            dict(venue=venue, dish=row["name"], price=row["median"] + offset, kind="Exact")
            for venue, offset in [("Harbor Grill", -4), ("Pine Cafe", 0), ("River House", 4)]
        ])
        row.update(category="Entrees", valid_comparison_count=3, direct_match_count=3, similar_match_count=0,
                   reference_price=row["median"], reference_label="Typical nearby price", observed_reference_display=f"${row['median'] - 4:.2f}–${row['median'] + 4:.2f}",
                   gap_phrase=row["pill"], gap_display=row["gap_text"], detail_id=f"pg-detail-{index}", menu_order=index)
    return render(request, "components/gallery.html", {
        **nav_context("design", request.user),
        "restaurant_name": "Juniper Kitchen", "avatar_initial": "J",
        "example": ExampleForm(),
        "rows": rows, "review_rows": rows[:2], "within_rows": rows[2:], "directional_rows": [], "all_groups": [{"name": "Entrees", "rows": rows}],
        "strong_count": 2, "within_range_count": 1, "directional_count": 0, "no_usable_count": 0, "dishes_compared": len(rows),
        "below": 1, "above": 1, "inline": 1,
        "colors": "brand brand-ink canvas surface ink secondary border positive negative warning info chart".split(),
        "steps": [1, 2, 3, 4, 5, 6, 8],
    })
