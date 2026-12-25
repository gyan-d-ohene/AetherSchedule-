"""Merge the two parallel 0002 leaves (cc_vault schema + CCRun.kind alter)."""
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("customer_close", "0002_alter_ccrun_kind"),
        ("customer_close", "0002_cc_vault_schema"),
    ]

    operations = []
