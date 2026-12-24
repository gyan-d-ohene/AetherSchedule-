"""Booking endpoints: holds, create (idempotent + concurrency-safe), guest
management via signed tokens, host-side actions, no-show risk.

Error shape: every service failure is raised as BookingError and rendered by
the app-level handler as {"error": {"code", "message", "details"}} — routers
never re-wrap it.

Management access accepts the guest token EITHER as `?t=` (ICS-style links
embed the token in the URL — that is by design) OR as
`Authorization: Bearer <token>` (preferred when both are present; links still
work because ?t= remains supported).
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select

from aether_shared.tables import bookings, waitlist_entries

from app.config import get_settings
from app.db import get_session_factory
from app.deps import AuthCtx, auth_user_strict, optional_user, verify_management_token
from app.schemas import BookingIn, CancelIn, HoldIn, RescheduleIn, WaitlistClaimIn
from app.services import booking_service as bs
from app.services.booking_service import BookingError
from app.services.locks import LockNotAcquired, booking_locks
from app.services.rate_limit import limit_ip, redis_sync

router = APIRouter()

RATE_LIMIT = 10          # per-IP writes per window
RATE_WINDOW_SECONDS = 60


def _resolve_booking_access(booking_id: str, token: str | None, ctx: AuthCtx | None,
                            authorization: str | None = None) -> None:
    """Guest signed token (?t= or Authorization: Bearer) OR host/platform user."""
    # Authorization header wins over the query param when both are present
    header_token = None
    if authorization and authorization[:7].lower() == "bearer ":
        header_token = authorization[7:].strip()
    for candidate in (header_token, token):
        if candidate:
            bid = verify_management_token(candidate)
            if bid == booking_id:
                return
    if ctx and ctx.kind == "user":
        s = get_session_factory()()
        try:
            row = s.execute(select(bookings.c.host_user_id).where(bookings.c.id == booking_id)).scalar()
            if row and str(row) == ctx.user_id:
                return
            if ctx.is_platform_admin:
                return
        finally:
            s.close()
    raise BookingError(403, "not_allowed", "Not allowed to manage this booking.")


@router.post("/holds")
def create_hold(payload: HoldIn, request: Request):
    """Two-phase hold-and-confirm: reserve a slot for TTL minutes.

    Protected like every public write: ALTCHA proof-of-work (consumed
    single-shot) + per-IP rate limit. No idempotency-key parameter: holds are
    naturally short-lived and expiry is the dedupe mechanism."""
    if not limit_ip(request, "holds", RATE_LIMIT, RATE_WINDOW_SECONDS):
        raise BookingError(429, "rate_limited", "Too many hold attempts — try again shortly.")
    try:
        from aether_shared.altcha import AltchaError, require_solved

        require_solved(payload.altcha, redis_sync())
    except AltchaError as exc:
        raise BookingError(exc.status, exc.code, exc.message)
    return bs.create_hold_sync(payload.model_dump(exclude={"altcha"}), get_settings().hold_ttl_minutes)


@router.post("/bookings")
async def create_booking(payload: BookingIn, request: Request):
    """Create a booking. Idempotency key dedupes duplicate submits (scoped to
    the event type); Redis lock + DB exclusion constraint prevent
    double-booking. The ALTCHA human check is mandatory for every public
    booking and each solved challenge can be used exactly once."""
    if not limit_ip(request, "bookings", RATE_LIMIT, RATE_WINDOW_SECONDS):
        raise BookingError(429, "rate_limited", "Too many booking attempts — try again shortly.")
    try:
        from aether_shared.altcha import AltchaError, require_solved

        require_solved(payload.altcha, redis_sync())
    except AltchaError as exc:
        raise BookingError(exc.status, exc.code, exc.message)
    data = payload.model_dump(exclude={"altcha"})
    if payload.hold_id:
        # hold confirmation path: re-check the hold inside the lock
        try:
            async with booking_locks(None, None, payload.event_type_id):
                return await asyncio.to_thread(bs.create_booking_sync, data, secret_key=get_settings().secret_key)
        except LockNotAcquired:
            raise BookingError(409, "busy", "Too many booking attempts for this slot — retry in a moment.")
    try:
        return await bs.create_booking(data, get_settings().secret_key)
    except LockNotAcquired:
        raise BookingError(409, "busy", "Too many booking attempts for this slot — retry in a moment.")


@router.get("/bookings/{booking_id}")
def get_booking(booking_id: str, request: Request, t: str | None = None,
                ctx: AuthCtx | None = Depends(optional_user)):
    """Guest management payload. The management token may ride in `?t=`
    (booking links embed it — this is intentional and documented) or in the
    Authorization header; the header is preferred when both are given."""
    _resolve_booking_access(booking_id, t, ctx, request.headers.get("authorization"))
    return bs.get_booking_sync(booking_id)


@router.post("/bookings/{booking_id}/reschedule")
async def reschedule_booking(
    booking_id: str,
    payload: RescheduleIn,
    request: Request,
    t: str | None = None,
    ctx: AuthCtx | None = Depends(optional_user),
):
    _resolve_booking_access(booking_id, t, ctx, request.headers.get("authorization"))
    actor = ctx.user_id if ctx and ctx.kind == "user" else None
    new_start = payload.new_start
    if new_start.tzinfo is None:
        new_start = new_start.replace(tzinfo=timezone.utc)

    s = get_session_factory()()
    et_id = org_id = None
    try:
        row = s.execute(select(bookings).where(bookings.c.id == booking_id)).mappings().first()
        if row:
            et_id, org_id = str(row["event_type_id"]), str(row["org_id"])
    finally:
        s.close()

    async with booking_locks(actor, None, et_id):
        return await asyncio.to_thread(
            bs.reschedule_booking_sync, booking_id, new_start, payload.duration_minutes, actor, bool(t)
        )


@router.post("/bookings/{booking_id}/cancel")
async def cancel_booking(
    booking_id: str,
    request: Request,
    payload: CancelIn | None = None,
    t: str | None = None,
    ctx: AuthCtx | None = Depends(optional_user),
):
    _resolve_booking_access(booking_id, t, ctx, request.headers.get("authorization"))
    actor = ctx.user_id if ctx and ctx.kind == "user" else None
    reason = payload.reason if payload else None
    return await asyncio.to_thread(bs.cancel_booking_sync, booking_id, reason, actor, bool(t))


@router.post("/bookings/{booking_id}/approve")
def approve_booking(booking_id: str, request: Request, ctx: AuthCtx = Depends(auth_user_strict)):
    _resolve_booking_access(booking_id, None, ctx, request.headers.get("authorization"))
    return bs.mark_booking_sync(booking_id, "approve", ctx.user_id)


@router.post("/bookings/{booking_id}/complete")
def complete_booking(booking_id: str, request: Request, ctx: AuthCtx = Depends(auth_user_strict)):
    _resolve_booking_access(booking_id, None, ctx, request.headers.get("authorization"))
    return bs.mark_booking_sync(booking_id, "complete", ctx.user_id)


@router.post("/bookings/{booking_id}/no-show")
def no_show_booking(booking_id: str, request: Request, ctx: AuthCtx = Depends(auth_user_strict)):
    _resolve_booking_access(booking_id, None, ctx, request.headers.get("authorization"))
    return bs.mark_booking_sync(booking_id, "no_show", ctx.user_id)


@router.get("/bookings/{booking_id}/no-show-risk")
def no_show_risk(booking_id: str, request: Request, ctx: AuthCtx = Depends(auth_user_strict)):
    """Rule-based, explainable no-show risk for hosts."""
    _resolve_booking_access(booking_id, None, ctx, request.headers.get("authorization"))
    s = get_session_factory()()
    try:
        from sqlalchemy import select as sel

        row = s.execute(sel(bookings).where(bookings.c.id == booking_id)).mappings().first()
        if not row:
            raise BookingError(404, "not_found", "Booking not found.")
        from app.services.no_show import score_no_show

        return score_no_show(
            s,
            booking_id=booking_id,
            attendee_email=row["attendee_email"],
            starts_at=row["starts_at"],
            attendee_timezone=row["attendee_timezone"],
            created_at=row["created_at"],
            approved_at=row["approved_at"],
            org_id=str(row["org_id"]) if row.get("org_id") else None,
        )
    finally:
        s.close()


@router.post("/waitlist/{entry_id}/claim")
async def claim_waitlist(entry_id: str, payload: WaitlistClaimIn, request: Request):
    """Convert a promoted waitlist offer into a booking before it expires.

    Requirements, all enforced here:
      * a signed offer token (HMAC, entry_id + slot_start + ~15 min expiry)
        matching this entry and the claimed slot — else 400 invalid_offer_token
      * ALTCHA human check, consumed single-shot
      * per-IP rate limit
      * the promotion is claimed ATOMICALLY via a conditional UPDATE
        (WHERE status='promoted') BEFORE the booking is created; a failed
        booking reverts the entry to 'promoted' so the offer is not lost.
    """
    if not limit_ip(request, "waitlist_claim", RATE_LIMIT, RATE_WINDOW_SECONDS):
        raise BookingError(429, "rate_limited", "Too many claim attempts — try again shortly.")

    # cheapest check first: the signed offer (pure HMAC, no DB/Redis)
    slot_start = payload.slot_start
    if slot_start.tzinfo is None:
        slot_start = slot_start.replace(tzinfo=timezone.utc)
    if not bs.verify_waitlist_offer(payload.offer_token, entry_id, slot_start,
                                    get_settings().secret_key):
        raise BookingError(400, "invalid_offer_token", "This claim offer is invalid or expired.")

    try:
        from aether_shared.altcha import AltchaError, require_solved

        require_solved(payload.altcha, redis_sync())
    except AltchaError as exc:
        raise BookingError(exc.status, exc.code, exc.message)

    s = get_session_factory()()
    try:
        row = s.execute(select(waitlist_entries).where(waitlist_entries.c.id == entry_id)).mappings().first()
        if not row:
            raise BookingError(404, "not_found", "Waitlist entry not found.")
        if row["status"] != "promoted":
            raise BookingError(409, "not_promoted", "No active offer for this entry.")
        if row["promoted_expires_at"] and row["promoted_expires_at"].replace(tzinfo=timezone.utc) \
                < datetime.now(timezone.utc):
            raise BookingError(409, "offer_expired", "The offered slot expired.")
        # atomic claim: conditional UPDATE wins the race exactly once
        claimed = s.execute(
            waitlist_entries.update()
            .where(waitlist_entries.c.id == entry_id, waitlist_entries.c.status == "promoted")
            .values(status="claimed")
        )
        s.commit()
        if claimed.rowcount != 1:
            raise BookingError(409, "not_promoted", "No active offer for this entry.")
    finally:
        s.close()

    booking_payload = {
        "event_type_id": str(row["event_type_id"]),
        "start": slot_start,
        "duration_minutes": payload.duration_minutes,
        "attendee": {
            "name": row["attendee_name"],
            "email": row["attendee_email"],
            "phone": row["attendee_phone"],
        },
        "answers": {},
        "idempotency_key": payload.idempotency_key,
    }
    try:
        return await bs.create_booking(booking_payload, get_settings().secret_key)
    except BookingError:
        # booking failed after claiming — revert so the offer is not lost
        s2 = get_session_factory()()
        try:
            s2.execute(
                waitlist_entries.update()
                .where(waitlist_entries.c.id == entry_id, waitlist_entries.c.status == "claimed")
                .values(status="promoted")
            )
            s2.commit()
        finally:
            s2.close()
        raise
