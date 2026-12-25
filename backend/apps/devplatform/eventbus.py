"""Internal event bus — post-marketplace replacement for the removed
developer webhook dispatcher (Directive 3). Events are recorded on the
platform audit trail; delivery to EXTERNAL systems is now the job of
marketplace connectors (third-party Docker products), not native webhooks.
"""
from __future__ import annotations

import logging

log = logging.getLogger("aether.dev.eventbus")


def emit_event(org, event: str, payload: dict, *, mode: str = "live") -> None:
    """Record a platform event. Kept async-cheap: audit row only, no fan-out."""
    try:
        from apps.platform.models import AuditLog

        AuditLog.objects.create(
            action=f"event.{event}",
            org=org,
            actor_user=None,
            target_type="platform_event",
            target_id=str(payload.get("booking_id") or payload.get("id") or "")[:64],
            metadata={"mode": mode, "event": event, "payload": payload},
        )
    except Exception:  # noqa: BLE001 — event emission must never break a flow
        log.exception("event emit failed: %s", event)
