from django.contrib import admin

from .models import MenuHouseFile


@admin.register(MenuHouseFile)
class MenuHouseFileAdmin(admin.ModelAdmin):
    list_display = ("restaurant", "status", "source_kind", "updated_at")
    list_filter = ("status", "source_kind")
    search_fields = ("restaurant__name", "source_name")

