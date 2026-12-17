from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("price_check", "0006_watcheddish"),
    ]

    operations = [
        migrations.CreateModel(
            name="MenuOpportunityRun",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("mode", models.CharField(choices=[("first", "First read"), ("more", "More ideas")], default="first", max_length=10)),
                ("status", models.CharField(choices=[("pending", "Waiting"), ("running", "Working"), ("complete", "Done"), ("failed", "Failed")], db_index=True, default="pending", max_length=10)),
                ("prompt_version", models.CharField(max_length=40)),
                ("input_hash", models.CharField(db_index=True, max_length=64)),
                ("estimated_input_tokens", models.PositiveIntegerField(default=0)),
                ("ai_calls", models.PositiveSmallIntegerField(default=0)),
                ("result", models.JSONField(blank=True, default=dict)),
                ("usage", models.JSONField(blank=True, default=dict)),
                ("error", models.CharField(blank=True, max_length=500)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="menu_opportunity_runs", to=settings.AUTH_USER_MODEL)),
                ("restaurant", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="menu_opportunity_runs", to="restaurants.restaurant")),
                ("reused_from", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to="price_check.menuopportunityrun")),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.CreateModel(
            name="SavedOpportunity",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("opportunity_key", models.CharField(max_length=180)),
                ("name", models.CharField(max_length=200)),
                ("kind", models.CharField(blank=True, max_length=40)),
                ("category", models.CharField(blank=True, max_length=120)),
                ("summary", models.TextField(blank=True)),
                ("why_fit", models.TextField(blank=True)),
                ("next_step", models.TextField(blank=True)),
                ("evidence_ids", models.JSONField(blank=True, default=list)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("restaurant", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="saved_opportunities", to="restaurants.restaurant")),
                ("source_run", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="saved_opportunities", to="price_check.menuopportunityrun")),
            ],
            options={"ordering": ["-created_at", "name"]},
        ),
        migrations.AddConstraint(
            model_name="savedopportunity",
            constraint=models.UniqueConstraint(fields=("restaurant", "opportunity_key"), name="saved_opportunity_restaurant_key"),
        ),
    ]
