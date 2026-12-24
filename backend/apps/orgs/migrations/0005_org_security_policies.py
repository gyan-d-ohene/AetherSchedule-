import django.db.models
from django.db import migrations, models


class Migration(migrations.Migration):
    """Org security policy fields (additive, all defaults — no data backfill)."""

    dependencies = [
        ('orgs', '0004_devplan_quiethours'),
    ]

    operations = [
        migrations.AddField(
            model_name='organization',
            name='require_2fa',
            field=models.BooleanField(default=False, help_text='Sign-in requires a confirmed 2FA enrollment for every member of this org.'),
        ),
        migrations.AddField(
            model_name='organization',
            name='ip_allowlist',
            field=models.JSONField(blank=True, default=list, help_text='Sign-in IP allowlist as CIDR strings; empty list = allow all.'),
        ),
        migrations.AddField(
            model_name='organization',
            name='session_max_days',
            field=models.PositiveIntegerField(default=30, help_text="Upper bound (days) for new session families of this org's members."),
        ),
        migrations.AddField(
            model_name='organization',
            name='audit_retention_days',
            field=models.PositiveIntegerField(default=365, help_text='AuditLog rows older than this are pruned by the retention task.'),
        ),
        migrations.AddField(
            model_name='organization',
            name='data_retention_days',
            field=models.PositiveIntegerField(default=0, help_text='0 = keep forever; prune analytics/user-audit events older than N days.'),
        ),
    ]
