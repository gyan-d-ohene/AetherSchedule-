"""DB defaults for the 2.1 platform tables, aligned with
aether_shared.tables server defaults (raw SQL / engine-adjacent inserts)."""
from django.db import migrations
import core.pg_compat  # noqa: E402


class Migration(migrations.Migration):

    dependencies = [
        ("platform", "0005_aetherautonomousaction_aetherautonomousrule_and_more"),
    ]

    operations = [
        core.pg_compat.VendorSQL(
            sql="""
            ALTER TABLE external_busy_blocks
                ALTER COLUMN external_calendar_id SET DEFAULT '',
                ALTER COLUMN external_event_uid SET DEFAULT '',
                ALTER COLUMN title SET DEFAULT '',
                ALTER COLUMN source SET DEFAULT 'google';
            ALTER TABLE connected_accounts
                ALTER COLUMN provider_account_id SET DEFAULT '',
                ALTER COLUMN provider_email SET DEFAULT '',
                ALTER COLUMN display_name SET DEFAULT '',
                ALTER COLUMN scopes SET DEFAULT '[]'::jsonb,
                ALTER COLUMN status SET DEFAULT 'connected',
                ALTER COLUMN last_refresh_error SET DEFAULT '';
            ALTER TABLE calendar_sync_states
                ALTER COLUMN name SET DEFAULT '',
                ALTER COLUMN color SET DEFAULT '#4F46E5',
                ALTER COLUMN sync_cursor SET DEFAULT '',
                ALTER COLUMN watch_channel_id SET DEFAULT '',
                ALTER COLUMN watch_resource SET DEFAULT '',
                ALTER COLUMN last_sync_error SET DEFAULT '';
            ALTER TABLE aether_chat_messages
                ALTER COLUMN content SET DEFAULT '',
                ALTER COLUMN tool_calls SET DEFAULT '[]'::jsonb,
                ALTER COLUMN steps SET DEFAULT '[]'::jsonb;
            ALTER TABLE aether_chat_sessions
                ALTER COLUMN title SET DEFAULT 'New conversation';
            ALTER TABLE aether_autonomous_rules
                ALTER COLUMN config SET DEFAULT '{}'::jsonb;
            ALTER TABLE aether_autonomous_actions
                ALTER COLUMN reason SET DEFAULT '',
                ALTER COLUMN payload SET DEFAULT '{}'::jsonb,
                ALTER COLUMN status SET DEFAULT 'executed',
                ALTER COLUMN undo_payload SET DEFAULT '{}'::jsonb;
            ALTER TABLE whatsapp_sessions
                ALTER COLUMN context SET DEFAULT '{}'::jsonb;
            ALTER TABLE workflow_runs
                ALTER COLUMN step_key SET DEFAULT '',
                ALTER COLUMN channel SET DEFAULT 'email',
                ALTER COLUMN status SET DEFAULT 'scheduled',
                ALTER COLUMN detail SET DEFAULT '';
            ALTER TABLE group_polls
                ALTER COLUMN title SET DEFAULT '',
                ALTER COLUMN participants SET DEFAULT '[]'::jsonb,
                ALTER COLUMN status SET DEFAULT 'open',
                ALTER COLUMN timezone SET DEFAULT 'UTC';
            ALTER TABLE payment_records
                ALTER COLUMN provider_reference SET DEFAULT '',
                ALTER COLUMN purpose SET DEFAULT 'booking',
                ALTER COLUMN fee_charged_cents SET DEFAULT 0,
                ALTER COLUMN refunded_cents SET DEFAULT 0,
                ALTER COLUMN metadata SET DEFAULT '{}'::jsonb;
            ALTER TABLE migration_imports
                ALTER COLUMN source_url SET DEFAULT '',
                ALTER COLUMN warnings SET DEFAULT '[]'::jsonb;
            """,
            reverse_sql="SELECT 1",
        ),
    ]
