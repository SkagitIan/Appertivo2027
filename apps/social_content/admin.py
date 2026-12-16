from django.contrib import admin

from .models import SocialContent


@admin.register(SocialContent)
class SocialContentAdmin(admin.ModelAdmin):
    list_display = ("created_at", "status", "image_status", "created_by", "brief")
    list_filter = ("status", "image_status")
    search_fields = ("brief", "audience")
    readonly_fields = ("status", "channels", "image_prompt", "image_status", "usage", "ai_calls", "error", "created_at", "finished_at")
