from django.conf import settings
from django.db import models

class UploadedDocument(models.Model):
    organization = models.ForeignKey("accounts.Organization", on_delete=models.CASCADE, related_name="documents")
    restaurant = models.ForeignKey("restaurants.Restaurant", null=True, blank=True, on_delete=models.SET_NULL, related_name="documents")
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    file = models.FileField(upload_to="documents/%Y/%m/")
    original_name = models.CharField(max_length=255)
    content_type = models.CharField(max_length=120, blank=True)
    size_bytes = models.PositiveBigIntegerField(default=0)
    document_type = models.CharField(max_length=40, default="other")
    checksum = models.CharField(max_length=64, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

class ExtractedFact(models.Model):
    document = models.ForeignKey(UploadedDocument, null=True, blank=True, on_delete=models.CASCADE, related_name="facts")
    restaurant = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="extracted_facts")
    key = models.CharField(max_length=120)
    value = models.JSONField()
    source_excerpt = models.TextField(blank=True)
    confidence = models.DecimalField(max_digits=4, decimal_places=3, null=True, blank=True)
    verified_by_user = models.BooleanField(default=False)
    extracted_at = models.DateTimeField(auto_now_add=True)
