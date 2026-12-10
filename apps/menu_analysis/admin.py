from django.contrib import admin, messages
from django.db.models import Count
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse

from apps.market_data.models import CompetitorSet, Venue
from apps.menu_analysis.models import DishIngredient, DishResolution, Ingredient, IngredientAlias
from apps.menu_analysis.services import ai_resolve, dispatch, numbers, regional, resolve

TOP = 15


class AliasInline(admin.TabularInline):
    model = IngredientAlias
    extra = 1


def competitors_for(subject):
    entry_set = CompetitorSet.objects.filter(subject=subject).exclude(status=CompetitorSet.Status.FAILED).first()
    if entry_set is None:
        return []
    entries = entry_set.entries.filter(match_status="matched", venue__isnull=False).select_related("venue")
    return list({e.venue_id: e.venue for e in entries if e.venue_id != subject.pk}.values())


@admin.register(Ingredient)
class IngredientAdmin(admin.ModelAdmin):
    list_display = ("name", "category", "parent", "source")
    list_filter = ("category", "source")
    search_fields = ("name", "aliases__alias")
    inlines = (AliasInline,)
    change_list_template = "admin/menu_analysis/ingredient_changelist.html"

    def get_urls(self):
        custom = [path("overview/", self.admin_site.admin_view(self.overview_view), name="menu_analysis_overview")]
        return custom + super().get_urls()

    def overview_view(self, request):
        """Staff page: menu coverage, ingredient and price numbers, regional fit, and the two actions (free match, queued AI)."""
        venue = Venue.objects.filter(pk=request.GET.get("venue") or request.POST.get("venue") or None).first()
        if request.method == "POST":
            if not request.user.has_perm("menu_analysis.change_ingredient"):
                messages.error(request, "You do not have permission to run menu analysis.")
            elif venue is None:
                messages.error(request, "Choose a venue first.")
            else:
                self.handle_action(request, venue)
            return redirect(f"{reverse('admin:menu_analysis_overview')}" + (f"?venue={venue.pk}" if venue else ""))
        context = {**self.admin_site.each_context(request), "title": "Menu analysis", "opts": self.model._meta,
                   "venues": Venue.objects.filter(menus__isnull=False).annotate(menu_count=Count("menus", distinct=True)).order_by("name"),
                   "venue": venue}
        if venue is not None:
            context.update(self.venue_context(venue))
        return TemplateResponse(request, "admin/menu_analysis/overview.html", context)

    def handle_action(self, request, venue):
        action = request.POST.get("action")
        if action == "match":
            counts = resolve.resolve_venue_menu(venue)
            if counts is None:
                messages.warning(request, f"{venue.name} has no usable menu.")
            else:
                messages.success(request, f"Code matching done (free): {counts['matched']} matched, {counts['partial']} partial, {counts['unresolved']} unresolved.")
        elif action == "ai":
            info = ai_resolve.plan(venue)
            if info["items_needing_ai"] == 0:
                messages.info(request, "Nothing needs the AI: every unresolved item has already been checked.")
            elif info["planned_ai_calls"] > info["call_cap"]:
                messages.error(request, f"This needs {info['planned_ai_calls']} AI calls; the limit is {info['call_cap']}. Nothing was queued.")
            else:
                dispatch.start_ai(venue)
                messages.success(request, f"Queued the AI pass: up to {info['planned_ai_calls']} call(s) for {info['items_needing_ai']} item(s).")

    def venue_context(self, venue):
        menu = resolve.latest_venue_menu(venue)
        if menu is None:
            return {"menu": None}
        statuses = {row["status"]: row["n"] for row in DishResolution.objects.filter(venue_item__menu=menu).values("status").annotate(n=Count("pk"))}
        unresolved = []
        for row in DishResolution.objects.filter(venue_item__menu=menu).exclude(status="matched").select_related("venue_item")[:25]:
            unresolved.append({"item": row.venue_item.name, "status": row.status, "terms": row.unresolved_terms, "ai_checked": bool(row.ai_checked_hash) and row.ai_checked_hash == row.input_hash})
        own = numbers.venue_numbers(venue)
        rivals = competitors_for(venue)
        market = numbers.market_numbers(venue, rivals) if rivals else None
        return {
            "menu": menu, "item_count": menu.items.count(), "statuses": statuses, "unresolved": unresolved,
            "ai_plan": ai_resolve.plan(venue), "ai_links": DishIngredient.objects.filter(venue=venue, resolved_by="ai").count(),
            "own": own, "top_ingredients": sorted(own["ingredients"].items(), key=lambda kv: -kv[1]["items"])[:TOP],
            "categories": sorted(own["categories"].items(), key=lambda kv: -kv[1]["items"]),
            "market": market, "market_ingredients": (market["ingredients"] if market else [])[:TOP * 2],
            "regional": regional.regional_numbers(venue, rivals), "competitor_count": len(rivals),
        }


@admin.register(DishIngredient)
class DishIngredientAdmin(admin.ModelAdmin):
    list_display = ("venue", "ingredient", "role", "provenance", "resolved_by")
    list_filter = ("provenance", "role", "resolved_by")
    search_fields = ("venue__name", "ingredient__name")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
