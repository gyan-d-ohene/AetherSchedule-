"""Operator control-plane models. These tables back the operator surfaces of the
hardened Django administrator panel (apps.control.admin_site). They are
admin-managed only: mutable through the permission-gated admin views (and the
AI service), never through the public API.

  ControlSavedReport — BI report definitions saved by operators
  ControlAiThread / ControlAiMessage — AI chat threads (persisted, auditable)
  ControlAiAction    — every AI-proposed mutating action with approval state
"""
from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models

from aether_shared.utils import utcnow


class ControlSavedReport(models.Model):
    """Saved BI report definition (metric + range + filters + format)."""

    FORMATS = (("json", "json"), ("csv", "csv"))

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=160)
    report_type = models.CharField(max_length=32)      # metric registry key
    range_days = models.PositiveIntegerField(default=30)
    filters = models.JSONField(default=dict, blank=True)
    format = models.CharField(max_length=8, choices=FORMATS, default="json")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_row_count = models.IntegerField(default=0)
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "control_saved_reports"
        ordering = ["-created_at"]


class ControlAiThread(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=200, default="New conversation")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(default=utcnow, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "control_ai_threads"
        ordering = ["-updated_at"]


class ControlAiMessage(models.Model):
    ROLES = (("user", "user"), ("assistant", "assistant"), ("tool", "tool"), ("system", "system"))

    id = models.BigAutoField(primary_key=True)
    thread = models.ForeignKey(ControlAiThread, on_delete=models.CASCADE, related_name="messages")
    role = models.CharField(max_length=12, choices=ROLES)
    content = models.TextField(blank=True, default="")
    tool_name = models.CharField(max_length=64, blank=True, default="")
    tool_payload = models.JSONField(default=dict, blank=True)   # tool args / result
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "control_ai_messages"
        ordering = ["id"]


class ControlAiAction(models.Model):
    """An AI-proposed mutating operation.

    Lifecycle: proposed → (approved → executed | rejected | failed | expired)
    ``risk``: 1 = reversible / low blast radius, 2 = disruptive,
              3 = organisation-wide suspension (highest).
    Autonomous mode executes actions with risk <= auto_approve_max_risk
    immediately; everything else queues for operator approval.
    """

    STATUSES = (
        ("proposed", "proposed"), ("executed", "executed"),
        ("rejected", "rejected"), ("failed", "failed"), ("expired", "expired"),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=48)
    risk = models.PositiveSmallIntegerField(default=1)
    status = models.CharField(max_length=12, choices=STATUSES, default="proposed")
    arguments = models.JSONField(default=dict)
    result = models.JSONField(default=dict, blank=True)
    rationale = models.TextField(blank=True, default="")        # why the AI proposed it
    thread = models.ForeignKey(ControlAiThread, null=True, blank=True, on_delete=models.SET_NULL, related_name="actions")
    proposed_by = models.CharField(max_length=64, default="ai")  # "ai" | user id
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    executed_at = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "control_ai_actions"
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["status", "created_at"], name="ctl_ai_actions_status_idx")]
