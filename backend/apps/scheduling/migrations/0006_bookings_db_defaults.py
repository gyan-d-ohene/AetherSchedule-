"""Booking-side DB defaults aligned with aether_shared.tables so the engine's
SQLAlchemy inserts (tests + hold path) omit columns safely."""
from django.db import migrations
import core.pg_compat  # noqa: E402


class Migration(migrations.Migration):

    dependencies = [
        ("scheduling", "0005_event_type_db_defaults"),
    ]

    operations = [
        core.pg_compat.VendorSQL(
            sql="""
            ALTER TABLE bookings
                ALTER COLUMN mirror_event_id SET DEFAULT '',
                ALTER COLUMN internal_notes SET DEFAULT '',
                ALTER COLUMN management_token_hash SET DEFAULT '',
                ALTER COLUMN cancellation_reason SET DEFAULT '',
                ALTER COLUMN attendee_phone SET DEFAULT '',
                ALTER COLUMN attendee_timezone SET DEFAULT 'UTC',
                ALTER COLUMN reminder_offsets_sent SET DEFAULT '[]'::jsonb;
            ALTER TABLE waitlist_entries
                ALTER COLUMN attendee_phone SET DEFAULT '';
            ALTER TABLE availability_schedules
                ALTER COLUMN name SET DEFAULT 'Working hours',
                ALTER COLUMN timezone SET DEFAULT 'UTC';
            """,
            reverse_sql="""
            ALTER TABLE bookings
                ALTER COLUMN mirror_event_id DROP DEFAULT,
                ALTER COLUMN internal_notes DROP DEFAULT,
                ALTER COLUMN management_token_hash DROP DEFAULT,
                ALTER COLUMN cancellation_reason DROP DEFAULT,
                ALTER COLUMN attendee_phone DROP DEFAULT,
                ALTER COLUMN attendee_timezone DROP DEFAULT,
                ALTER COLUMN reminder_offsets_sent DROP DEFAULT;
            ALTER TABLE waitlist_entries
                ALTER COLUMN attendee_phone DROP DEFAULT;
            ALTER TABLE availability_schedules
                ALTER COLUMN name DROP DEFAULT,
                ALTER COLUMN timezone DROP DEFAULT;
            """,
        ),
    ]
