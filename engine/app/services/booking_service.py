"""Booking lifecycle service — create / hold / confirm / reschedule / cancel /
approve / complete, with tenant-scoped idempotency keys, Redis distributed
locks, the PostgreSQL exclusion constraint as the authoritative double-booking
guarantee, group capacity, waitlist offers + claiming, outbox events (emails +
webhooks), status-accurate funnel analytics and Redis pub/sub notifications
for live availability.

All DB work is SQLAlchemy 2.x Core against the shared schema. Every mutation
runs in a single transaction with correct isolation (READ COMMITTED plus the
lock + exclusion constraint; the exclusion constraint is checked atomically
at INSERT/UPDATE time by PostgreSQL itself).
"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError

from psycopg.types.range import Range
from aether_shared.enums import ACTIVE_BOOKING_STATUSES
from aether_shared.ics import booking_ics, ics_attachment
from aether_shared.tables import (
    availability_schedules,
    booking_events,
    booking_participants,
    booking_resources,
    bookings,
    event_type_resources,
    event_types,
    memberships,
    organizations,
    outbox_events,
    team_memberships,
    teams,
    users,
    waitlist_entries,
)
from aether_shared.tz_truth import is_valid_zone
from aether_shared.utils import hash_token, sign_payload, utcnow, verify_payload
from aether_shared.validation import ValidationError, validate_answers

from app.db import get_session_factory
from app.pubsub import publish_sync
from app.services import availability as av
from app.services.locks import LockNotAcquired, booking_locks
from app.services.round_robin import pick_round_robin_member

# Funnel analytics events (analytics_events.event_type, snake_case). Emitted
# server-side with status-accurate semantics:
#   booking_requested — booking created in pending_approval / pending_payment
#   booking_confirmed — booking created or hold-confirmed straight into confirmed
#   booking_completed — host marked the booking complete (never at creation)
ANALYTIC_REQUESTED = "booking_requested"
ANALYTIC_CONFIRMED = "booking_confirmed"
ANALYTIC_COMPLETED = "booking_completed"


class BookingError(Exception):
    def __init__(self, status: int, code: str, message: str, details=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details


def _now() -> datetime:
    return utcnow()


def _sign_management_token(booking_id: str, secret_key: str, ttl: int = 60 * 60 * 24 * 30) -> str:
    now = int(_now().timestamp())
    return sign_payload({"b": booking_id, "iat": now, "exp": now + ttl}, secret_key)


def _load_event_type(s, event_type_id: str) -> dict:
    et = s.execute(select(event_types).where(event_types.c.id == event_type_id)).mappings().first()
    if not et or et["deleted_at"] is not None or et["status"] == "deleted":
        raise BookingError(404, "not_found", "Event type not found.")
    if et["status"] == "archived":
        raise BookingError(409, "event_archived", "This event type is archived.")
    return dict(et)


def _resolve_hosts(s, et: dict, payload: dict) -> tuple[str, list[str], str, str | None]:
    """Returns (mode, participant_ids, host_user_id, team_id).
    mode: single | round_robin | collective"""
    team_id = str(et["team_id"]) if et["team_id"] else None
    if not team_id:
        owner = et["owner_user_id"] or s.execute(
            select(memberships.c.user_id)
            .where(memberships.c.org_id == et["org_id"], memberships.c.role == "owner")
        ).scalar()
        return "single", [str(owner)], str(owner), None

    team = s.execute(select(teams).where(teams.c.id == team_id)).mappings().first()
    member_rows = s.execute(
        select(team_memberships.c.user_id, team_memberships.c.role)
        .where(team_memberships.c.team_id == team_id)
    ).all()
    members = [str(r.user_id) for r in member_rows]
    if not members:
        raise BookingError(409, "team_empty", "This team has no members yet.")
    if et.get("mode") == "collective" or payload.get("mode") == "collective":
        host = str(team["manager_id"]) if team["manager_id"] else members[0]
        return "collective", members, host, team_id
    # explicit member chosen on the booking page
    explicit = payload.get("host_user_id")
    if explicit and str(explicit) in members:
        return "single", [str(explicit)], str(explicit), team_id
    if len(members) == 1:
        return "single", members, members[0], team_id
    # round-robin with fairness ledger + weights + caps
    chosen = pick_round_robin_member(s, team_id, members, dict(team["round_robin_config"] or {}))
    return "round_robin", members, chosen, team_id


def _initial_status(et: dict) -> str:
    """The current booking flow does not initiate payment collection.
    Legacy event-type price metadata does not change booking state. The slot
    remains reserved through ACTIVE_BOOKING_STATUSES during approval flows."""
    return "pending_approval" if et["requires_approval"] else "confirmed"


def _slot_available(
    s, et: dict, host: str, participants: list[str], start: datetime,
    duration: int, exclude_booking_id: str | None = None,
) -> tuple[bool, str]:
    """Authoritative re-check of one candidate slot (locks already held).

    exclude_booking_id removes one booking from the busy scan — used by the
    hold→confirm path (the hold row itself must not conflict) and by
    reschedule (moving within/over the booking's own current window must
    work: the row only stops conflicting with OTHER bookings)."""
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    end = start + timedelta(minutes=duration)
    if start < _now():
        return False, "slot in the past"
    notice = _now() + timedelta(minutes=int(et["minimum_notice_minutes"]))
    if start < notice:
        return False, "minimum notice not met"
    horizon = _now() + timedelta(days=int(et["booking_horizon_days"]))
    if start > horizon:
        return False, "beyond booking horizon"

    sched = av.fetch_schedule(s, host)
    ok, why = av.slot_is_free(
        s,
        user_id=host,
        schedule=sched,
        start=start,
        duration_minutes=duration,
        buffer_before=int(et["buffer_before_minutes"]),
        buffer_after=int(et["buffer_after_minutes"]),
        resource_ids=av.required_resource_ids(s, str(et["id"])),
        event_type_id=str(et["id"]),
        participants=participants if et.get("mode") == "collective" else [],
        exclude_booking_id=exclude_booking_id,
        # group seats are non-exclusive — only truly exclusive rows block the host
        exclusive_only=int(et["capacity"]) > 1,
    )
    if not ok:
        return False, why

    capacity = int(et["capacity"])
    if capacity > 1:
        count = s.execute(
            select(func.count())
            .select_from(bookings)
            .where(
                bookings.c.event_type_id == str(et["id"]),
                bookings.c.starts_at == start,
                bookings.c.status.in_(ACTIVE_BOOKING_STATUSES),
            )
        ).scalar()
        if count >= capacity:
            return False, "slot full"
    return True, "ok"


def _insert_outbox(s, event_type: str, payload: dict) -> None:
    s.execute(outbox_events.insert().values(event_type=event_type, payload=payload))


def _booking_row_to_dict(row) -> dict:
    return {
        "id": str(row["id"]),
        "org_id": str(row["org_id"]),
        "event_type_id": str(row["event_type_id"]),
        "host_user_id": str(row["host_user_id"]),
        "team_id": str(row["team_id"]) if row["team_id"] else None,
        "starts_at": row["starts_at"].astimezone(timezone.utc).isoformat(),
        "ends_at": row["ends_at"].astimezone(timezone.utc).isoformat(),
        "duration_minutes": int(row["duration_minutes"]),
        "status": row["status"],
        "location_type": row["location_type"],
        "location_value": row["location_value"],
        "attendee_name": row["attendee_name"],
        "attendee_email": row["attendee_email"],
        "attendee_phone": row["attendee_phone"],
        "attendee_timezone": row["attendee_timezone"],
        "answers": row["answers"],
        "created_at": row["created_at"].astimezone(timezone.utc).isoformat(),
        "hold_expires_at": row["hold_expires_at"].astimezone(timezone.utc).isoformat() if row["hold_expires_at"] else None,
    }


def _confirmation_outbox(s, booking: dict, et: dict, host_name: str, action: str,
                         mgmt_token: str | None = None) -> None:
    key = {
        "created": "booking_confirmation",
        "rescheduled": "booking_rescheduled",
        "cancelled": "booking_cancelled",
    }[action]
    # attendee timezone is validated at the schema boundary; rows written
    # before that guard existed may still hold junk — fall back to UTC
    tz_name = booking["attendee_timezone"] or "UTC"
    tz = ZoneInfo(tz_name) if is_valid_zone(tz_name) else ZoneInfo("UTC")
    start_local = datetime.fromisoformat(booking["starts_at"]).astimezone(tz)
    end_local = datetime.fromisoformat(booking["ends_at"]).astimezone(tz)
    token_q = f"?t={mgmt_token}" if mgmt_token else ""
    manage_url = f"{_site_url()}/booking/{booking['id']}/manage{token_q}"
    ics_url = f"{_site_url()}/api/v1/public/bookings/{booking['id']}/ics{token_q}"
    location = booking.get("location_value") or booking.get("location_type", "")
    ics = booking_ics(
        uid=f"{booking['id']}@aetherschedule",
        title=et["name"],
        starts_at=datetime.fromisoformat(booking["starts_at"]),
        ends_at=datetime.fromisoformat(booking["ends_at"]),
        organizer_name=host_name,
        organizer_email=_host_email(s, booking["host_user_id"]),
        attendee_name=booking["attendee_name"],
        attendee_email=booking["attendee_email"],
        location=location,
        description=f"{et['name']} with {host_name}",
        sequence=1 if action == "rescheduled" else 0,
        status="CONFIRMED",
        manage_url=manage_url,
    )
    _insert_outbox(s, "email.send", {
        "key": key,
        "to": booking["attendee_email"],
        "locale": _org_locale(s, booking["org_id"]),
        "context": {
            "event_name": et["name"],
            "when_local": start_local.strftime("%A, %d %B %Y, %H:%M"),
            "attendee_tz": str(tz),
            "host_name": host_name,
            "location": location,
            "manage_url": manage_url,
            "ics_url": ics_url,
            "date_local": start_local.date().isoformat(),
            "time_local": start_local.strftime("%H:%M"),
            "end_time_local": end_local.strftime("%H:%M"),
        },
        "attachments": [ics_attachment(ics)],
    })


def _secret_key_env() -> str:
    import os

    return os.environ.get("SECRET_KEY", "insecure-dev-key")


def _site_url() -> str:
    import os

    return os.environ.get("SITE_URL", "http://localhost:8000")


def _org_locale(s, org_id: str) -> str:
    row = s.execute(select(organizations.c.default_locale).where(organizations.c.id == org_id)).scalar()
    return row or "en"


def _host_email(s, host_user_id: str) -> str:
    return s.execute(select(users.c.email).where(users.c.id == host_user_id)).scalar() or ""


def _host_name(s, host_user_id: str) -> str:
    row = s.execute(select(users.c.display_name, users.c.full_name, users.c.email).where(users.c.id == host_user_id)).first()
    if not row:
        return "Host"
    return row.display_name or row.full_name or row.email.split("@")[0]


def _publish_slot_change(event_type_id: str, org_id: str) -> None:
    """Best-effort live-availability notification. Synchronous redis publish —
    called from sync service code (often inside asyncio.to_thread worker
    threads), so no event loop is involved and loop affinity never applies."""
    publish_sync(event_type_id, org_id, "slots-changed")


# --- create ------------------------------------------------------------------

def create_booking_sync(payload: dict, *, secret_key: str) -> dict:
    """Transactional booking create. Called under distributed locks.

    Idempotency keys are scoped per event type (so the same client key can
    never replay across tenants/event types); the hold→confirm path verifies
    the hold actually matches the payload and writes the full booked window
    (starts_at, ends_at, time_range) so the exclusion constraint enforces the
    REAL range. The management-token hash is persisted with the row."""
    s = get_session_factory()()
    try:
        et = _load_event_type(s, payload["event_type_id"])
        start = payload["start"]
        if isinstance(start, str):
            start = datetime.fromisoformat(start.replace("Z", "+00:00"))
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
        duration = int(payload.get("duration_minutes") or et["duration_minutes"])
        eff = av.effective_durations(et)
        if duration not in eff and et["duration_options"]:
            raise BookingError(400, "invalid_duration", f"Duration must be one of {eff}.")

        # 1. idempotency (dedupe duplicate submits) — scoped to the event type
        idem = payload.get("idempotency_key")
        if idem:
            existing = s.execute(
                select(bookings).where(
                    bookings.c.idempotency_key == idem,
                    bookings.c.event_type_id == et["id"],
                )
            ).mappings().first()
            if existing:
                return {"booking": _booking_row_to_dict(existing), "replayed": True}

        mode, participants, host, team_id = _resolve_hosts(s, et, payload)

        # validate attendee answers (shared validator)
        try:
            answers = validate_answers(et["questions"], payload.get("answers") or {})
        except ValidationError as exc:
            raise BookingError(400, "invalid_answers", exc.message)

        attendee_email = payload["attendee"]["email"]
        if not attendees_valid(payload["attendee"]):
            raise BookingError(400, "invalid_attendee", "Attendee name and email are required.")

        # 2. slot re-validation (authoritative, lock held); the hold row itself
        #    is excluded so hold -> confirm does not self-conflict
        ok, why = _slot_available(s, et, host, participants, start, duration,
                                  exclude_booking_id=payload.get("hold_id"))
        if not ok:
            raise BookingError(409, "slot_taken", f"Slot is no longer available: {why}.", {"reason": why})

        # 3. build rows
        end = start + timedelta(minutes=duration)
        hold_id = payload.get("hold_id")
        if hold_id:
            hold = s.execute(select(bookings).where(bookings.c.id == hold_id)).mappings().first()
            if not hold or hold["status"] != "hold":
                raise BookingError(409, "hold_invalid", "Hold not found or already used.")
            # the hold must be the SAME offer the client is confirming
            if str(hold["event_type_id"]) != str(et["id"]) or hold["starts_at"] != start:
                raise BookingError(409, "hold_mismatch", "The hold does not match this booking request.")
            if hold["hold_expires_at"] and hold["hold_expires_at"] < _now():
                s.execute(
                    update(bookings).where(bookings.c.id == hold_id)
                    .values(status="cancelled", cancelled_at=_now(), cancellation_reason="hold expired")
                )
                s.commit()
                raise BookingError(409, "hold_expired", "The hold expired. Please pick a slot again.")
            booking_id = str(hold["id"])
            status = _initial_status(et)
            token = _sign_management_token(booking_id, secret_key)
            s.execute(
                update(bookings).where(bookings.c.id == hold_id).values(
                    status=status,
                    starts_at=start,
                    ends_at=end,
                    time_range=Range(start, end, bounds="[)"),
                    attendee_name=payload["attendee"]["name"],
                    attendee_email=attendee_email,
                    attendee_phone=payload["attendee"].get("phone") or "",
                    attendee_timezone=payload["attendee"].get("timezone") or "UTC",
                    answers=answers,
                    duration_minutes=duration,
                    idempotency_key=idem,
                    management_token_hash=hash_token(token),
                    approved_at=_now() if status == "confirmed" else None,
                )
            )
        else:
            status = _initial_status(et)
            booking_id = None
            ins = (
                bookings.insert()
                .values(
                    org_id=et["org_id"],
                    event_type_id=et["id"],
                    host_user_id=host,
                    team_id=team_id,
                    starts_at=start,
                    ends_at=end,
                    time_range=Range(start, end, bounds="[)"),
                    duration_minutes=duration,
                    exclusive_slot=int(et["capacity"]) == 1,
                    status=status,
                    location_type=et["location_type"],
                    location_value=et["location_value"],
                    attendee_name=payload["attendee"]["name"],
                    attendee_email=attendee_email,
                    attendee_phone=payload["attendee"].get("phone") or "",
                    attendee_timezone=payload["attendee"].get("timezone") or "UTC",
                    answers=answers,
                    idempotency_key=idem,
                    approved_at=_now() if status == "confirmed" else None,
                )
                .returning(bookings.c.id)
            )
            try:
                booking_id = str(s.execute(ins).scalar_one())
            except IntegrityError as exc:
                constraint = getattr(getattr(exc, "orig", exc), "constraint_name", "") or str(exc)
                if "bookings_host_no_overlap" in constraint or "exclusion" in constraint.lower():
                    raise BookingError(409, "slot_taken", "This slot was just booked by someone else.") from exc
                if "bookings_idempotency_unique" in constraint:
                    # the session is poisoned after an IntegrityError — roll
                    # back before the replayed read (PendingRollbackError else)
                    s.rollback()
                    existing = s.execute(
                        select(bookings).where(
                            bookings.c.idempotency_key == idem,
                            bookings.c.event_type_id == et["id"],
                        )
                    ).mappings().first()
                    if existing:
                        return {"booking": _booking_row_to_dict(existing), "replayed": True}
                    raise BookingError(409, "conflict", "Booking conflict.") from exc
                raise BookingError(409, "conflict", "Booking conflict.") from exc

        # 4. participants (collective) + resource reservations
        if mode == "collective":
            for pid in participants:
                s.execute(
                    booking_participants.insert().values(booking_id=booking_id, user_id=pid, role="participant")
                )
        rids = av.required_resource_ids(s, str(et["id"]))
        if rids:
            # group slots share the reservation: only insert when none exists yet
            existing_res = s.execute(
                select(func.count()).select_from(booking_resources)
                .join(bookings, bookings.c.id == booking_resources.c.booking_id)
                .where(
                    booking_resources.c.resource_id.in_(rids),
                    bookings.c.starts_at == start,
                    bookings.c.status.in_(ACTIVE_BOOKING_STATUSES),
                    booking_resources.c.is_active.is_(True),
                )
            ).scalar()
            if existing_res == 0:
                for rid in rids:
                    s.execute(
                        booking_resources.insert().values(
                            booking_id=booking_id,
                            resource_id=rid,
                            time_range=Range(start, end, bounds="[)"),
                            exclusive_slot=int(et["capacity"]) == 1,
                        )
                    )

        # 5. audit trail + outbox (emails + webhooks) — same transaction
        s.execute(
            booking_events.insert().values(
                booking_id=booking_id,
                event_type="hold_created" if hold_id else "created",
                metadata={"mode": mode, "participants": participants},
            )
        )
        row = s.execute(select(bookings).where(bookings.c.id == booking_id)).mappings().one()
        data = _booking_row_to_dict(row)
        host_name = _host_name(s, data["host_user_id"])
        token = _sign_management_token(booking_id, secret_key)
        if not hold_id:
            # persist the hash for freshly inserted rows (hold rows got it in the confirm UPDATE)
            s.execute(
                update(bookings).where(bookings.c.id == booking_id)
                .values(management_token_hash=hash_token(token))
            )
        _insert_outbox(s, "webhook.dispatch", {"event": "booking.created", "booking": data, "org_id": data["org_id"]})
        if status == "confirmed":
            _confirmation_outbox(s, data, et, host_name, "created", token)
        if status == "pending_payment":
            # Compatibility branch only: the current V4 outbox consumer has no
            # payment.required handler. _initial_status() does not select this
            # state, and payment-required bookings are not supported.
            _insert_outbox(s, "payment.required", {
                "booking_id": booking_id, "org_id": data["org_id"],
                "event_type_id": str(et["id"]), "amount_cents": int(et.get("price_cents") or 0),
                "currency": et.get("currency") or "USD",
                "attendee_email": data["attendee_email"], "management_token": token,
            })
        # funnel analytics (server-truth, status-accurate): confirmed at
        # creation → booking_confirmed; approval/payment flows → booking_requested.
        # booking_completed is only emitted when the host completes (mark_booking_sync).
        from aether_shared.tables import analytics_events

        s.execute(
            analytics_events.insert().values(
                org_id=data["org_id"],
                event_type=ANALYTIC_CONFIRMED if status == "confirmed" else ANALYTIC_REQUESTED,
                properties={
                    "booking_id": booking_id, "event_type_id": str(et["id"]),
                    "mode": mode, "status": status, "via_hold": bool(hold_id),
                },
            )
        )
        s.commit()

        return {"booking": data, "management_token": token, "replayed": False}
    except BookingError:
        s.rollback()
        raise
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


async def create_booking(payload: dict, secret_key: str) -> dict:
    et_id = payload["event_type_id"]
    s = get_session_factory()()
    try:
        et = _load_event_type(s, et_id)
        mode, participants, host, team_id = _resolve_hosts(s, et, payload)
        rids = av.required_resource_ids(s, str(et_id))
        keys_host = host
    finally:
        s.close()

    import asyncio

    try:
        async with booking_locks(keys_host, rids, et_id):
            return await asyncio.to_thread(create_booking_sync, payload, secret_key=secret_key)
    except LockNotAcquired:
        raise BookingError(409, "busy", "Too many booking attempts for this slot — retry in a moment.")


def attendees_valid(attendee: dict) -> bool:
    from aether_shared.validation import is_valid_email

    return bool(attendee.get("name")) and is_valid_email(attendee.get("email") or "")


# --- hold --------------------------------------------------------------------

def create_hold_sync(payload: dict, ttl_minutes: int) -> dict:
    s = get_session_factory()()
    try:
        et = _load_event_type(s, payload["event_type_id"])
        start = payload["start"]
        if isinstance(start, str):
            start = datetime.fromisoformat(start.replace("Z", "+00:00"))
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
        duration = int(payload.get("duration_minutes") or et["duration_minutes"])
        mode, participants, host, team_id = _resolve_hosts(s, et, payload)
        ok, why = _slot_available(s, et, host, participants, start, duration)
        if not ok:
            raise BookingError(409, "slot_taken", f"Slot is no longer available: {why}.")
        expires = _now() + timedelta(minutes=ttl_minutes)
        try:
            hold_id = str(
                s.execute(
                    bookings.insert()
                    .values(
                        org_id=et["org_id"],
                        event_type_id=et["id"],
                        host_user_id=host,
                        team_id=team_id,
                        starts_at=start,
                        ends_at=start + timedelta(minutes=duration),
                        time_range=Range(start, start + timedelta(minutes=duration), bounds="[)"),
                        duration_minutes=duration,
                        exclusive_slot=int(et["capacity"]) == 1,
                        status="hold",
                        attendee_name="",
                        attendee_email="hold@pending",
                        attendee_timezone=(payload.get("attendee") or {}).get("timezone") or "UTC",
                        hold_expires_at=expires,
                    )
                    .returning(bookings.c.id)
                ).scalar_one()
            )
        except IntegrityError as exc:
            constraint = getattr(getattr(exc, "orig", exc), "constraint_name", "") or str(getattr(exc, "orig", exc) or exc)[:200]
            raise BookingError(409, "slot_taken", f"This slot was just taken. ({constraint})") from exc
        s.execute(booking_events.insert().values(booking_id=hold_id, event_type="hold_created", metadata={}))
        s.commit()
        return {"hold_id": hold_id, "expires_at": expires.astimezone(timezone.utc).isoformat(), "ttl_minutes": ttl_minutes}
    except BookingError:
        s.rollback()
        raise
    finally:
        s.close()


# --- reschedule ----------------------------------------------------------------

def reschedule_booking_sync(booking_id: str, new_start: datetime, duration: int | None,
                            actor_user_id: str | None, via_token: bool) -> dict:
    s = get_session_factory()()
    try:
        row = s.execute(select(bookings).where(bookings.c.id == booking_id)).mappings().first()
        if not row:
            raise BookingError(404, "not_found", "Booking not found.")
        if row["status"] in ("cancelled", "completed", "no_show"):
            raise BookingError(409, "invalid_state", f"Cannot reschedule a {row['status']} booking.")
        et = _load_event_type(s, str(row["event_type_id"]))
        duration = int(duration or row["duration_minutes"])
        eff = av.effective_durations(et)
        if duration not in eff and et["duration_options"]:
            raise BookingError(400, "invalid_duration", f"Duration must be one of {eff}.")
        if new_start.tzinfo is None:
            new_start = new_start.replace(tzinfo=timezone.utc)

        participants = [
            str(r.user_id)
            for r in s.execute(
                select(booking_participants.c.user_id).where(booking_participants.c.booking_id == booking_id)
            ).all()
        ]
        host = str(row["host_user_id"])
        # exclude the booking itself so moving within/over its own window works
        ok, why = _slot_available(
            s, et, host, participants, new_start, duration,
            exclude_booking_id=booking_id,
        )
        if not ok:
            raise BookingError(409, "slot_taken", f"Requested time is unavailable: {why}.")

        new_end = new_start + timedelta(minutes=duration)
        old_start, old_end = row["starts_at"], row["ends_at"]
        try:
            s.execute(
                update(bookings).where(bookings.c.id == booking_id).values(
                    starts_at=new_start, ends_at=new_end, duration_minutes=duration,
                    time_range=Range(new_start, new_end, bounds="[)"),
                )
            )
        except IntegrityError as exc:
            constraint = str(getattr(getattr(exc, "orig", exc), "constraint_name", "") or exc)
            if "no_overlap" in constraint or "exclusion" in constraint.lower():
                raise BookingError(409, "slot_taken", "Requested time collides with another booking.") from exc
            raise

        # move resource reservations (rows carry the booked range explicitly)
        s.execute(
            booking_resources.update()
            .where(booking_resources.c.booking_id == booking_id)
            .values(time_range=Range(new_start, new_end, bounds="[)"))
        )

        s.execute(
            booking_events.insert().values(
                booking_id=booking_id, event_type="rescheduled",
                actor_user_id=actor_user_id,
                metadata={"from": old_start.isoformat(), "to": new_start.isoformat(), "via_token": via_token},
            )
        )
        updated = s.execute(select(bookings).where(bookings.c.id == booking_id)).mappings().one()
        data = _booking_row_to_dict(updated)
        token = _sign_management_token(booking_id, _secret_key_env())
        _insert_outbox(s, "webhook.dispatch", {"event": "booking.rescheduled", "booking": data, "org_id": data["org_id"]})
        _confirmation_outbox(s, data, et, _host_name(s, data["host_user_id"]), "rescheduled", token)
        s.commit()
        _publish_slot_change(data["event_type_id"], data["org_id"])
        return data
    except BookingError:
        s.rollback()
        raise
    finally:
        s.close()


# --- cancel ---------------------------------------------------------------------

def cancel_booking_sync(booking_id: str, reason: str, actor_user_id: str | None,
                        via_token: bool, notify: bool = True) -> dict:
    s = get_session_factory()()
    try:
        row = s.execute(select(bookings).where(bookings.c.id == booking_id)).mappings().first()
        if not row:
            raise BookingError(404, "not_found", "Booking not found.")
        if row["status"] == "cancelled":
            raise BookingError(409, "already_cancelled", "Booking is already cancelled.")
        if row["status"] == "hold":
            s.execute(
                update(bookings).where(bookings.c.id == booking_id)
                .values(status="cancelled", cancelled_at=_now(), cancellation_reason=reason or "hold released")
            )
            s.execute(
                booking_resources.update().where(booking_resources.c.booking_id == booking_id)
                .values(is_active=False)
            )
            s.commit()
            _publish_slot_change(str(row["event_type_id"]), str(row["org_id"]))
            return {"id": str(row["id"]), "status": "cancelled"}
        if row["status"] == "completed":
            raise BookingError(409, "invalid_state", "Completed bookings cannot be cancelled.")

        s.execute(
            update(bookings).where(bookings.c.id == booking_id).values(
                status="cancelled", cancelled_at=_now(), cancelled_by_id=actor_user_id,
                cancellation_reason=reason or "",
            )
        )
        s.execute(
            booking_resources.update().where(booking_resources.c.booking_id == booking_id)
            .values(is_active=False)
        )
        s.execute(
            booking_events.insert().values(
                booking_id=booking_id, event_type="cancelled", actor_user_id=actor_user_id,
                metadata={"reason": reason, "via_token": via_token},
            )
        )
        et = s.execute(select(event_types).where(event_types.c.id == row["event_type_id"])).mappings().first()
        data = _booking_row_to_dict(row)
        data["status"] = "cancelled"
        token = _sign_management_token(booking_id, _secret_key_env())
        _insert_outbox(s, "webhook.dispatch", {"event": "booking.cancelled", "booking": data, "org_id": data["org_id"]})
        if notify and et is not None:
            _confirmation_outbox(s, data, dict(et), _host_name(s, data["host_user_id"]), "cancelled", token)
        # a slot freed up → waitlist may promote
        _insert_outbox(s, "waitlist.check", {"event_type_id": str(row["event_type_id"]), "slot_start": row["starts_at"].isoformat()})
        s.commit()
        _publish_slot_change(str(row["event_type_id"]), str(row["org_id"]))
        return data
    except BookingError:
        s.rollback()
        raise
    finally:
        s.close()


# --- host-side state changes ------------------------------------------------------

def mark_booking_sync(booking_id: str, action: str, actor_user_id: str | None) -> dict:
    s = get_session_factory()()
    try:
        row = s.execute(select(bookings).where(bookings.c.id == booking_id)).mappings().first()
        if not row:
            raise BookingError(404, "not_found", "Booking not found.")
        patch: dict = {}
        event = None
        if action == "complete":
            if row["status"] != "confirmed":
                raise BookingError(409, "invalid_state", "Only confirmed bookings can be completed.")
            patch = {"status": "completed", "completed_at": _now()}
            event = "completed"
        elif action == "no_show":
            if row["status"] != "confirmed":
                raise BookingError(409, "invalid_state", "Only confirmed bookings can be marked no-show.")
            patch = {"status": "no_show", "no_show_at": _now()}
            event = "no_show"
        elif action == "approve":
            if row["status"] != "pending_approval":
                raise BookingError(409, "invalid_state", "Booking is not awaiting approval.")
            patch = {"status": "confirmed", "approved_at": _now()}
            event = "confirmed"
        else:
            raise BookingError(400, "invalid_action", f"Unknown action {action}.")

        s.execute(update(bookings).where(bookings.c.id == booking_id).values(**patch))
        s.execute(
            booking_events.insert().values(
                booking_id=booking_id, event_type=event, actor_user_id=actor_user_id, metadata={}
            )
        )
        updated = s.execute(select(bookings).where(bookings.c.id == booking_id)).mappings().one()
        data = _booking_row_to_dict(updated)
        _insert_outbox(s, "webhook.dispatch", {"event": f"booking.{event}", "booking": data, "org_id": data["org_id"]})
        # status-accurate funnel analytics: only the host-driven completion
        # action emits booking_completed (never creation)
        if action == "complete":
            from aether_shared.tables import analytics_events

            s.execute(
                analytics_events.insert().values(
                    org_id=data["org_id"], event_type=ANALYTIC_COMPLETED,
                    properties={"booking_id": booking_id, "event_type_id": data["event_type_id"],
                                "actor": "host"},
                )
            )
        s.commit()
        _publish_slot_change(data["event_type_id"], data["org_id"])
        return data
    except BookingError:
        s.rollback()
        raise
    finally:
        s.close()


# --- waitlist ---------------------------------------------------------------------

WAITLIST_OFFER_TTL_SECONDS = 15 * 60  # claim offer validity once promoted


def sign_waitlist_offer(entry_id: str, slot_start: datetime, secret_key: str,
                        ttl_seconds: int = WAITLIST_OFFER_TTL_SECONDS) -> str:
    """Signed claim offer for a promoted waitlist entry (same HMAC scheme as
    management tokens — aether_shared.utils.sign_payload with SECRET_KEY).
    Binds entry_id + slot start + short expiry so a leaked link cannot claim
    a different slot nor outlive the offer window."""
    if slot_start.tzinfo is None:
        slot_start = slot_start.replace(tzinfo=timezone.utc)
    now = int(_now().timestamp())
    return sign_payload({
        "k": "waitlist_offer",
        "e": entry_id,
        "s": slot_start.astimezone(timezone.utc).isoformat(),
        "iat": now,
        "exp": now + ttl_seconds,
    }, secret_key)


def verify_waitlist_offer(token: str, entry_id: str, slot_start: datetime,
                          secret_key: str) -> bool:
    """Check a claim offer: HMAC signature, expiry (~15 min), entry id and
    slot start binding. Anything off returns False (never raises)."""
    payload = verify_payload(token, secret_key)
    if not payload or payload.get("k") != "waitlist_offer":
        return False
    if int(payload.get("exp") or 0) < int(_now().timestamp()):
        return False
    if payload.get("e") != entry_id:
        return False
    if slot_start.tzinfo is None:
        slot_start = slot_start.replace(tzinfo=timezone.utc)
    try:
        signed_start = datetime.fromisoformat(str(payload.get("s")))
    except ValueError:
        return False
    if signed_start.tzinfo is None:
        signed_start = signed_start.replace(tzinfo=timezone.utc)
    return signed_start == slot_start.astimezone(timezone.utc)


def join_waitlist_sync(payload: dict) -> dict:
    """Append a waitlist entry. Position/ordering is SERVER-computed FIFO
    (priority column is engine-owned and always inserted as 0 — the client
    cannot buy queue position); ordering keys are (priority DESC, created_at ASC)."""
    s = get_session_factory()()
    try:
        et = s.execute(select(event_types).where(event_types.c.id == payload["event_type_id"])).mappings().first()
        if not et or et["deleted_at"] is not None:
            raise BookingError(404, "not_found", "Event type not found.")
        duplicate = s.execute(
            select(waitlist_entries.c.id).where(
                waitlist_entries.c.event_type_id == payload["event_type_id"],
                waitlist_entries.c.attendee_email == payload["attendee_email"],
                waitlist_entries.c.status == "waiting",
            )
        ).scalar()
        if duplicate:
            raise BookingError(409, "already_waiting", "You are already on the waitlist for this event.")
        import os

        offer_ttl = int(os.environ.get("WAITLIST_OFFER_TTL_MINUTES", "30"))
        entry_id = str(
            s.execute(
                waitlist_entries.insert()
                .values(
                    org_id=et["org_id"],
                    event_type_id=et["id"],
                    host_user_id=et["owner_user_id"],
                    attendee_name=payload["attendee_name"],
                    attendee_email=payload["attendee_email"],
                    attendee_phone=payload.get("attendee_phone") or "",
                    desired_range_start=payload.get("desired_range_start"),
                    desired_range_end=payload.get("desired_range_end"),
                    priority=0,  # server-computed FIFO; client priority is ignored
                    status="waiting",
                )
                .returning(waitlist_entries.c.id)
            ).scalar_one()
        )
        position = s.execute(
            select(func.count()).select_from(waitlist_entries)
            .where(waitlist_entries.c.event_type_id == payload["event_type_id"], waitlist_entries.c.status == "waiting")
        ).scalar()
        s.commit()
        return {"id": entry_id, "status": "waiting", "position": position, "offer_ttl_minutes": offer_ttl}
    except BookingError:
        s.rollback()
        raise
    finally:
        s.close()


def waitlist_position_sync(entry_id: str) -> dict:
    s = get_session_factory()()
    try:
        row = s.execute(select(waitlist_entries).where(waitlist_entries.c.id == entry_id)).mappings().first()
        if not row:
            raise BookingError(404, "not_found", "Waitlist entry not found.")
        # queue order: server priority first (engine-owned), FIFO by join time
        ahead = s.execute(
            select(func.count()).select_from(waitlist_entries)
            .where(
                waitlist_entries.c.event_type_id == row["event_type_id"],
                waitlist_entries.c.status == "waiting",
                or_(
                    waitlist_entries.c.created_at < row["created_at"],
                    and_(
                        waitlist_entries.c.created_at == row["created_at"],
                        waitlist_entries.c.priority > row["priority"],
                    ),
                ),
            )
        ).scalar()
        return {
            "id": str(row["id"]), "status": row["status"],
            "position": ahead + 1 if row["status"] == "waiting" else None,
            "promoted_expires_at": row["promoted_expires_at"].astimezone(timezone.utc).isoformat() if row["promoted_expires_at"] else None,
        }
    finally:
        s.close()


def cancel_waitlist_sync(entry_id: str) -> dict:
    s = get_session_factory()()
    try:
        row = s.execute(select(waitlist_entries).where(waitlist_entries.c.id == entry_id)).mappings().first()
        if not row:
            raise BookingError(404, "not_found", "Waitlist entry not found.")
        s.execute(
            update(waitlist_entries).where(waitlist_entries.c.id == entry_id).values(status="cancelled")
        )
        s.commit()
        return {"id": entry_id, "status": "cancelled"}
    finally:
        s.close()


def get_booking_sync(booking_id: str) -> dict:
    """Guest-facing booking payload (management token / host auth)."""
    from aether_shared.ics import google_calendar_deep_link

    s = get_session_factory()()
    try:
        row = s.execute(select(bookings).where(bookings.c.id == booking_id)).mappings().first()
        if not row:
            raise BookingError(404, "not_found", "Booking not found.")
        et = s.execute(
            select(event_types.c.name, event_types.c.description, event_types.c.questions,
                   event_types.c.location_type, event_types.c.location_value,
                   event_types.c.confirmation_message, event_types.c.color)
            .where(event_types.c.id == row["event_type_id"])
        ).mappings().first()
        host = s.execute(
            select(users.c.display_name, users.c.full_name, users.c.email, users.c.timezone, users.c.avatar)
            .where(users.c.id == row["host_user_id"])
        ).mappings().first()
        data = _booking_row_to_dict(row)
        host_name = (host["display_name"] or host["full_name"] or (host["email"].split("@")[0] if host else None)) if host else None
        data.update({
            "start": data["starts_at"],
            "end": data["ends_at"],
            "event_type_name": et["name"] if et else None,
            "event_type": {"name": et["name"], "description": et["description"], "color": et["color"]} if et else None,
            "host_name": host_name,
            "host": {
                "name": host_name,
                "timezone": host["timezone"] if host else "UTC",
            } if host else None,
            "location_type": et["location_type"] if et else row["location_type"],
            "location_value": row["location_value"] or (et["location_value"] if et else ""),
            "confirmation_message": et["confirmation_message"] if et else "",
            "attendee": {"name": row["attendee_name"], "email": row["attendee_email"], "phone": row["attendee_phone"]},
        })
        if row["starts_at"] and row["ends_at"]:
            data["google_calendar_url"] = google_calendar_deep_link(
                title=et["name"] if et else "Booking",
                starts_at=row["starts_at"], ends_at=row["ends_at"],
                details=f"{et['name'] if et else ''} with {host_name or ''}",
                location=data["location_value"] or "",
            )
        return data
    finally:
        s.close()
