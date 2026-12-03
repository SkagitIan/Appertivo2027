from django.db.models.signals import post_save
from django.dispatch import receiver
from .models import Restaurant

@receiver(post_save, sender=Restaurant)
def record_restaurant_creation(sender, instance, created, **kwargs):
    if created:
        from apps.activity.models import ActivityEvent
        ActivityEvent.objects.create(event_type="restaurant_created", user=instance.created_by, organization=instance.organization, restaurant=instance, object_type="Restaurant", object_id=str(instance.pk))
