"""RFC 5545 ICS builders — pure functions shared by Django (emails, feeds,
downloads) and FastAPI (engine-generated invitations)."""
from __future__ import annotations

import base64
from datetime import datetime, timezone
from urllib.parse import quote


def _ics_dt(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    """RFC 5545 §3.1 — content lines must not exceed 75 octets."""
    out, encoded = [], line.encode("utf-8")
    first = True
    while len(encoded) > 75:
        cut = 75 if first else 74
        chunk = encoded[:cut]
        while chunk and (chunk[-1] & 0xC0) == 0x80:
            chunk = chunk[:-1]
        out.append((chunk.decode("utf-8") if first else " " + chunk.decode("utf-8")))
        encoded = encoded[len(chunk):]
        first = False
    out.append(encoded.decode("utf-8") if first else " " + encoded.decode("utf-8"))
    return "\r\n".join(out)


def booking_ics(
    *,
    uid: str,
    title: str,
    starts_at: datetime,
    ends_at: datetime,
    organizer_name: str,
    organizer_email: str,
    attendee_name: str,
    attendee_email: str,
    location: str,
    description: str,
    status: str = "CONFIRMED",
    sequence: int = 0,
    method: str = "REQUEST",
    manage_url: str | None = None,
) -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//AetherSchedule//EN",
        "CALSCALE:GREGORIAN",
        f"METHOD:{method}",
        "BEGIN:VEVENT",
        f"UID:{_escape(uid)}",
        f"SEQUENCE:{sequence}",
        f"DTSTAMP:{_ics_dt(datetime.now(timezone.utc))}",
        f"DTSTART:{_ics_dt(starts_at)}",
        f"DTEND:{_ics_dt(ends_at)}",
        f"SUMMARY:{_escape(title)}",
        f"STATUS:{'CANCELLED' if status == 'CANCELLED' else 'CONFIRMED'}",
        f"ORGANIZER;CN={_escape(organizer_name)}:mailto:{organizer_email}",
        f"ATTENDEE;CN={_escape(attendee_name)};ROLE=REQ-PARTICIPANT;PARTSTAT="
        f"{'DECLINED' if status == 'CANCELLED' else 'ACCEPTED'}:mailto:{attendee_email}",
    ]
    if location:
        lines.append(f"LOCATION:{_escape(location)}")
    if description:
        # slice BEFORE escaping so a cut can never split an escape sequence
        lines.append(f"DESCRIPTION:{_escape(description[:900])}")
    if manage_url:
        lines.append(f"URL:{_escape(manage_url)}")
    lines += [
        "BEGIN:VALARM",
        "TRIGGER:-PT15M",
        "ACTION:DISPLAY",
        "DESCRIPTION:Reminder",
        "END:VALARM",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return "\r\n".join(_fold(l) for l in lines) + "\r\n"


def feed_ics(events: list[dict]) -> str:
    """Read-only subscription feed (METHOD:PUBLISH)."""
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//AetherSchedule//Feed//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:AetherSchedule",
    ]
    now = _ics_dt(datetime.now(timezone.utc))
    for ev in events:
        lines += [
            "BEGIN:VEVENT",
            f"UID:{_escape(ev['uid'])}",
            f"DTSTAMP:{now}",
            f"DTSTART:{_ics_dt(ev['starts_at'])}",
            f"DTEND:{_ics_dt(ev['ends_at'])}",
            f"SUMMARY:{_escape(ev['title'])}",
            f"STATUS:{'CANCELLED' if ev.get('status') == 'cancelled' else 'CONFIRMED'}",
            # slice BEFORE escaping so a cut can never split an escape sequence
            f"DESCRIPTION:{_escape(ev.get('description', '')[:900])}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(l) for l in lines) + "\r\n"


def ics_attachment(content: str) -> dict:
    """Attachment payload for outbox emails."""
    return {
        "name": "invite.ics",
        "content_b64": base64.b64encode(content.encode("utf-8")).decode(),
        "mime": "text/calendar; charset=utf-8; method=REQUEST",
    }


def google_calendar_deep_link(*, title: str, starts_at: datetime, ends_at: datetime, details: str, location: str) -> str:
    """A URL, not an API call."""
    fmt = "%Y%m%dT%H%M%SZ"
    return (
        "https://calendar.google.com/calendar/render?action=TEMPLATE"
        f"&text={quote(title)}"
        f"&dates={starts_at.astimezone(timezone.utc).strftime(fmt)}/{ends_at.astimezone(timezone.utc).strftime(fmt)}"
        f"&details={quote(details)}"
        f"&location={quote(location)}"
    )
