"""Create the isolated cc_vault schema + tables (dialect-aware).

On PostgreSQL everything lands in the dedicated ``cc_vault`` schema (created
also by infra/postgres/init/01-cc-vault.sql for fresh volumes; this migration
is the code-owned guarantee so existing databases get the schema too, plus
best-effort hardening grants). On the SQLite CI path the same tables flatten
to cc_vault_<name> so the whole test-suite exercises identical code paths.

The vault models are managed=False — Django records their state but never
emits DDL; this migration owns the physical tables.
"""
from __future__ import annotations

from django.db import migrations


def create_vault(apps, schema_editor):
    from apps.customer_close.services import vault_access

    vault_access.ensure_schema()
    vendor = schema_editor.connection.vendor
    if vendor == "postgresql":
        # harden: the vault is code-access-only; application role keeps full
        # rights (it IS the trusted gateway), PUBLIC loses them.
        from django.db import connection

        with connection.cursor() as cur:
            cur.execute('REVOKE ALL ON SCHEMA "cc_vault" FROM PUBLIC')
            cur.execute('GRANT USAGE ON SCHEMA "cc_vault" TO "aether"')
            cur.execute('GRANT ALL ON ALL TABLES IN SCHEMA "cc_vault" TO "aether"')


def drop_vault(apps, schema_editor):
    # reversible in dev only; production vault data must never be dropped by a
    # migration rollback, so the reverse is a deliberate no-op.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("customer_close", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(create_vault, drop_vault),
    ]
