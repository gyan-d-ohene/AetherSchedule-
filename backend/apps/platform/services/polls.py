"""Group meeting polls — consensus detection and automatic booking.

book_consensus_candidates() runs on the Celery beat (poll_consensus_sweep):
for every open poll where all required votes are in, the option with the most
unique voters (ties → earliest start) is locked: a confirmed booking is made
via the engine, the video room provisioned, invites dispatched and the poll
marked booked. Non-winning voters receive a polite notice.
"""
from __future__ import annotations

from datetime import timedelta

from aether_shared.utils import utcnow


def poll_status(poll) -> dict:
    """Live tally for one poll (public payload)."""
    options = []
    for opt in poll.options.all():
        voters = [{"name": v.voter_name, "email": v.voter_email} for v in opt.votes.all()]
        options.append({
            "id": str(opt.id),
            "starts_at": opt.starts_at.isoformat(),
            "ends_at": opt.ends_at.isoformat(),
            "votes": len(voters),
            "voters": voters,
        })
    return {
        "id": str(poll.id), "title": poll.title, "status": poll.status,
        "timezone": poll.timezone, "required_votes": poll.required_votes,
        "participants": poll.participants, "options": options,
        "expires_at": poll.expires_at.isoformat() if poll.expires_at else None,
        "booking_id": str(poll.booking_id) if poll.booking_id else None,
    }


def consensus_option(poll):
    """The winning option when all required votes are in (or None)."""
    required = max(1, int(poll.required_votes))
    counts = [(len(opt.votes.all()), opt) for opt in poll.options.all()]
    total_participants = len(poll.participants or [])
    if total_participants and poll.votes.values("voter_email").distinct().count() < required:
        return None
    if not any(c > 0 for c, _ in counts):
        return None
    # most unique voters wins; ties break to the earliest start (deterministic)
    counts.sort(key=lambda pair: (-pair[0], pair[1].starts_at))
    top_count, top = counts[0]
    if total_participants and top_count < required:
        return None
    if not total_participants and top_count < required:
        return None
    return top


def book_consensus_candidates() -> int:
    """Book every poll whose votes are complete. Returns the number booked."""
    from apps.scheduling.models import Booking, GroupPoll

    booked = 0
    for poll in GroupPoll.objects.filter(status="open"):
        if poll.expires_at and poll.expires_at < utcnow():
            poll.status = "expired"
            poll.save(update_fields=["status", "updated_at"])
            continue
        if not poll.event_type:
            continue
        winner = consensus_option(poll)
        if winner is None:
            continue
        booking = _book_winner(poll, winner)
        if booking:
            poll.status = "booked"
            poll.booking = booking
            poll.save(update_fields=["status", "booking", "updated_at"])
            _notify_poll_result(poll, winner)
            booked += 1
    return booked


def _book_winner(poll, winner):
    """Create the confirmed booking.

    Primary path: the FastAPI engine (slot re-validation, locks, outbox side
    effects). Degraded path (engine unreachable): a direct transactional insert
    with a host-conflict check — the engine's exclusion constraint stays the
    authoritative guard the moment the engine is back."""
    from apps.scheduling.models import Booking

    from core.engine_client import engine_request

    host = poll.host_user or poll.event_type.owner_user or poll.event_type.org.owner
    payload = {
        "event_type_id": str(poll.event_type_id),
        "start": winner.starts_at.isoformat(),
        "attendee": {
            "name": (poll.participants or [{}])[0].get("name") or "Group meeting",
            "email": (poll.participants or [{}])[0].get("email") or "",
            "timezone": poll.timezone or "UTC",
        },
        "answers": {},
    }
    try:
        data = engine_request("POST", "/bookings", json_body=payload)
        booking_id = (data.get("booking") or {}).get("id")
        if not booking_id:
            return None
        return Booking.objects.filter(id=booking_id).first()
    except Exception:  # noqa: BLE001 — engine down: degraded direct booking
        return _direct_booking(poll, winner, host)


def _direct_booking(poll, winner, host):
    """Transactional fallback booking (engine unavailable)."""
    from datetime import timedelta

    from django.db import transaction

    from apps.scheduling.models import Booking, BookingEvent

    et = poll.event_type
    start = winner.starts_at
    end = start + timedelta(minutes=et.duration_minutes)
    with transaction.atomic():
        conflict = Booking.objects.filter(
            host_user=host, status__in=("hold", "pending_approval", "confirmed", "pending_payment"),
            starts_at__lt=end, ends_at__gt=start, exclusive_slot=True).exists()
        if conflict:
            return None
        booking = Booking.objects.create(
            org=poll.org, event_type=et, host_user=host,
            starts_at=start, ends_at=end, duration_minutes=et.duration_minutes,
            status="confirmed", approved_at=utcnow(),
            location_type=et.location_type, location_value=et.location_value,
            attendee_name=(poll.participants or [{}])[0].get("name") or "Group meeting",
            attendee_email=(poll.participants or [{}])[0].get("email") or "",
            attendee_timezone=poll.timezone or "UTC",
        )
        BookingEvent.objects.create(booking=booking, event_type="created",
                                    metadata={"source": "group_poll", "poll_id": str(poll.id)})
    return booking


def _notify_poll_result(poll, winner) -> None:
    from apps.platform.models import OutboxEvent

    from core.integrations.video import provision_room

    booking = poll.booking
    if booking:
        join_url, _ = provision_room(booking)
        if join_url and not booking.location_value:
            booking.location_value = join_url
            booking.save(update_fields=["location_value"])
    for participant in poll.participants or []:
        email = participant.get("email")
        if not email:
            continue
        OutboxEvent.objects.create(event_type="email.send", payload={
            "key": "poll_booked", "to": email, "locale": poll.org.default_locale or "en",
            "context": {
                "event_name": poll.title,
                "when_local": winner.starts_at.strftime("%A, %d %B %Y, %H:%M"),
                "manage_url": f"{_site_url()}/booking/{booking.id}/manage" if booking else "",
            },
        })


def _site_url() -> str:
    from django.conf import settings

    return settings.SITE_URL
