"""Scheduling services driven by Celery: hold expiry, reminders, waitlist
promotion, recurring series expansion. All booking mutations respect the same
DB exclusion constraints as the engine (single database, single truth)."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from django.conf import settings as dj
from django.db import transaction
from django.db.models import Q

from aether_shared.enums import ACTIVE_BOOKING_STATUSES
from aether_shared.ics import booking_ics, ics_attachment
from aether_shared.utils import utcnow, verify_payload

from apps.scheduling.models import (
    Booking, BookingEvent, BookingSeries, EventType, WaitlistEntry,
)
from core.mail import queue_email

SITE = dj.SITE_URL

# Defensive cap on RRULE iteration per series per sweep: RRULEs without
# COUNT/UNTIL are infinite, so the loop must always terminate.
SERIES_EXPAND_MAX_OCCURRENCES = 1000


def _publish_slot_change(event_type_id: str) -> None:
    """Best-effort Redis pub/sub so open booking pages refresh instantly."""
    try:
        import redis as redislib

        r = redislib.Redis.from_url(dj.REDIS_URL, decode_responses=True)
        r.publish(f"aether:events:et:{event_type_id}", json.dumps({"kind": "slots-changed", "event_type_id": event_type_id}))
    except Exception:
        pass


def hold_expiry_sweep() -> int:
    """Cancel expired holds and unpaid payment holds so their time slots become available."""
    expired = list(Booking.objects.filter(status="hold", hold_expires_at__lt=utcnow()))
    expired += list(Booking.objects.filter(status="pending_payment", hold_expires_at__lt=utcnow()))
    count = 0
    for b in expired:
        b.status = "cancelled"
        b.cancelled_at = utcnow()
        b.cancellation_reason = "hold expired"
        b.save(update_fields=["status", "cancelled_at", "cancellation_reason"])
        BookingEvent.objects.create(booking=b, event_type="cancelled", metadata={"reason": "hold expired"})
        from apps.scheduling.models import BookingResource

        BookingResource.objects.filter(booking=b).update(is_active=False)
        _publish_slot_change(str(b.event_type_id))
        count += 1
    return count


def booking_reminders() -> int:
    """Send configured reminders (per event type offsets) for confirmed bookings."""
    now = utcnow()
    sent = 0
    for b in Booking.objects.filter(status="confirmed", starts_at__gt=now).select_related("event_type", "host_user"):
        et = b.event_type
        offsets = et.reminders or []
        already = set(b.reminder_offsets_sent or [])
        for off in offsets:
            minutes = int(off.get("offset_minutes", 0))
            if minutes in already:
                continue
            if timedelta(minutes=minutes) >= (b.starts_at - now) > timedelta(minutes=minutes - 15):
                tz = ZoneInfo(b.attendee_timezone or "UTC")
                when_local = b.starts_at.astimezone(tz)
                queue_email(
                    key="booking_reminder",
                    to_email=b.attendee_email,
                    locale=_locale_for(b),
                    context={
                        "event_name": et.name,
                        "when_local": when_local.strftime("%A, %d %B %Y, %H:%M"),
                        "attendee_tz": str(tz),
                        "host_name": b.host_user.display_name or b.host_user.full_name or b.host_user.email,
                        "manage_url": f"{SITE}/booking/{b.id}/manage",
                        "date_local": when_local.date().isoformat(),
                        "time_local": when_local.strftime("%H:%M"),
                    },
                    user_id=str(b.host_user_id),
                )
                already.add(minutes)
                b.reminder_offsets_sent = sorted(already)
                b.save(update_fields=["reminder_offsets_sent"])
                BookingEvent.objects.create(booking=b, event_type="reminder_sent", metadata={"offset_minutes": minutes})
                sent += 1
    return sent


def _locale_for(b: Booking) -> str:
    try:
        return b.org.default_locale or "en"
    except Exception:
        return "en"


def waitlist_sweep() -> int:
    """Expire stale promoted offers, then promote next entries."""
    now = utcnow()
    expired = WaitlistEntry.objects.filter(status="promoted", promoted_expires_at__lt=now)
    for entry in expired:
        entry.status = "expired"
        entry.save(update_fields=["status"])
        # immediately try to promote the next one for the same event type
        promote_waitlist(str(entry.event_type_id), slot_start=None)
    return expired.count()


def waitlist_enabled() -> bool:
    """The waitlist feature flag (platform-level FeatureFlag row)."""
    from apps.platform.models import FeatureFlag

    return FeatureFlag.objects.filter(key="waitlist_enabled", is_enabled_globally=True).exists()


# backwards-compatible alias used by older imports
_waitlist_enabled = waitlist_enabled


@transaction.atomic
def promote_waitlist(event_type_id: str, slot_start: datetime | None) -> dict | None:
    """Promote the highest-priority waiting entry for a freed slot with an
    expiring offer. Returns None when the waitlist flag is off or no entry is
    waiting."""
    if not waitlist_enabled():
        return None
    entry = (
        WaitlistEntry.objects.filter(event_type_id=event_type_id, status="waiting")
        .order_by("-priority", "created_at")
        .first()
    )
    if not entry:
        return None
    return promote_waitlist_entry(entry, slot_start)


def promote_waitlist_entry(entry: WaitlistEntry, slot_start: datetime | None = None) -> dict:
    """Promote ONE specific waiting entry with an expiring offer (no flag check
    here — callers own gating). Marks the entry `promoted`, emails the offer and
    publishes the slot-change event."""
    offer_ttl = int(os.environ.get("WAITLIST_OFFER_TTL_MINUTES", "30"))
    entry.status = "promoted"
    entry.promoted_expires_at = utcnow() + timedelta(minutes=offer_ttl)
    entry.save(update_fields=["status", "promoted_expires_at"])

    et = EventType.objects.filter(id=entry.event_type_id).select_related("org", "owner_user").first()
    if not et:
        return {"entry_id": str(entry.id), "expires_at": entry.promoted_expires_at.isoformat()}
    tz = ZoneInfo(entry.attendee_timezone if hasattr(entry, "attendee_timezone") else et.org.default_timezone or "UTC")
    when = slot_start.astimezone(tz) if slot_start else None
    # The claim endpoint (engine) only accepts a signed offer: HMAC over
    # entry_id + slot start + expiry with the shared SECRET_KEY. A bare
    # ?claim=<uuid> link would be rejected (400 invalid_offer_token).
    offer_token = ""
    start_iso = slot_start.astimezone(timezone.utc).isoformat() if slot_start else ""
    if slot_start:
        from aether_shared.utils import sign_payload

        now_ts = int(utcnow().timestamp())
        offer_token = sign_payload(
            {
                "k": "waitlist_offer",
                "e": str(entry.id),
                "s": start_iso,
                "iat": now_ts,
                "exp": now_ts + offer_ttl * 60,
            },
            dj.SECRET_KEY,
        )
    offer_url = (
        f"{SITE}/book/{et.org.slug}/{et.owner_user.public_slug or ''}/{et.slug}"
        + (f"?claim={entry.id}&start={start_iso}&offer={offer_token}" if slot_start else f"?claim={entry.id}")
    )
    queue_email(
        key="waitlist_promoted",
        to_email=entry.attendee_email,
        locale=et.org.default_locale or "en",
        context={
            "event_name": et.name,
            "when_local": when.strftime("%A, %d %B %Y, %H:%M") if when else "next available slot",
            "attendee_tz": str(tz),
            "expires_at": entry.promoted_expires_at.strftime("%H:%M UTC"),
            "offer_url": offer_url,
        },
    )
    _publish_slot_change(str(entry.event_type_id))
    return {"entry_id": str(entry.id), "expires_at": entry.promoted_expires_at.isoformat()}


def _normalize_phone(phone: str) -> str:
    """Digits-only phone comparison (accepts +, spaces, dashes, parentheses)."""
    return "".join(ch for ch in (phone or "") if ch.isdigit())


def claim_waitlist_offer_by_token(offer_token: str, phone: str) -> str:
    """Claim a promoted waitlist offer arriving over WhatsApp.

    The WhatsApp ``claim:<token>`` button carries the same signed offer the
    booking page uses (HMAC ``k=waitlist_offer`` over entry id + slot start +
    expiry, see promote_waitlist_entry). Server-side checks, in order:

      1. token signature/expiry/kind against SECRET_KEY (no DB round-trip);
      2. the entry exists, is ``promoted`` and its offer window is open;
      3. the claiming WhatsApp number matches the entry's attendee phone
         (a forwarded or stolen offer cannot be redeemed by another number);
      4. the claim itself is an atomic conditional UPDATE (WHERE status=
         'promoted') so two concurrent claims cannot both book the slot;
      5. the booking is created through the engine (slot re-validation, Redis
         locks, exclusion constraint). On engine failure the entry reverts to
         ``promoted`` so the offer is never lost.

    Returns a human-readable reply for the WhatsApp conversation.
    """
    payload = verify_payload(offer_token, dj.SECRET_KEY)
    if not payload or payload.get("k") != "waitlist_offer":
        return "This claim link is invalid or has expired. Please book directly on the booking page."
    if int(payload.get("exp") or 0) < int(utcnow().timestamp()):
        return "This claim offer has expired. Reply LATER and we will check the next available slot."
    entry_id = str(payload.get("e") or "")
    start_raw = str(payload.get("s") or "")
    if not entry_id or not start_raw:
        return "This claim link is invalid or has expired. Please book directly on the booking page."

    entry = WaitlistEntry.objects.filter(id=entry_id).select_related("event_type", "event_type__org").first()
    if not entry:
        return "This claim link is invalid or has expired. Please book directly on the booking page."
    claim_phone = _normalize_phone(phone)
    entry_phone = _normalize_phone(entry.attendee_phone)
    if not claim_phone or not entry_phone or not (
        claim_phone == entry_phone or claim_phone.endswith(entry_phone[-9:]) or entry_phone.endswith(claim_phone[-9:])
    ):
        return "For security, this offer can only be claimed from the phone number that joined the waitlist."
    if entry.status != "promoted":
        return "No active offer for this entry. Reply STATUS to check your waitlist position."
    if entry.promoted_expires_at and entry.promoted_expires_at < utcnow():
        return "This claim offer has expired. Reply LATER and we will check the next available slot."
    try:
        slot_start = datetime.fromisoformat(start_raw)
    except ValueError:
        return "This claim link is invalid or has expired. Please book directly on the booking page."
    if slot_start.tzinfo is None:
        slot_start = slot_start.replace(tzinfo=timezone.utc)

    # Atomic claim BEFORE booking (mirrors the engine claim route).
    claimed = WaitlistEntry.objects.filter(id=entry.id, status="promoted").update(status="claimed")
    if claimed != 1:
        return "Someone else just claimed this slot. Reply STATUS to check your waitlist position."

    et = entry.event_type
    duration = et.duration_minutes
    if et.duration_options:
        duration = min(et.duration_options) or et.duration_minutes
    booking_payload = {
        "event_type_id": str(et.id),
        "start": slot_start.astimezone(timezone.utc).isoformat(),
        "duration_minutes": duration,
        "attendee": {
            "name": entry.attendee_name,
            "email": entry.attendee_email,
            "phone": entry.attendee_phone,
            "timezone": entry.attendee_timezone if hasattr(entry, "attendee_timezone") else (et.org.default_timezone or "UTC"),
        },
        "answers": {},
        "idempotency_key": f"waitlist-claim-{entry.id}",
    }
    from core.engine_client import engine_request

    try:
        engine_request("POST", "/bookings", json_body=booking_payload)
    except Exception:  # noqa: BLE001 — engine down: keep the offer alive
        WaitlistEntry.objects.filter(id=entry.id, status="claimed").update(status="promoted")
        return "We could not secure the slot right now — your offer is still active. Please try again shortly."

    WaitlistEntry.objects.filter(id=entry.id).update(
        promoted_expires_at=None,
        updated_at=utcnow(),
    )
    return f"Done — your {et.name} is booked for {slot_start.astimezone(ZoneInfo(et.org.default_timezone or 'UTC')).strftime('%A, %d %B %Y, %H:%M')} ({et.org.default_timezone or 'UTC'}). A confirmation email is on its way."


def send_booking_confirmation_email(booking_id: str) -> None:
    """Direct queue path used by Django-side booking creation (host flows)."""
    b = Booking.objects.select_related("event_type", "host_user", "org").filter(id=booking_id).first()
    if not b:
        return
    et = b.event_type
    tz = ZoneInfo(b.attendee_timezone or "UTC")
    when_local = b.starts_at.astimezone(tz)
    ics = booking_ics(
        uid=f"{b.id}@aetherschedule",
        title=et.name,
        starts_at=b.starts_at,
        ends_at=b.ends_at,
        organizer_name=b.host_user.display_name or b.host_user.full_name or b.host_user.email,
        organizer_email=b.host_user.email,
        attendee_name=b.attendee_name,
        attendee_email=b.attendee_email,
        location=b.location_value or b.location_type,
        description=f"{et.name} with {b.host_user.display_name or b.host_user.email}",
    )
    queue_email(
        key="booking_confirmation",
        to_email=b.attendee_email,
        locale=_locale_for(b),
        context={
            "event_name": et.name,
            "when_local": when_local.strftime("%A, %d %B %Y, %H:%M"),
            "attendee_tz": str(tz),
            "host_name": b.host_user.display_name or b.host_user.full_name or b.host_user.email,
            "location": b.location_value or b.location_type,
            "manage_url": f"{SITE}/booking/{b.id}/manage",
            "ics_url": f"{SITE}/api/v1/public/bookings/{b.id}/ics",
            "date_local": when_local.date().isoformat(),
            "time_local": when_local.strftime("%H:%M"),
        },
        attachments=[ics_attachment(ics)],
    )


def series_expand(max_days_ahead: int = 90) -> int:
    """Materialize upcoming instances for active RRULE series (skipping conflicts).

    Occurrence iteration always terminates: occurrences past the horizon BREAK
    the loop (RRULEs without COUNT/UNTIL are infinite) and iteration is capped
    at SERIES_EXPAND_MAX_OCCURRENCES occurrences per series per sweep."""
    from dateutil.rrule import rrulestr

    created = 0
    now = utcnow()
    horizon = now + timedelta(days=max_days_ahead)
    for series in BookingSeries.objects.filter(status="active").select_related("event_type", "host_user"):
        try:
            rule = rrulestr(f"DTSTART:{series.starts_at.strftime('%Y%m%dT%H%M%SZ')}\nRRULE:{series.rrule}")
        except Exception:
            continue
        existing_starts = set(
            Booking.objects.filter(series=series, status__in=ACTIVE_BOOKING_STATUSES).values_list("starts_at", flat=True)
        )
        seen = 0
        for occ in rule:
            seen += 1
            if occ <= now:
                continue  # keep skip-past-start semantics: the anchor already exists
            if occ > horizon or seen > SERIES_EXPAND_MAX_OCCURRENCES:
                break  # infinite RRULEs terminate here, not by exhausting the generator
            if occ in existing_starts:
                continue
            et = series.event_type
            dur = timedelta(minutes=series.duration_minutes)
            try:
                Booking.objects.create(
                    org_id=series.org_id,
                    event_type=et,
                    host_user=series.host_user,
                    series=series,
                    starts_at=occ,
                    ends_at=occ + dur,
                    duration_minutes=series.duration_minutes,
                    exclusive_slot=et.capacity == 1,
                    status="confirmed",
                    location_type=et.location_type,
                    location_value=et.location_value,
                    attendee_name=series.attendee_name,
                    attendee_email=series.attendee_email,
                )
                created += 1
            except Exception:
                continue  # instance collides with another booking — exception instance
    return created


# --- server-side booking mutations (Aether X, WhatsApp, autonomous agent) ------
#
# The engine owns slot re-validation and all lifecycle side effects (outbox
# emails, webhook dispatch, waitlist checks, Redis pub/sub). Django reaches it
# with the booking's signed management token — the same guest-management
# credential, HMAC-signed with the shared SECRET_KEY — so no user JWT or API
# key ever needs to travel between the services.


def _mgmt_request(booking_id: str, method: str, path_suffix: str, json_body: dict | None = None) -> dict:
    from core.engine_client import engine_request
    from core.securetokens import issue_management_token

    return engine_request(
        method, f"/bookings/{booking_id}/{path_suffix}",
        json_body=json_body,
        params={"t": issue_management_token(booking_id)},
    )


def cancel_booking_host(booking_id: str, ctx, reason: str | None = None,
                        quiet: bool = False) -> dict:
    """Cancel on behalf of an authenticated context (Aether X / WhatsApp).

    ctx exposes .user and .org; tenant isolation is re-checked here before the
    engine call."""
    from apps.scheduling.models import Booking

    booking = (Booking.objects.filter(id=booking_id)
               .select_related("event_type")
               .filter(Q(host_user=ctx.user) | Q(attendee_email=ctx.user.email), org=ctx.org)
               .first())
    from core.api import ApiError

    if not booking or booking.status not in ("hold", "pending_approval", "confirmed"):
        if quiet:
            return {"cancelled": False, "id": str(booking_id), "error": "not active or out of scope"}
        raise ApiError(404, "not_found", "Active booking not found in your scope.")
    try:
        _mgmt_request(str(booking.id), "POST", "cancel", {"reason": reason or "cancelled via Aether X"})
    except Exception as exc:  # noqa: BLE001 — mapped to a structured error below
        if quiet:
            return {"cancelled": False, "id": str(booking_id),
                    "error": getattr(exc, "message", None) or str(exc)}
        if isinstance(exc, ApiError):
            raise
        raise ApiError(502, "engine_error", str(exc)) from exc
    return {"cancelled": True, "id": str(booking.id),
            "undo": {"booking_id": str(booking.id), "starts_at": booking.starts_at.isoformat()}}


def cancel_booking_guest(booking, reason: str = "Cancelled via WhatsApp") -> None:
    """Guest-side cancellation (no auth context — booking row already resolved)."""
    _mgmt_request(str(booking.id), "POST", "cancel", {"reason": reason})


def reschedule_booking_host(booking_id: str, new_start: str, ctx) -> dict:
    """Reschedule on behalf of an authenticated context; engine re-validates."""
    from apps.scheduling.models import Booking

    booking = (Booking.objects.filter(id=booking_id)
               .filter(Q(host_user=ctx.user) | Q(attendee_email=ctx.user.email), org=ctx.org)
               .first())
    if not booking or booking.status not in ("hold", "pending_approval", "confirmed"):
        return {"error": "active booking not found in your scope"}
    from core.api import ApiError

    try:
        _mgmt_request(str(booking.id), "POST", "reschedule", {"start": new_start})
    except ApiError as exc:
        return {"error": exc.message}
    return {"rescheduled": True, "id": str(booking.id), "new_start": new_start}
