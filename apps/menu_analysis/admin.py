from django.contrib import admin

from apps.menu_analysis.models import DishIngredient, Ingredient, IngredientAlias


class AliasInline(admin.TabularInline):
    model = IngredientAlias
    extra = 1


@admin.register(Ingredient)
class IngredientAdmin(admin.ModelAdmin):
    list_display = ("name", "category", "parent", "source")
    list_filter = ("category", "source")
    search_fields = ("name", "aliases__alias")
    inlines = (AliasInline,)


@admin.register(DishIngredient)
class DishIngredientAdmin(admin.ModelAdmin):
    list_display = ("venue", "ingredient", "role", "provenance")
    list_filter = ("provenance", "role")
    search_fields = ("venue__name", "ingredient__name")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
