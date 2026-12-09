from django.db import models


class MenuHouseFile(models.Model):
    """The reusable, restaurant-owned menu record used by every menu tool."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        READY = "ready", "Ready"
        FAILED = "failed", "Failed"

    restaurant = models.OneToOneField("restaurants.Restaurant", on_delete=models.CASCADE, related_name="menu_house_file")
    source_kind = models.CharField(max_length=30, default="manual")
    source_name = models.CharField(max_length=255, blank=True)
    source_url = models.URLField(max_length=1000, blank=True)
    raw_text = models.TextField(blank=True)
    normalized_menu = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    provider = models.CharField(max_length=30, blank=True)
    model = models.CharField(max_length=100, blank=True)
    request_id = models.CharField(max_length=80, blank=True)
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Menu house file for {self.restaurant}"

