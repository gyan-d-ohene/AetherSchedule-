"""Auto-provisioned video conferencing rooms.

Event types with video_provider google_meet / ms_teams / zoom get a unique
join URL attached at booking confirmation time:

* google_meet  — Google Calendar conferenceData (needs the host's google account);
* ms_teams     — Microsoft Graph onlineMeetings (host's microsoft account);
* zoom         — Zoom users/{me}/meetings (host's zoom account).

Every function returns (join_url, provider_ref) or (None, error_message) when
the host has no usable connection — booking flows degrade gracefully to the
plain booking page (never block a booking on conference provisioning).
"""
from __future__ import annotations

import base64
import os
from datetime import timedelta

from aether_shared.utils import utcnow

from core.crypto import decrypt_secret
from core.integrations.nango import account_access_token
from core.integrations.providers import (
    IntegrationError, http_delete, http_get, http_patch, http_post,
)


def _host_account(provider: str, host_user):
    from apps.platform.models import ConnectedAccount

    map_provider = {"google_meet": "google", "ms_teams": "microsoft", "zoom": "zoom"}
    account = (ConnectedAccount.objects.filter(user=host_user, provider=map_provider.get(provider, provider),
                                               revoked_at__isnull=True)
               | ConnectedAccount.objects.filter(org=host_user.orgs.first(), provider=map_provider.get(provider, provider),
                                                 revoked_at__isnull=True)
               ).first()
    if account is None or not account.is_active:
        return None
    if account.token_expires_at and account.token_expires_at <= utcnow() and not account.refresh_token_enc:
        return None
    return account


def _booking_window(booking) -> dict:
    return {
        "start": booking.starts_at,
        "end": booking.ends_at,
        "topic": f"{booking.event_type.name} — {booking.attendee_name}",
    }


def provision_room(booking) -> tuple[str | None, str | None]:
    """Entry point. Returns (join_url, error). Never raises."""
    et = booking.event_type
    provider = getattr(et, "video_provider", "none")
    if provider in ("none", "", None) or booking.location_type != "video":
        return None, None
    try:
        if provider == "google_meet":
            return _meet(booking)
        if provider == "ms_teams":
            return _teams(booking)
        if provider == "zoom":
            return _zoom(booking)
    except IntegrationError as exc:
        return None, exc.message
    except Exception as exc:  # noqa: BLE001 — provisioning must never break bookings
        return None, str(exc)
    return None, None


def _meet(booking) -> tuple[str | None, str | None]:
    """Google Meet via Calendar API conferenceData on the host's primary calendar."""
    account = _host_account("google_meet", booking.host_user)
    if not account:
        return None, "host has no connected Google account"
    token = account_access_token(account)
    cal = account.calendars.filter(is_primary=True).first()
    calendar_id = cal.external_calendar_id if cal else "primary"
    data = http_post(
        "google",
        f"https://www.googleapis.com/calendar/v3/calendars/{calendar_id}/events",
        token=token,
        json_body={
            "summary": _booking_window(booking)["topic"],
            "start": {"dateTime": booking.starts_at.isoformat().replace("+00:00", "Z")},
            "end": {"dateTime": booking.ends_at.isoformat().replace("+00:00", "Z")},
            "conferenceData": {
                "createRequest": {
                    "requestId": f"aether-{booking.id}",
                    "conferenceSolutionKey": {"type": "eventHangout"},
                }
            },
        },
        params={"conferenceDataVersion": 1},
    )
    entry_points = (data.get("conferenceData") or {}).get("entryPoints") or []
    join = next((ep.get("uri") for ep in entry_points if ep.get("entryPointType") == "video"), None)
    return join, None if join else "no entry point returned"


def _teams(booking) -> tuple[str | None, str | None]:
    """Microsoft Teams via Graph onlineMeetings."""
    account = _host_account("ms_teams", booking.host_user)
    if not account:
        return None, "host has no connected Microsoft account"
    token = account_access_token(account)
    me = http_get("microsoft", "https://graph.microsoft.com/v1.0/me", token=token)
    organizer_id = me.get("id")
    data = http_post(
        "microsoft",
        f"https://graph.microsoft.com/v1.0/users/{organizer_id}/onlineMeetings",
        token=token,
        json_body={
            "startDateTime": booking.starts_at.isoformat(),
            "endDateTime": booking.ends_at.isoformat(),
            "subject": _booking_window(booking)["topic"],
        },
    )
    join = (data.get("joinWebUrl") or data.get("joinUrl"))
    return join, None if join else "no join url returned"


def _zoom(booking) -> tuple[str | None, str | None]:
    """Zoom scheduled meeting on the host's account."""
    account = _host_account("zoom", booking.host_user)
    if not account:
        return None, "host has no connected Zoom account"
    token = account_access_token(account)
    me = http_get("zoom", "https://api.zoom.us/v2/users/me", token=token)
    user_id = me.get("id", "me")
    data = http_post(
        "zoom",
        f"https://api.zoom.us/v2/users/{user_id}/meetings",
        token=token,
        json_body={
            "topic": _booking_window(booking)["topic"],
            "type": 2,  # scheduled
            "start_time": booking.starts_at.isoformat().replace("+00:00", "Z"),
            "duration": max(5, int((booking.ends_at - booking.starts_at).total_seconds() // 60)),
            "timezone": "UTC",
            "settings": {"join_before_host": False, "waiting_room": True},
        },
    )
    join = data.get("join_url")
    return join, None if join else "no join url returned"


def update_room(booking) -> tuple[str | None, str | None]:
    """Reschedule the provisioned meeting (best effort)."""
    provider = getattr(booking.event_type, "video_provider", "none")
    ref = booking.location_value
    if provider == "zoom" and ref and "zoom.us" in ref:
        account = _host_account("zoom", booking.host_user)
        meeting_id = _zoom_meeting_id(ref)
        if account and meeting_id:
            token = account_access_token(account)
            try:
                http_patch("zoom", f"https://api.zoom.us/v2/meetings/{meeting_id}", token=token, json_body={
                    "start_time": booking.starts_at.isoformat().replace("+00:00", "Z"),
                    "duration": max(5, int((booking.ends_at - booking.starts_at).total_seconds() // 60)),
                })
            except IntegrationError as exc:
                return None, exc.message
    return booking.location_value, None


def delete_room(booking) -> bool:
    """Cancel/remove the provisioned meeting on booking cancellation."""
    provider = getattr(booking.event_type, "video_provider", "none")
    ref = booking.location_value
    if provider == "zoom" and ref and "zoom.us" in ref:
        account = _host_account("zoom", booking.host_user)
        meeting_id = _zoom_meeting_id(ref)
        if account and meeting_id:
            token = account_access_token(account)
            try:
                http_delete("zoom", f"https://api.zoom.us/v2/meetings/{meeting_id}", token=token)
                return True
            except IntegrationError:
                return False
    # Meet/Teams rooms live inside the mirrored calendar event, removed by
    # calendar_sync.calendar_delete_event on the same cancellation path.
    return False


def _zoom_meeting_id(join_url: str) -> str | None:
    tail = join_url.rstrip("/").split("/")[-1]
    digits = "".join(c for c in tail if c.isdigit())
    return digits or None
