from django.contrib import admin
from .models import ActivityEvent

@admin.register(ActivityEvent)
class ActivityEventAdmin(admin.ModelAdmin):
    list_display = ("event_type", "user", "organization", "restaurant", "created_at")
    list_filter = ("event_type", "created_at")
    search_fields = ("event_type", "request_id", "object_id")
    readonly_fields = tuple(field.name for field in ActivityEvent._meta.fields)
