from django.contrib import admin

from .models import DoNotContact, Prospect, ProspectEvent


@admin.register(Prospect)
class ProspectAdmin(admin.ModelAdmin):
    list_display = ("venue", "status", "quality_score", "fit_score", "email", "scheduled_for", "sent_at", "visits")
    list_filter = ("status",)
    search_fields = ("venue__name", "email")
    raw_id_fields = ("venue",)


admin.site.register(DoNotContact)


@admin.register(ProspectEvent)
class ProspectEventAdmin(admin.ModelAdmin):
    list_display = ("prospect", "event_type", "source", "occurred_at")
    list_filter = ("event_type", "source")
    search_fields = ("prospect__venue__name", "prospect__email")
    readonly_fields = ("prospect", "event_type", "source", "metadata", "occurred_at")
