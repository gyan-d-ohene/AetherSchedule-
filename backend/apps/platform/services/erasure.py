"""GDPR right-to-erasure + data portability.

erase_data_subject   — irreversible removal of one data subject's personal
                       data inside one org (bookings, waitlist entries, poll
                       votes, notification targets); free-text fields are
                       scrubbed, rows that must survive for accounting keep
                       only the minimum lawful data with the identity removed.
export_data_subject  — JSON data-portability export for one subject.
"""
from __future__ import annotations

from django.db import transaction

from aether_shared.utils import utcnow

ERASED = "erased-person"


def erase_data_subject(org, email: str) -> dict:
    """Hard-delete / anonymize every row referencing the data subject."""
    from apps.platform.models import GroupPollVote, WhatsAppSession
    from apps.scheduling.models import Booking, WaitlistEntry

    bookings = Booking.objects.filter(org=org, attendee_email__iexact=email)
    bookings_summary = {"total": bookings.count(),
                        "completed": bookings.filter(status="completed").count(),
                        "upcoming": bookings.filter(status__in=("hold", "pending_approval", "confirmed")).count()}

    with transaction.atomic():
        # upcoming bookings must be cancelled (slot release + notifications) first
        for booking in bookings.filter(status__in=("hold", "pending_approval", "confirmed")):
            from apps.scheduling.services import cancel_booking_guest

            cancel_booking_guest(booking, reason="Data erasure request (GDPR)")
        # completed bookings keep financial records but lose the identity
        for booking in bookings:
            booking.attendee_name = ERASED
            booking.attendee_email = f"{ERASED}+{booking.id}@invalid"
            booking.attendee_phone = ""
            booking.answers = {}
            booking.internal_notes = ""
            booking.save(update_fields=["attendee_name", "attendee_email", "attendee_phone",
                                        "answers", "internal_notes", "updated_at"])
        wait = WaitlistEntry.objects.filter(org=org, attendee_email__iexact=email)
        wait_count = wait.count()
        wait.delete()
        votes = GroupPollVote.objects.filter(poll__org=org, voter_email__iexact=email)
        votes_count = votes.count()
        votes.delete()
        wa = WhatsAppSession.objects.filter(org=org, phone__icontains=email)
        wa_count = wa.count()
        wa.delete()

    return {"bookings_anonymized": bookings_summary["total"],
            "bookings_upcoming_cancelled": bookings_summary["upcoming"],
            "waitlist_deleted": wait_count, "poll_votes_deleted": votes_count,
            "whatsapp_sessions_deleted": wa_count, "executed_at": utcnow().isoformat()}


def export_data_subject(org, email: str) -> dict:
    """Data-portability JSON for one subject (bookings + waitlist + votes)."""
    from apps.platform.models import GroupPollVote
    from apps.scheduling.models import Booking, WaitlistEntry

    bookings = Booking.objects.filter(org=org, attendee_email__iexact=email)
    return {
        "email": email,
        "exported_at": utcnow().isoformat(),
        "bookings": [{
            "event_type": b.event_type.name, "starts_at": b.starts_at.isoformat(),
            "ends_at": b.ends_at.isoformat(), "status": b.status,
            "answers": b.answers, "created_at": b.created_at.isoformat(),
        } for b in bookings.order_by("-created_at")[:500]],
        "waitlist": list(WaitlistEntry.objects.filter(org=org, attendee_email__iexact=email)
                         .values("attendee_name", "status", "created_at")),
        "poll_votes": list(GroupPollVote.objects.filter(poll__org=org, voter_email__iexact=email)
                           .values("voter_name", "created_at")),
    }
