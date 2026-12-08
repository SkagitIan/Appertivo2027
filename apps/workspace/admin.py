from django.contrib import admin

from .models import ToolSelection


@admin.register(ToolSelection)
class ToolSelectionAdmin(admin.ModelAdmin):
    list_display = ("organization", "tool_key", "status", "source", "updated_at")
    list_filter = ("status", "source", "tool_key")
