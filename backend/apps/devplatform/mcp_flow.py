"""MCP connector flow helpers: audit trail, confirmation policy, quiet hours.

Every agent action is logged with its connector ID (feature 41: audit trail /
attribution). The 'confirm before booking' policy (feature 63) works by
issuing a short-lived confirmation token on the first create intent; the
caller retries with `confirmation_token` to actually execute.
"""
from __future__ import annotations

import secrets

from aether_shared.utils import hash_token, utcnow

from apps.devplatform.models import McpActionLog, PendingConfirmation


def record_mcp_action(ctx, action: str, *, booking_id: str = "", payload: dict | None = None,
                      result_status: str = "ok", error_code: str = "") -> None:
    if ctx.actor != "connector" or ctx.connector_row is None:
        return
    try:
        McpActionLog.objects.create(
            connector=ctx.connector_row, action=action[:64], booking_id=booking_id[:64],
            payload=payload or {}, result_status=result_status, error_code=error_code[:64],
        )
        if action == "create_booking" and result_status == "ok":
            type(ctx.connector_row).objects.filter(id=ctx.connector_row.id).update(
                bookings_created=ctx.connector_row.bookings_created + 1)
    except Exception:  # noqa: BLE001
        pass


def connector_confirmation_required(ctx) -> bool:
    return bool(ctx.connector_row is not None and ctx.connector_row.require_confirmation)


def issue_confirmation_token(ctx, intent: dict) -> str:
    raw = secrets.token_urlsafe(24)
    PendingConfirmation.objects.create(
        connector=ctx.connector_row, intent=intent, token_hash=hash_token(raw),
        expires_at=utcnow() + _ttl(ctx),
    )
    return raw


def consume_confirmation_token(ctx, token: str) -> dict | None:
    """Returns the stored intent when the token is valid and unconsumed."""
    from django.utils import timezone as dj_tz

    if not token:
        return None
    row = PendingConfirmation.objects.filter(connector=ctx.connector_row, token_hash=hash_token(token)).first()
    if not row or row.consumed_at or (row.expires_at and row.expires_at.timestamp() < utcnow().timestamp()):
        return None
    row.consumed_at = utcnow()
    row.save(update_fields=["consumed_at"])
    return row.intent or {}


def _ttl(ctx):
    from datetime import timedelta

    minutes = max(1, int(getattr(ctx.connector_row, "confirmation_timeout_minutes", 15) or 15))
    return timedelta(minutes=minutes)
