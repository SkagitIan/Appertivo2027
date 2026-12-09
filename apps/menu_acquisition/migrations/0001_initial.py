from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    initial = True
    dependencies = [("restaurants", "0001_initial")]
    operations = [migrations.CreateModel(
        name="MenuHouseFile",
        fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("source_kind", models.CharField(default="manual", max_length=30)),
            ("source_name", models.CharField(blank=True, max_length=255)),
            ("source_url", models.URLField(blank=True, max_length=1000)),
            ("raw_text", models.TextField(blank=True)),
            ("normalized_menu", models.JSONField(blank=True, default=dict)),
            ("status", models.CharField(choices=[("draft", "Draft"), ("ready", "Ready"), ("failed", "Failed")], default="draft", max_length=20)),
            ("provider", models.CharField(blank=True, max_length=30)),
            ("model", models.CharField(blank=True, max_length=100)),
            ("request_id", models.CharField(blank=True, max_length=80)),
            ("error_message", models.TextField(blank=True)),
            ("created_at", models.DateTimeField(auto_now_add=True)),
            ("updated_at", models.DateTimeField(auto_now=True)),
            ("restaurant", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="menu_house_file", to="restaurants.restaurant")),
        ],
    )]

