"""Add operator_role to User — the new differentiated console permission model.

Two console roles replace the old single is_platform_admin flag:
  * superadmin — full platform control (env dashboard, system settings,
    operators management, impersonation, destructive actions)
  * operator   — day-to-day support (users, orgs, bookings, audit,
    moderation) with read-only system surfaces

See apps/control/permissions.py for the scope map.
"""
from django.db import migrations, models
import core.pg_compat  # noqa: E402


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0005_alter_user_tz_source"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="operator_role",
            field=models.CharField(
                choices=[("superadmin", "superadmin"), ("operator", "operator")],
                db_index=True, default="operator", max_length=16,
                help_text="Control-plane role. Only meaningful when is_platform_admin=True."),
        ),
        # Existing platform staff keep full access: promote them to superadmin.
        core.pg_compat.VendorSQL(
            sql="UPDATE users SET operator_role = 'superadmin' WHERE is_platform_admin = TRUE;",
            reverse_sql=migrations.RunSQL.noop,
        ),
    ]
