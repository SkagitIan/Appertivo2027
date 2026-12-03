from django.db.models.signals import post_save
from django.dispatch import receiver
from .models import User

@receiver(post_save, sender=User)
def record_account_creation(sender, instance, created, **kwargs):
    if created:
        from apps.activity.models import ActivityEvent
        ActivityEvent.objects.create(event_type="account_created", user=instance, object_type="User", object_id=str(instance.pk))
