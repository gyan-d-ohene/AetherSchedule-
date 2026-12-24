"""Developer platform extensions to ApiKey / Webhook / WebhookDelivery.

All fields are nullable or defaulted — no existing row changes meaning:
  * legacy keys become mode="live", kind="secret", version=1;
  * legacy webhooks become api_version="" (legacy envelope, legacy pipeline).
"""
import aether_shared.utils
import django.db.models.deletion
import uuid
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('platform', '0008_integrationerrorlog'),
    ]

    operations = [
        migrations.AddField(
            model_name='apikey',
            name='kind',
            field=models.CharField(blank=True, default='secret', max_length=16),
        ),
        migrations.AddField(
            model_name='apikey',
            name='mode',
            field=models.CharField(blank=True, default='live', max_length=8),
        ),
        migrations.AddField(
            model_name='apikey',
            name='version',
            field=models.IntegerField(default=1),
        ),
        migrations.AddField(
            model_name='apikey',
            name='rotated_to',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='rotated_from', to='platform.apikey'),
        ),
        migrations.AddField(
            model_name='apikey',
            name='rotated_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='apikey',
            name='ip_allowlist',
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name='apikey',
            name='monthly_call_cap',
            field=models.IntegerField(default=0, help_text='Per-key monthly call cap. 0 = no cap.'),
        ),
        migrations.AddField(
            model_name='apikey',
            name='rate_tier_override',
            field=models.CharField(blank=True, default='', max_length=16),
        ),
        migrations.AddField(
            model_name='apikey',
            name='dev_plan',
            field=models.CharField(blank=True, default='', help_text='Developer plan snapshot at issuance.', max_length=16),
        ),
        migrations.AddField(
            model_name='apikey',
            name='is_trial',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='apikey',
            name='trial_until',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='apikey',
            name='notes',
            field=models.CharField(blank=True, default='', max_length=300),
        ),
        migrations.AddField(
            model_name='webhook',
            name='mode',
            field=models.CharField(blank=True, default='live', max_length=8),
        ),
        migrations.AddField(
            model_name='webhook',
            name='api_version',
            field=models.CharField(blank=True, default='', max_length=40),
        ),
        migrations.AddField(
            model_name='webhook',
            name='last_delivery_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='webhookdelivery',
            name='status',
            field=models.CharField(blank=True, default='', help_text='pending|delivered|failed|dead. Empty = legacy row.', max_length=16),
        ),
        migrations.AddField(
            model_name='webhookdelivery',
            name='mode',
            field=models.CharField(blank=True, default='live', max_length=8),
        ),
        migrations.AddField(
            model_name='webhookdelivery',
            name='api_version',
            field=models.CharField(blank=True, default='', max_length=40),
        ),
        migrations.AddField(
            model_name='webhookdelivery',
            name='data_json',
            field=models.JSONField(blank=True, default=dict, help_text='Structured event data for v2 envelope.'),
        ),
        migrations.AddField(
            model_name='webhookdelivery',
            name='last_error',
            field=models.TextField(blank=True, default=''),
        ),
    ]
