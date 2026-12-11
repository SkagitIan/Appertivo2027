from django.contrib import admin

from .models import EvidenceRecord, Menu, MenuItem


class MenuItemInline(admin.TabularInline):
    model = MenuItem
    extra = 0
    fields = ("section", "original_name", "base_price", "verification_status")


@admin.register(Menu)
class MenuAdmin(admin.ModelAdmin):
    list_display = ("restaurant", "name", "sales_channel", "status", "observed_at")
    list_filter = ("sales_channel", "status")
    search_fields = ("restaurant__name", "name")
    inlines = (MenuItemInline,)


@admin.register(EvidenceRecord)
class EvidenceRecordAdmin(admin.ModelAdmin):
    list_display = ("restaurant", "provider", "source_type", "fact_key", "classification", "observed_at")
    list_filter = ("provider", "classification", "verification_status")
    search_fields = ("restaurant__name", "fact_key", "source_url")
