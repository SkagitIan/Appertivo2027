from django.contrib import admin

from .models import Feedback, ToolSelection


@admin.register(ToolSelection)
class ToolSelectionAdmin(admin.ModelAdmin):
    list_display = ("organization", "tool_key", "status", "source", "updated_at")
    list_filter = ("status", "source", "tool_key")


@admin.register(Feedback)
class FeedbackAdmin(admin.ModelAdmin):
    list_display = ("created_at", "tool_key", "verdict", "organization", "area", "subject", "note")
    list_filter = ("verdict", "tool_key")
    search_fields = ("note", "ref", "organization__name")
    readonly_fields = ("organization", "user", "tool_key", "ref", "verdict", "note", "created_at")
