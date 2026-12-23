from django.db import migrations


def rename(apps, schema_editor):
    """Outreach that has not been sent yet still says "PriceGap"; the product is now Appertivo. Sent emails stay as they were."""
    Prospect = apps.get_model("prospects", "Prospect")
    for prospect in Prospect.objects.exclude(status__in=["sent", "signed_up"]).iterator():
        changed = []
        for field in ("subject", "body"):
            old = getattr(prospect, field)
            if "PriceGap" in old:
                setattr(prospect, field, old.replace("Appertivo / PriceGap", "Appertivo").replace("PriceGap", "Appertivo"))
                changed.append(field)
        copy = prospect.ai_copy or {}
        fixed = {k: v.replace("PriceGap", "Appertivo") if isinstance(v, str) else v for k, v in copy.items()}
        if fixed != copy:
            prospect.ai_copy = fixed
            changed.append("ai_copy")
        if changed:
            prospect.save(update_fields=changed)


class Migration(migrations.Migration):
    dependencies = [("prospects", "0002_prospectevent")]
    operations = [migrations.RunPython(rename, migrations.RunPython.noop)]
