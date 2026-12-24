"""Celery tasks for org data retention.

Registered under the task name "platform.prune_user_audit_events" (the beat
entry "security-user-audit-retention" in config/celery.py runs it daily at
03:30). Defining a platform.* named task in the orgs app is intentional —
the task-name string is the contract; the owning app only needs to be in
INSTALLED_APPS for autodiscovery to pick the module up.
"""
from __future__ import annotations

import logging

from celery import shared_task

log = logging.getLogger("aether.orgs")


@shared_task(name="platform.prune_user_audit_events")
def prune_user_audit_events() -> dict:
    """Apply every org's retention policy.

    For each non-deleted organization: AuditLog rows older than the org's
    audit_retention_days and the UserAuditEvent rows of its active members
    older than data_retention_days (0 = keep forever) are deleted; per-org
    and total counts are logged. An org whose prune fails is skipped so one
    broken org cannot abort the whole sweep."""
    from apps.orgs.models import Organization
    from apps.orgs.services import prune_expired_data

    totals = {"orgs": 0, "audit_logs": 0, "user_audit_events": 0}
    for org in Organization.objects.filter(deleted_at__isnull=True).iterator():
        try:
            counts = prune_expired_data(org)
        except Exception:  # noqa: BLE001 — one org must not abort the sweep
            log.exception("retention prune failed for org %s", org.slug)
            continue
        totals["orgs"] += 1
        totals["audit_logs"] += counts["audit_logs"]
        totals["user_audit_events"] += counts["user_audit_events"]
        if counts["audit_logs"] or counts["user_audit_events"]:
            log.info(
                "retention prune org=%s audit_logs=%s user_audit_events=%s",
                org.slug, counts["audit_logs"], counts["user_audit_events"],
            )
    log.info("retention prune complete: %s", totals)
    return totals
