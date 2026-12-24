"""envcontrol schema + dormant-boot seed: every switch OFF, only the operator
console reachable for first-run setup, master kill ON."""
from __future__ import annotations

from django.db import migrations, models

SURFACES = [
    ("public_site", "Public site", False, "medium", 10),
    ("host_app", "Host app (host dashboard)", False, "medium", 20),
    ("api", "Public API (Django + engine)", False, "high", 30),
    ("operator_console", "Operator console", True, "critical", 40),
    ("admin", "Django admin", False, "high", 50),
    ("webhooks", "Inbound webhooks", False, "medium", 60),
    ("workers", "Background jobs (Celery)", False, "medium", 70),
    ("payments", "Payments (Paystack)", False, "high", 80),
    ("notifications", "Notifications (email/SMS/WhatsApp)", False, "low", 90),
    ("registration", "Open registration", False, "high", 100),
]


class Migration(migrations.Migration):

    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="RuntimeConfig",
            fields=[
                ("key", models.CharField(max_length=128, primary_key=True, serialize=False)),
                ("value_json", models.JSONField(blank=True, null=True)),
                ("value_enc", models.TextField(blank=True, null=True)),
                ("is_secret", models.BooleanField(default=False)),
                ("category", models.CharField(default="general", max_length=48)),
                ("description", models.TextField(blank=True, default="")),
                ("updated_by", models.CharField(default="system", max_length=128)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("version", models.BigIntegerField(default=1)),
            ],
            options={"db_table": "aether_runtime_config"},
        ),
        migrations.CreateModel(
            name="SystemState",
            fields=[
                ("id", models.SmallIntegerField(default=1, primary_key=True, serialize=False)),
                ("master_kill", models.BooleanField(
                    default=True, help_text="SYSTEM_ACTIVE=false — dormant boot")),
                ("kill_all", models.BooleanField(
                    default=False, help_text="Full shutdown incl. operator console")),
                ("surfaces_json", models.JSONField(default=dict)),
                ("maintenance_message", models.TextField(blank=True, default="")),
                ("setup_mode", models.BooleanField(default=True)),
                ("config_version", models.BigIntegerField(default=1)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"db_table": "aether_system_state"},
        ),
        migrations.CreateModel(
            name="SurfaceSwitch",
            fields=[
                ("name", models.CharField(max_length=48, primary_key=True, serialize=False)),
                ("label", models.CharField(max_length=120)),
                ("default_value", models.BooleanField(default=False)),
                ("danger_level", models.CharField(
                    choices=[("low", "low"), ("medium", "medium"),
                             ("high", "high"), ("critical", "critical")],
                    default="medium", max_length=12)),
                ("dependencies", models.JSONField(blank=True, default=list)),
                ("order", models.PositiveSmallIntegerField(default=100)),
            ],
            options={"db_table": "aether_surface_switch", "ordering": ["order"]},
        ),
        migrations.CreateModel(
            name="ConfigAuditLog",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                ("actor", models.CharField(default="system", max_length=128)),
                ("action_type", models.CharField(max_length=32)),
                ("key", models.CharField(blank=True, default="", max_length=160)),
                ("old_masked", models.TextField(blank=True, default="")),
                ("new_masked", models.TextField(blank=True, default="")),
                ("reason", models.TextField(blank=True, default="")),
                ("ip", models.GenericIPAddressField(blank=True, null=True)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("timestamp", models.DateTimeField(auto_now_add=True)),
            ],
            options={"db_table": "aether_config_audit_log", "ordering": ["-timestamp"]},
        ),
        migrations.CreateModel(
            name="UiStateSnapshot",
            fields=[
                ("id", models.UUIDField(default=models.UUIDField(
                    unique=True, editable=False), primary_key=True, serialize=False)),
                ("user_id", models.CharField(max_length=64)),
                ("session_id", models.CharField(max_length=64)),
                ("snapshot", models.JSONField(default=dict)),
                ("restored_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "db_table": "aether_ui_state_snapshots", "ordering": ["-created_at"],
            },
        ),
        migrations.AddIndex(
            model_name="uistatesnapshot",
            index=models.Index(fields=["user_id", "session_id"],
                               name="ui_snapshot_user_sess_idx"),
        ),
        migrations.RunPython(
            lambda apps, _ed: (
                [
                    apps.get_model("envcontrol", "SurfaceSwitch").objects.get_or_create(
                        name=name,
                        defaults={"label": label, "default_value": default,
                                  "danger_level": danger, "order": order},
                    )
                    for name, label, default, danger, order in SURFACES
                ],
                apps.get_model("envcontrol", "SystemState").objects.get_or_create(
                    id=1,
                    defaults={
                        "master_kill": True, "kill_all": False, "setup_mode": True,
                        "surfaces_json": {n: d for n, _, d, _, _ in SURFACES},
                        "maintenance_message":
                            "AetherSchedule is being set up. Please check back shortly.",
                        "config_version": 1,
                    },
                ),
            ),
            lambda apps, _ed: apps.get_model("envcontrol", "SurfaceSwitch").objects.all().delete(),
        ),
    ]
