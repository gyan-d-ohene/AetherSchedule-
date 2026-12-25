"""Platform evolution (Directive 3): native connector models removed.

Deleted: ConnectedAccount, IntegrationErrorLog, Webhook, WebhookDelivery,
CalendarSyncState. ExternalBusyBlock keeps its table (the FastAPI engine's
availability service reads it through aether_shared.tables) but loses the
connector FK — no writer remains, so it stays empty until a marketplace
connector writes it.
"""
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("platform", "0009_devplatform_key_webhook_fields"),
        ("scheduling", "0008_remove_booking_mirror_fields"),
    ]

    operations = [
        migrations.RemoveField(model_name="externalbusyblock", name="account"),
        migrations.DeleteModel(name="CalendarSyncState"),
        migrations.DeleteModel(name="WebhookDelivery"),
        migrations.DeleteModel(name="Webhook"),
        migrations.DeleteModel(name="IntegrationErrorLog"),
        migrations.DeleteModel(name="ConnectedAccount"),
    ]
