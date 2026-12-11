from django.conf import settings
from django.db import models


class DeliveryBuild(models.Model):
    """One "build my delivery menu" request: the owner's menu judged against what guests say and what nearby menus sell."""

    class Status(models.TextChoices):
        PENDING = "pending", "Queued"
        RUNNING = "running", "Running"
        COMPLETE = "complete", "Complete"
        FAILED = "failed", "Failed"

    restaurant = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="delivery_builds")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    prompt_version = models.CharField(max_length=40)
    menu_source = models.CharField(max_length=10, blank=True)  # owner / website
    input_hash = models.CharField(max_length=64, db_index=True)  # prompt version + context: an identical build is never re-sent
    estimated_input_tokens = models.PositiveIntegerField(default=0)
    ai_calls = models.PositiveSmallIntegerField(default=0)
    reused_from = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    result = models.JSONField(default=dict, blank=True)  # checked result: {menu, off, ideas, gaps, notes}
    usage = models.JSONField(default=dict, blank=True)
    error = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
