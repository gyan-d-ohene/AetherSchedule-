"""Waitlist endpoints (customer side).

Promotion runs on the Django/Celery side; the engine signs claim offers
(booking_service.sign_waitlist_offer) and verifies them at claim time.
Joining is protected like every public write: ALTCHA human check + per-IP
rate limit. All service failures propagate as BookingError and are rendered
by the app-level handler ({"error": {"code", "message", "details"}}).
"""
from fastapi import APIRouter, Request

from app.schemas import WaitlistIn
from app.services import booking_service as bs
from app.services.booking_service import BookingError
from app.services.rate_limit import limit_ip, redis_sync

router = APIRouter()

RATE_LIMIT = 10          # per-IP writes per window
RATE_WINDOW_SECONDS = 60


@router.post("/waitlist")
def join_waitlist(payload: WaitlistIn, request: Request):
    """Join an event waitlist. Queue position is server-computed FIFO — the
    client cannot influence priority."""
    if not limit_ip(request, "waitlist_join", RATE_LIMIT, RATE_WINDOW_SECONDS):
        raise BookingError(429, "rate_limited", "Too many requests — try again shortly.")
    try:
        from aether_shared.altcha import AltchaError, require_solved

        require_solved(payload.altcha, redis_sync())
    except AltchaError as exc:
        raise BookingError(exc.status, exc.code, exc.message)
    return bs.join_waitlist_sync(payload.model_dump(exclude={"altcha"}))


@router.get("/waitlist/{entry_id}")
def waitlist_position(entry_id: str):
    return bs.waitlist_position_sync(entry_id)


@router.delete("/waitlist/{entry_id}")
def cancel_waitlist(entry_id: str):
    return bs.cancel_waitlist_sync(entry_id)
