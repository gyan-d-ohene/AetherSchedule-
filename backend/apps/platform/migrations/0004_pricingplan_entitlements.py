"""PricingPlan becomes an entitlement carrier: unique slug, interval,
description, limits JSON, is_default. Existing rows get backfilled slugs."""
from django.db import migrations, models


def backfill_slugs(apps, schema_editor):
    PricingPlan = apps.get_model("platform", "PricingPlan")
    seen = set()
    for plan in PricingPlan.objects.all().order_by("id"):
        base = (plan.name or "plan").lower().replace(" ", "-")
        slug = base
        i = 2
        while slug in seen:
            slug = f"{base}-{i}"
            i += 1
        plan.slug = slug
        plan.save(update_fields=["slug"])
        seen.add(slug)


class Migration(migrations.Migration):

    dependencies = [
        ("platform", "0003_apikey_secret_enc"),
    ]

    operations = [
        migrations.AddField(
            model_name="pricingplan",
            name="slug",
            field=models.SlugField(blank=True, db_index=False, max_length=40, null=True),
        ),
        migrations.AddField(
            model_name="pricingplan",
            name="description",
            field=models.CharField(blank=True, default="", max_length=300),
        ),
        migrations.AddField(
            model_name="pricingplan",
            name="interval",
            field=models.CharField(choices=[("monthly", "monthly"), ("yearly", "yearly"), ("lifetime", "lifetime")], default="monthly", max_length=12),
        ),
        migrations.AddField(
            model_name="pricingplan",
            name="limits",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name="pricingplan",
            name="is_default",
            field=models.BooleanField(default=False),
        ),
        migrations.RunPython(backfill_slugs, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="pricingplan",
            name="slug",
            field=models.SlugField(max_length=40, unique=True),
        ),
        migrations.AlterUniqueTogether(
            name="pricingplan",
            unique_together=set(),
        ),
    ]
