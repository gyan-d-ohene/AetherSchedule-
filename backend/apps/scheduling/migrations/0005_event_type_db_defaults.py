"""Align database defaults on event_types with the SQLAlchemy mirror
(aether_shared.tables). The engine (and engine test fixtures) insert rows
omitting columns that carry app-level defaults in Django; PostgreSQL needs
matching table defaults so those inserts stay valid."""
from django.db import migrations
import core.pg_compat  # noqa: E402


class Migration(migrations.Migration):

    dependencies = [
        ("scheduling", "0004_remove_booking_bookings_host_no_overlap_and_more"),
    ]

    operations = [
        core.pg_compat.VendorSQL(
            sql="""
            ALTER TABLE event_types
                ALTER COLUMN mode SET DEFAULT 'single',
                ALTER COLUMN video_provider SET DEFAULT 'none',
                ALTER COLUMN price_cents SET DEFAULT 0,
                ALTER COLUMN currency SET DEFAULT 'USD',
                ALTER COLUMN payment_provider SET DEFAULT 'none',
                ALTER COLUMN cancellation_policy SET DEFAULT '[]'::jsonb,
                ALTER COLUMN is_managed_template SET DEFAULT false;

            """,
            reverse_sql="""
            ALTER TABLE event_types
                ALTER COLUMN mode DROP DEFAULT,
                ALTER COLUMN video_provider DROP DEFAULT,
                ALTER COLUMN price_cents DROP DEFAULT,
                ALTER COLUMN currency DROP DEFAULT,
                ALTER COLUMN payment_provider DROP DEFAULT,
                ALTER COLUMN cancellation_policy DROP DEFAULT,
                ALTER COLUMN is_managed_template DROP DEFAULT;
            """,
        ),
    ]
