from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("prospects", "0003_alter_prospectevent_event_type")]

    operations = [
        migrations.AddField(
            model_name="prospect",
            name="fit_score",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="prospect",
            name="quality_score",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="prospect",
            name="score_breakdown",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
