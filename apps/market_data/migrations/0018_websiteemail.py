from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("market_data", "0017_alter_competitorentry_match_status")]

    operations = [
        migrations.CreateModel(
            name="WebsiteEmail",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("address", models.CharField(max_length=254)),
                ("source_url", models.URLField(max_length=1000)),
                ("source_kind", models.CharField(default="page_text", max_length=20)),
                ("usable", models.BooleanField(default=True)),
                ("first_seen_at", models.DateTimeField(auto_now_add=True)),
                ("last_seen_at", models.DateTimeField(auto_now=True)),
                ("page", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="email_addresses", to="market_data.webpage")),
                ("venue", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="website_emails", to="market_data.venue")),
            ],
            options={
                "ordering": ["venue", "address", "source_url"],
                "constraints": [models.UniqueConstraint(fields=("venue", "address", "source_url", "source_kind"), name="unique_venue_website_email_source")],
            },
        ),
    ]
