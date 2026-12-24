"""Audit trail helpers — one immutable row per privileged action."""
from __future__ import annotations

from typing import Any

from aether_shared.net import client_ip
from aether_shared.utils import utcnow


def _request_meta(request) -> tuple[str | None, str]:
    """(ip, user_agent). user_agent is always a string: audit_logs.user_agent
    is NOT NULL and requests without a UA header (internal calls, test client)
    must not insert NULL. ip is a validated IP literal or None — a raw
    X-Forwarded-For list used to crash the inet column insert."""
    if request is None:
        return None, ""
    ip = client_ip(request) or None
    ua = (request.META.get("HTTP_USER_AGENT") if hasattr(request, "META") else "") or ""
    ua = str(ua)[:400]
    return ip, ua


def audit(
    action: str,
    *,
    actor_id: str | None = None,
    org_id: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    metadata: dict[str, Any] | None = None,
    request=None,
) -> None:
    from apps.platform.models import AuditLog

    ip, ua = _request_meta(request)
    AuditLog.objects.create(
        org_id=org_id,
        actor_user_id=actor_id,
        action=action,
        target_type=target_type or "",  # NOT NULL columns — None must map to ""
        target_id=target_id or "",
        metadata=metadata or {},
        ip=ip,
        user_agent=ua,
    )


def security_event(
    event_type: str,
    *,
    actor_id: str | None = None,
    org_id: str | None = None,
    target_id: str | None = None,
    metadata: dict[str, Any] | None = None,
    request=None,
    severity: str = "info",
) -> None:
    """Security-relevant events also land in audit_logs for one searchable trail."""
    meta = dict(metadata or {})
    meta["severity"] = severity
    meta["event_type"] = event_type
    audit(
        "security.event",
        actor_id=actor_id,
        org_id=org_id,
        target_type="security_event",
        target_id=target_id,
        metadata=meta,
        request=request,
    )


def user_event(
    user_id: str,
    action: str,
    *,
    metadata: dict[str, Any] | None = None,
    request=None,
) -> None:
    from apps.accounts.models import UserAuditEvent

    ip, ua = _request_meta(request)
    UserAuditEvent.objects.create(
        user_id=user_id,
        action=action,
        metadata=metadata or {},
        ip=ip,
        user_agent=ua,
    )


def prune_audit_logs(retention_days: int) -> int:
    from django.db.models import F
    from django.utils import timezone

    from apps.platform.models import AuditLog

    cutoff = utcnow() - timezone.timedelta(days=retention_days)
    deleted, _ = AuditLog.objects.filter(created_at__lt=cutoff).delete()
    return deleted
