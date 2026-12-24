"""Operator control-plane tables (console-only).

  control_saved_reports — BI report definitions
  control_ai_threads / control_ai_messages — AI chat history
  control_ai_actions — AI-proposed actions with approval lifecycle
"""
import uuid

from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="ControlSavedReport",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("name", models.CharField(max_length=160)),
                ("report_type", models.CharField(max_length=32)),
                ("range_days", models.PositiveIntegerField(default=30)),
                ("filters", models.JSONField(blank=True, default=dict)),
                ("format", models.CharField(choices=[("json", "json"), ("csv", "csv")], default="json", max_length=8)),
                ("created_by", models.ForeignKey(null=True, on_delete=models.SET_NULL, related_name="+", to="accounts.user")),
                ("last_run_at", models.DateTimeField(blank=True, null=True)),
                ("last_row_count", models.IntegerField(default=0)),
                ("created_at", models.DateTimeField(editable=False)),
            ],
            options={"ordering": ["-created_at"], "db_table": "control_saved_reports"},
        ),
        migrations.CreateModel(
            name="ControlAiThread",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("title", models.CharField(default="New conversation", max_length=200)),
                ("created_by", models.ForeignKey(null=True, on_delete=models.SET_NULL, related_name="+", to="accounts.user")),
                ("created_at", models.DateTimeField(editable=False)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["-updated_at"], "db_table": "control_ai_threads"},
        ),
        migrations.CreateModel(
            name="ControlAiMessage",
            fields=[
                ("id", models.BigAutoField(primary_key=True)),
                ("role", models.CharField(choices=[("user", "user"), ("assistant", "assistant"), ("tool", "tool"), ("system", "system")], max_length=12)),
                ("content", models.TextField(blank=True, default="")),
                ("tool_name", models.CharField(blank=True, default="", max_length=64)),
                ("tool_payload", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(editable=False)),
                ("thread", models.ForeignKey(on_delete=models.CASCADE, related_name="messages", to="control.controlaithread")),
            ],
            options={"ordering": ["id"], "db_table": "control_ai_messages"},
        ),
        migrations.CreateModel(
            name="ControlAiAction",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("kind", models.CharField(max_length=48)),
                ("risk", models.PositiveSmallIntegerField(default=1)),
                ("status", models.CharField(choices=[("proposed", "proposed"), ("executed", "executed"), ("rejected", "rejected"), ("failed", "failed"), ("expired", "expired")], default="proposed", max_length=12)),
                ("arguments", models.JSONField(default=dict)),
                ("result", models.JSONField(blank=True, default=dict)),
                ("rationale", models.TextField(blank=True, default="")),
                ("proposed_by", models.CharField(default="ai", max_length=64)),
                ("decided_at", models.DateTimeField(blank=True, null=True)),
                ("executed_at", models.DateTimeField(blank=True, null=True)),
                ("error", models.TextField(blank=True, default="")),
                ("created_at", models.DateTimeField(editable=False)),
                ("thread", models.ForeignKey(blank=True, null=True, on_delete=models.SET_NULL, related_name="actions", to="control.controlaithread")),
                ("decided_by", models.ForeignKey(blank=True, null=True, on_delete=models.SET_NULL, related_name="+", to="accounts.user")),
            ],
            options={
                "ordering": ["-created_at"],
                "db_table": "control_ai_actions",
                "indexes": [models.Index(fields=["status", "created_at"], name="ctl_ai_actions_status_idx")],
            },
        ),
    ]
