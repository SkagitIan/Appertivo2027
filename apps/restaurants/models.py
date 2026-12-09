from django.conf import settings
from django.db import models

class Restaurant(models.Model):
    organization = models.ForeignKey("accounts.Organization", on_delete=models.CASCADE, related_name="restaurants")
    name = models.CharField(max_length=200)
    address = models.CharField(max_length=300, blank=True)
    city = models.CharField(max_length=120, blank=True)
    region = models.CharField(max_length=120, blank=True)
    postal_code = models.CharField(max_length=30, blank=True)
    country_code = models.CharField(max_length=2, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    website = models.URLField(blank=True)
    cuisine = models.CharField(max_length=120, blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    provider_managed_fields = models.JSONField(default=list, blank=True)
    provider_data_expires_at = models.DateTimeField(null=True, blank=True)
    # The shared market_data record for this restaurant's Google place (not organization-owned).
    venue = models.ForeignKey("market_data.Venue", null=True, blank=True, on_delete=models.SET_NULL, related_name="restaurants")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="restaurants_created")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

class ExternalBusinessIdentity(models.Model):
    restaurant = models.ForeignKey(Restaurant, on_delete=models.CASCADE, related_name="external_identities")
    provider = models.CharField(max_length=40)
    external_id = models.CharField(max_length=255)
    url = models.URLField(blank=True)
    raw_data = models.JSONField(default=dict, blank=True)
    selected_at = models.DateTimeField(null=True, blank=True)
    last_retrieved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["provider", "external_id"], name="unique_external_business_identity")]

class PlaceSnapshot(models.Model):
    restaurant = models.ForeignKey(Restaurant, on_delete=models.CASCADE, related_name="place_snapshots")
    place_id = models.CharField(max_length=255)
    request_id = models.CharField(max_length=80)
    fields_requested = models.JSONField(default=list)
    normalized_data = models.JSONField(default=dict)
    raw_response = models.JSONField(default=dict)
    estimated_cost_usd = models.DecimalField(max_digits=10, decimal_places=6, null=True, blank=True)
    retrieved_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    retention_expires_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        ordering = ["-retrieved_at"]

class Review(models.Model):
    restaurant = models.ForeignKey(Restaurant, on_delete=models.CASCADE, related_name="reviews")
    provider = models.CharField(max_length=40)
    external_id = models.CharField(max_length=255, blank=True)
    author_name = models.CharField(max_length=160, blank=True)
    rating = models.DecimalField(max_digits=3, decimal_places=1, null=True, blank=True)
    text = models.TextField(blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    source_url = models.URLField(blank=True)
    owner_response = models.TextField(blank=True)
    raw_data = models.JSONField(default=dict, blank=True)
    retrieved_at = models.DateTimeField(auto_now_add=True)
    content_expires_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["restaurant", "provider", "external_id"], name="unique_restaurant_review")]
        ordering = ["-published_at", "-retrieved_at"]
