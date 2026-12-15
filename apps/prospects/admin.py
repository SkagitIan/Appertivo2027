from django.contrib import admin

from .models import DoNotContact, Prospect


@admin.register(Prospect)
class ProspectAdmin(admin.ModelAdmin):
    list_display = ("venue", "status", "email", "scheduled_for", "sent_at", "visits")
    list_filter = ("status",)
    search_fields = ("venue__name", "email")
    raw_id_fields = ("venue",)


admin.site.register(DoNotContact)
