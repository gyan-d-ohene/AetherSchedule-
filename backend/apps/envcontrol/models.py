"""Runtime configuration control-plane models.

The shared package (aether_shared.runtime_config) reads/writes these tables
with SQLAlchemy for the engine and workers; Django owns the schema.

  RuntimeConfig     every operational key (values encrypted when secret)
  SystemState       master kill, granular surfaces, maintenance message
  SurfaceSwitch     granular surface registry with danger levels
  ConfigAuditLog    every toggle / key change / kill / rotation
  UiStateSnapshot   pre-rotation UI state for exact restoration (Redis TTL'd
                    hot copy + a durable row here for post-mortems)
"""
from __future__ import annotations

import uuid

from django.db import models

from aether_shared.utils import utcnow


class RuntimeConfig(models.Model):
    key = models.CharField(max_length=128, primary_key=True)
    value_json = models.JSONField(null=True, blank=True)
    value_enc = models.TextField(null=True, blank=True)
    is_secret = models.BooleanField(default=False)
    category = models.CharField(max_length=48, default="general")
    description = models.TextField(default="", blank=True)
    updated_by = models.CharField(max_length=128, default="system")
    updated_at = models.DateTimeField(default=utcnow)
    version = models.BigIntegerField(default=1)

    class Meta:
        db_table = "aether_runtime_config"


class SystemState(models.Model):
    id = models.SmallIntegerField(primary_key=True, default=1)
    master_kill = models.BooleanField(default=True, help_text="SYSTEM_ACTIVE=false — dormant boot")
    kill_all = models.BooleanField(default=False, help_text="Full shutdown incl. operator console")
    surfaces_json = models.JSONField(default=dict)
    maintenance_message = models.TextField(default="", blank=True)
    setup_mode = models.BooleanField(default=True)
    config_version = models.BigIntegerField(default=1)
    updated_at = models.DateTimeField(default=utcnow)

    class Meta:
        db_table = "aether_system_state"


class SurfaceSwitch(models.Model):
    DANGER = (("low", "low"), ("medium", "medium"), ("high", "high"), ("critical", "critical"))

    name = models.CharField(max_length=48, primary_key=True)
    label = models.CharField(max_length=120)
    default_value = models.BooleanField(default=False)
    danger_level = models.CharField(max_length=12, choices=DANGER, default="medium")
    dependencies = models.JSONField(default=list, blank=True)
    order = models.PositiveSmallIntegerField(default=100)

    class Meta:
        db_table = "aether_surface_switch"
        ordering = ["order"]


class ConfigAuditLog(models.Model):
    ACTIONS = (
        ("config.update", "config.update"), ("config.delete", "config.delete"),
        ("state.toggle", "state.toggle"), ("surface.toggle", "surface.toggle"),
        ("config.test", "config.test"), ("bootstrap.generate", "bootstrap.generate"),
        ("rotation.run", "rotation.run"), ("rotation.schedule", "rotation.schedule"),
        ("kill.master", "kill.master"), ("kill.all", "kill.all"),
        ("unlock.emergency", "unlock.emergency"), ("setup.complete", "setup.complete"),
    )
    id = models.BigAutoField(primary_key=True)
    actor = models.CharField(max_length=128, default="system")
    action_type = models.CharField(max_length=32, choices=ACTIONS)
    key = models.CharField(max_length=160, blank=True, default="")
    old_masked = models.TextField(blank=True, default="")
    new_masked = models.TextField(blank=True, default="")
    reason = models.TextField(blank=True, default="")
    ip = models.GenericIPAddressField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    timestamp = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "aether_config_audit_log"
        ordering = ["-timestamp"]


class UiStateSnapshot(models.Model):
    """Durable copy of the pre-rotation UI snapshot (the hot copy lives in
    Redis keyed by session_id with a short TTL; this row is the audit trail
    and the fallback source if Redis flushed)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user_id = models.CharField(max_length=64)
    session_id = models.CharField(max_length=64)
    snapshot = models.JSONField(default=dict)
    restored_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "aether_ui_state_snapshots"
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user_id", "session_id"], name="ui_snapshot_user_sess_idx")]
