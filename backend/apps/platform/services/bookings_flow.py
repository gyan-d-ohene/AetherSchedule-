"""Booking lifecycle helpers used by autonomous cancellation recovery.

The rebooking helper restores a cancelled booking when the underlying slot
remains available. Payment collection and payment-state transitions are owned
by configured integration workflows rather than this module.
"""
from __future__ import annotations

from django.conf import settings


def rebook_cancelled_booking(undo: dict) -> bool:
    """One-click undo for cancellations: rebook at the original time."""
    booking_id = undo.get("booking_id")
    starts_at = undo.get("starts_at")
    if not booking_id or not starts_at:
        return False
    from apps.scheduling.models import Booking

    booking = Booking.objects.filter(id=booking_id, status="cancelled").first()
    if not booking:
        return False
    from core.engine_client import engine_request

    payload = {"start": starts_at, "attendee": {"name": booking.attendee_name, "email": booking.attendee_email,
                                                "timezone": booking.attendee_timezone}}
    try:
        data = engine_request("POST", "/bookings", json_body=payload)
        new_id = (data.get("booking") or {}).get("id")
        return bool(new_id)
    except Exception:  # noqa: BLE001 — the slot may have been taken; undo honestly fails
        return False


def _site_url() -> str:
    return settings.SITE_URL
