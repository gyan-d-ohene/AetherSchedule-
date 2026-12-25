"""Platform evolution: native calendar connectors removed (Directive 3).

Booking.mirror_account / mirror_event_id backed the native calendar
write-back mirror; calendar connectivity is now delivered exclusively by
marketplace connectors.
"""
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("scheduling", "0007_alter_eventtype_payment_provider"),
    ]

    operations = [
        migrations.RemoveField(model_name="booking", name="mirror_account"),
        migrations.RemoveField(model_name="booking", name="mirror_event_id"),
    ]
