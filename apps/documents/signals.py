from django.db.models.signals import post_save
from django.dispatch import receiver
from .models import UploadedDocument

@receiver(post_save, sender=UploadedDocument)
def record_document_upload(sender, instance, created, **kwargs):
    if created:
        from apps.activity.models import ActivityEvent
        ActivityEvent.objects.create(event_type="document_uploaded", user=instance.uploaded_by, organization=instance.organization, restaurant=instance.restaurant, object_type="UploadedDocument", object_id=str(instance.pk), metadata={"document_type": instance.document_type})
