from django.conf import settings
from django.db import models


class SocialContent(models.Model):
    """One reviewed social post pack for Appertivo / PriceGap."""

    class Status(models.TextChoices):
        PENDING = "pending", "Waiting"
        RUNNING = "running", "Writing"
        COMPLETE = "complete", "Ready"
        FAILED = "failed", "Failed"

    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="social_content_requests")
    brief = models.TextField()
    audience = models.CharField(max_length=200, blank=True)
    tone = models.CharField(max_length=40, default="warm and direct")
    call_to_action = models.CharField(max_length=240, blank=True)
    destination_url = models.URLField(max_length=500, blank=True)
    channels = models.JSONField(default=dict, blank=True)  # facebook / instagram / twitter: {text, hashtags}
    image_prompt = models.TextField(blank=True)
    image = models.BinaryField(null=True, blank=True, editable=False)
    image_content_type = models.CharField(max_length=40, default="image/jpeg", blank=True)
    image_status = models.CharField(max_length=12, blank=True)  # pending / generating / ready / failed
    usage = models.JSONField(default=dict, blank=True)
    ai_calls = models.PositiveSmallIntegerField(default=0)
    error = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.brief[:80]
