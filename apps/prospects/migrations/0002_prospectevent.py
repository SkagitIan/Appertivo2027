from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("prospects", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="prospect",
            name="ai_copy",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name="prospect",
            name="ai_copy_error",
            field=models.CharField(blank=True, max_length=300),
        ),
        migrations.AddField(
            model_name="prospect",
            name="ai_copy_generated_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="prospect",
            name="ai_copy_status",
            field=models.CharField(blank=True, default="", max_length=12),
        ),
        migrations.CreateModel(
            name="ProspectEvent",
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
                    "event_type",
                    models.CharField(
                        choices=[
                            ("preview_visited", "Preview visited"),
                            ("cta_clicked", "CTA clicked"),
                            ("signed_up", "Signed up"),
                            ("email_sent", "Email sent"),
                            ("email_tested", "Test email sent"),
                            ("unsubscribed", "Unsubscribed"),
                            ("ai_copy_generated", "AI copy generated"),
                            ("ai_copy_accepted", "AI copy accepted"),
                        ],
                        db_index=True,
                        max_length=32,
                    ),
                ),
                ("source", models.CharField(blank=True, max_length=32)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("occurred_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                (
                    "prospect",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="events",
                        to="prospects.prospect",
                    ),
                ),
            ],
            options={
                "ordering": ["-occurred_at", "-id"],
            },
        ),
        migrations.AddIndex(
            model_name="prospectevent",
            index=models.Index(fields=["prospect", "-occurred_at"], name="prospects_p_prospec_b5d706_idx"),
        ),
        migrations.AddIndex(
            model_name="prospectevent",
            index=models.Index(fields=["event_type", "-occurred_at"], name="prospects_p_event_t_d99f31_idx"),
        ),
    ]
