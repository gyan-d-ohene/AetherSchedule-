"""Staff workspace models — shift schedules, leave requests, task assignments
and handover notes (directive §13: a dedicated staff experience beyond plain
org membership).

Design notes:
  * Every row is org-scoped: all queries filter by the caller's active
    membership; cross-tenant access is impossible by construction.
  * Approved leave integrates with the EXISTING availability engine: approval
    writes BlockedDate rows for the member (the same model the dashboard uses
    for out-of-office), so the FastAPI slot generator automatically stops
    offering those days. The BlockedDate ids are tracked on the request so a
    later rejection/cancellation removes exactly what it created.
  * Staff tasks may reference a booking (follow-ups, prep work) without
    coupling the booking lifecycle to task state."""
from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models

from aether_shared.utils import utcnow


class Shift(models.Model):
    """A scheduled work window for one member (staff §scheduling: shift
    schedules on top of personal availability)."""

    id = models.BigAutoField(primary_key=True)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="staff_shifts")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="staff_shifts")
    starts_at = models.DateTimeField(db_index=True)
    ends_at = models.DateTimeField()
    note = models.CharField(max_length=300, blank=True, default="")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name="staff_shifts_created")
    created_at = models.DateTimeField(default=utcnow, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "staff_shifts"
        ordering = ("starts_at",)
        constraints = [
            models.CheckConstraint(check=models.Q(ends_at__gt=models.F("starts_at")), name="staff_shifts_valid_range"),
        ]
        indexes = [
            models.Index(fields=["org", "user", "starts_at"], name="staff_shifts_org_user_idx"),
        ]


class LeaveRequest(models.Model):
    """Approved time off (staff §scheduling: leave requests with a manager
    approval workflow). Approval writes BlockedDate rows so real availability
    changes immediately."""

    KINDS = (
        ("vacation", "vacation"), ("sick", "sick"), ("personal", "personal"),
        ("training", "training"), ("other", "other"),
    )
    STATUSES = ("pending", "approved", "rejected", "cancelled")

    id = models.BigAutoField(primary_key=True)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="staff_leave_requests")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="staff_leave_requests")
    kind = models.CharField(max_length=16, choices=KINDS, default="vacation")
    start_date = models.DateField(db_index=True)
    end_date = models.DateField()
    status = models.CharField(max_length=12, choices=[(s, s) for s in STATUSES], default="pending", db_index=True)
    reason = models.CharField(max_length=500, blank=True, default="")
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                 on_delete=models.SET_NULL, related_name="staff_leave_reviews")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.CharField(max_length=500, blank=True, default="")
    blocked_date_ids = models.JSONField(default=list, blank=True,
                                        help_text="BlockedDate rows created on approval (removed on cancel).")
    created_at = models.DateTimeField(default=utcnow, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "staff_leave_requests"
        ordering = ("-created_at",)
        constraints = [
            models.CheckConstraint(check=models.Q(end_date__gte=models.F("start_date")), name="staff_leave_valid_range"),
        ]
        indexes = [
            models.Index(fields=["org", "status"], name="staff_leave_org_status_idx"),
        ]


class StaffTask(models.Model):
    """Task assignments and shared checklists (staff §collaboration)."""

    STATUSES = ("todo", "in_progress", "done", "cancelled")
    PRIORITIES = ("low", "normal", "high")

    id = models.BigAutoField(primary_key=True)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="staff_tasks")
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True, default="")
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name="staff_tasks")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name="staff_tasks_created")
    booking = models.ForeignKey("scheduling.Booking", null=True, blank=True,
                                on_delete=models.SET_NULL, related_name="staff_tasks")
    priority = models.CharField(max_length=8, choices=[(p, p) for p in PRIORITIES], default="normal")
    status = models.CharField(max_length=12, choices=[(s, s) for s in STATUSES], default="todo", db_index=True)
    due_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=utcnow, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "staff_tasks"
        ordering = ("due_at", "-created_at")
        indexes = [
            models.Index(fields=["org", "status"], name="staff_tasks_org_status_idx"),
            models.Index(fields=["assigned_to", "status"], name="staff_tasks_assignee_idx"),
        ]


class HandoverNote(models.Model):
    """Shift handover / team notes (staff §collaboration: shift handover
    notes). Append-only from the API perspective — edits are forbidden,
    corrections are posted as new notes."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="staff_handover_notes")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="staff_handover_notes")
    shift = models.ForeignKey(Shift, null=True, blank=True, on_delete=models.SET_NULL, related_name="handover_notes")
    body = models.TextField()
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "staff_handover_notes"
        ordering = ("-created_at",)
