from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="SocialContent",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("pending", "Waiting"),
                            ("running", "Writing"),
                            ("complete", "Ready"),
                            ("failed", "Failed"),
                        ],
                        db_index=True,
                        default="pending",
                        max_length=10,
                    ),
                ),
                ("brief", models.TextField()),
                ("audience", models.CharField(blank=True, max_length=200)),
                ("tone", models.CharField(default="warm and direct", max_length=40)),
                ("call_to_action", models.CharField(blank=True, max_length=240)),
                ("destination_url", models.URLField(blank=True, max_length=500)),
                ("channels", models.JSONField(blank=True, default=dict)),
                ("image_prompt", models.TextField(blank=True)),
                ("image", models.BinaryField(blank=True, editable=False, null=True)),
                ("image_content_type", models.CharField(blank=True, default="image/jpeg", max_length=40)),
                ("image_status", models.CharField(blank=True, max_length=12)),
                ("usage", models.JSONField(blank=True, default=dict)),
                ("ai_calls", models.PositiveSmallIntegerField(default=0)),
                ("error", models.CharField(blank=True, max_length=500)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="social_content_requests",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={"ordering": ["-created_at"]},
        ),
    ]
