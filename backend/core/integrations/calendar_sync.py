"""Two-way calendar sync.

* fetch_busy            — external busy intervals (Google freeBusy, Microsoft
                          Graph getSchedule, CalDAV REPORT) for every connected
                          account with check_conflicts=True;
* apply_busy_blocks     — mirror those intervals into external_busy_blocks which
                          the engine's availability service reads directly;
* delta_sync_account    — Celery-driven delta sync (sync tokens / deltaLink)
                          with push-channel listeners (Google watch channels,
                          Microsoft Graph subscriptions);
* sync_booking_*        — create/update/delete the mirrored event on the
                          host's primary write calendar (with .ics fallback
                          already handled by core.mail attachments);
* register_watch        — subscribe to push notifications (seconds-fast edits).
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from aether_shared.utils import utcnow

from core.crypto import decrypt_secret
from core.integrations.nango import account_access_token
from core.integrations.providers import (
    IntegrationError, http_delete, http_get, http_patch, http_post,
)

WINDOW_DAYS = 60


def _window(days: int = WINDOW_DAYS) -> tuple[datetime, datetime]:
    start = utcnow() - timedelta(days=7)
    end = utcnow() + timedelta(days=days)
    return start.replace(microsecond=0), end.replace(microsecond=0)


def _fmt_google(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# busy fetch per provider
# ---------------------------------------------------------------------------


def fetch_busy(account, calendars) -> list[dict]:
    """[{external_calendar_id, uid, start, end, title}] — provider dispatch."""
    if account.provider == "google":
        return _fetch_busy_google(account, calendars)
    if account.provider == "microsoft":
        return _fetch_busy_microsoft(account, calendars)
    if account.provider == "caldav":
        return _fetch_busy_caldav(account, calendars)
    return []


def _fetch_busy_google(account, calendars) -> list[dict]:
    token = account_access_token(account)
    if not token:
        raise IntegrationError("google", "missing access token")
    start, end = _window()
    body = {
        "timeMin": _fmt_google(start),
        "timeMax": _fmt_google(end),
        "items": [{"id": c.external_calendar_id} for c in calendars],
    }
    data = http_post("google", "https://www.googleapis.com/calendar/v3/freeBusy",
                     token=token, json_body=body)
    out: list[dict] = []
    for cal in calendars:
        block = (data.get("calendars") or {}).get(cal.external_calendar_id) or {}
        for b in block.get("busy") or []:
            out.append({
                "external_calendar_id": cal.external_calendar_id,
                "uid": "",
                "start": datetime.fromisoformat(b["start"].replace("Z", "+00:00")),
                "end": datetime.fromisoformat(b["end"].replace("Z", "+00:00")),
                "title": "",
            })
    return out


def _fetch_busy_microsoft(account, calendars) -> list[dict]:
    token = account_access_token(account)
    if not token:
        raise IntegrationError("microsoft", "missing access token")
    start, end = _window()
    body = {
        "schedules": [c.external_calendar_id for c in calendars],
        "startTime": _fmt_google(start),
        "endTime": _fmt_google(end),
        "availabilityViewInterval": 30,
    }
    data = http_post("microsoft", "https://graph.microsoft.com/v1.0/me/calendar/getSchedule",
                     token=token, json_body=body)
    out: list[dict] = []
    for value in data.get("value") or []:
        cal_id = value.get("scheduleId", "")
        for item in value.get("scheduleItems") or []:
            out.append({
                "external_calendar_id": cal_id,
                "uid": item.get("iCalUId", ""),
                "start": datetime.fromisoformat(str(item["start"]).replace("Z", "+00:00")),
                "end": datetime.fromisoformat(str(item["end"]).replace("Z", "+00:00")),
                "title": item.get("subject", ""),
            })
    return out


def _fetch_busy_caldav(account, calendars) -> list[dict]:
    """CalDAV free-busy REPORT with basic auth (Apple iCloud & generic servers)."""
    url = os.environ.get("CALDAV_URL", "")
    if not url:
        raise IntegrationError("caldav", "CALDAV_URL not configured")
    username = os.environ.get("CALDAV_USERNAME", "")
    password = decrypt_secret(account.refresh_token_enc) or os.environ.get("CALDAV_PASSWORD", "")
    start, end = _window()
    body = (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//AetherSchedule//EN\r\n"
        "BEGIN:VFREEBUSY\r\n"
        f"DTSTAMP:{utcnow().strftime('%Y%m%dT%H%M%SZ')}\r\n"
        f"DTSTART:{start.strftime('%Y%m%dT%H%M%SZ')}\r\n"
        f"DTEND:{end.strftime('%Y%m%dT%H%M%SZ')}\r\n"
        "END:VFREEBUSY\r\nEND:VCALENDAR\r\n"
    )
    out: list[dict] = []
    for cal in calendars:
        try:
            resp = httpx_report(url.rstrip("/") + "/" + cal.external_calendar_id, body, username, password)
            out.extend(_parse_caldav_freebusy(resp, cal.external_calendar_id))
        except IntegrationError:
            continue  # one broken calendar must not block the others
    return out


def httpx_report(url: str, body: str, username: str, password: str) -> str:
    import httpx

    try:
        with httpx.Client(timeout=20.0) as client:
            resp = client.request(
                "REPORT", url, content=body, auth=(username, password),
                headers={"Content-Type": "text/calendar; charset=utf-8", "Depth": "1"},
            )
    except httpx.HTTPError as exc:
        raise IntegrationError("caldav", f"REPORT failed: {exc}") from exc
    if resp.status_code >= 400:
        raise IntegrationError("caldav", f"REPORT -> {resp.status_code}")
    return resp.text


def _parse_caldav_freebusy(text: str, calendar_id: str) -> list[dict]:
    """Minimal iCalendar FREEBUSY parser (PERIOD form)."""
    out: list[dict] = []
    for line in text.splitlines():
        if not line.upper().startswith("FREEBUSY"):
            continue
        value = line.split(":", 1)[1] if ":" in line else ""
        for period in value.split(","):
            if "/" not in period:
                continue
            s, e = period.split("/", 1)
            try:
                start = _parse_ics_dt(s)
                end = _parse_ics_dt(e)
            except (ValueError, IndexError):
                continue
            if end > start:
                out.append({"external_calendar_id": calendar_id, "uid": "",
                            "start": start, "end": end, "title": ""})
    return out


def _parse_ics_dt(value: str) -> datetime:
    value = value.strip().rstrip("Z")
    if "T" in value:
        return datetime.strptime(value, "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
    return datetime.strptime(value, "%Y%m%d").replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# busy-block mirroring (engine consumption)
# ---------------------------------------------------------------------------


def apply_busy_blocks(user, account, busy: list[dict]) -> int:
    """Replace the account's external_busy_blocks rows with the fresh fetch."""
    from apps.accounts.models import User
    from apps.platform.models import ExternalBusyBlock

    ExternalBusyBlock.objects.filter(account=account).delete()
    rows = []
    for b in busy:
        if b["end"] <= b["start"]:
            continue
        rows.append(ExternalBusyBlock(
            user=user, account=account,
            external_calendar_id=b.get("external_calendar_id", ""),
            external_event_uid=b.get("uid", "") or "",
            starts_at=b["start"], ends_at=b["end"], title=b.get("title", "")[:500],
            source=account.provider,
        ))
    if rows:
        ExternalBusyBlock.objects.bulk_create(rows, batch_size=200)
    return len(rows)


# ---------------------------------------------------------------------------
# delta sync + push channels
# ---------------------------------------------------------------------------


def delta_sync_account(account) -> dict:
    """Delta-sync every calendar of one account. Returns per-calendar stats."""
    from apps.platform.models import CalendarSyncState

    token = account_access_token(account)
    if not token:
        return {"ok": False, "error": "missing access token"}
    stats = {"ok": True, "calendars": []}
    for cal in account.calendars.all():
        try:
            if account.provider == "google":
                n = _delta_sync_google(account, cal, token)
            elif account.provider == "microsoft":
                n = _delta_sync_microsoft(account, cal, token)
            else:
                n = _full_resync_busy(account, cal)
            cal.last_synced_at = utcnow()
            cal.last_sync_error = ""
            cal.save(update_fields=["last_synced_at", "last_sync_error"])
            stats["calendars"].append({"calendar_id": cal.external_calendar_id, "events": n})
        except IntegrationError as exc:
            cal.last_sync_error = exc.message[:500]
            cal.save(update_fields=["last_sync_error"])
            stats["calendars"].append({"calendar_id": cal.external_calendar_id, "error": exc.message})
    return stats


def _delta_sync_google(account, cal, token) -> int:
    """Incremental sync via syncToken; falls back to a full windowed pull."""
    from apps.platform.models import ExternalBusyBlock

    params: dict = {"maxResults": 2500, "singleEvents": True, "orderBy": "startTime",
                    "timeMin": _fmt_google(_window()[0]), "timeMax": _fmt_google(_window()[1])}
    if cal.sync_cursor:
        params = {"syncToken": cal.sync_cursor, "maxResults": 2500}
    try:
        data = http_get("google", f"https://www.googleapis.com/calendar/v3/calendars/{cal.external_calendar_id}/events",
                        token=token, params=params)
    except IntegrationError as exc:
        if "Sync token is no longer valid" in exc.message or "410" in exc.message:
            cal.sync_cursor = ""
            cal.save(update_fields=["sync_cursor"])
            return _delta_sync_google(account, cal, token)
        raise
    items = data.get("items") or []
    _replace_busy_for_calendar(account, cal, [
        {"uid": i.get("iCalUID", str(i.get("id", ""))), "title": i.get("summary", ""),
         "start": _google_event_start(i), "end": _google_event_end(i)}
        for i in items
        if not i.get("transparency") == "transparent" and i.get("status") != "cancelled"
        and _google_event_start(i) is not None and _google_event_end(i) is not None
    ])
    cursor = data.get("nextSyncToken")
    if cursor:
        cal.sync_cursor = cursor
        cal.save(update_fields=["sync_cursor"])
    return len(items)


def _google_event_start(item: dict):
    s = (item.get("start") or {}).get("dateTime") or (item.get("start") or {}).get("date")
    if not s:
        return None
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _google_event_end(item: dict):
    s = (item.get("end") or {}).get("dateTime") or (item.get("end") or {}).get("date")
    if not s:
        return None
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _delta_sync_microsoft(account, cal, token) -> int:
    from apps.platform.models import ExternalBusyBlock

    if cal.sync_cursor.startswith("https://"):
        url = cal.sync_cursor
        data = http_get("microsoft", url, token=token)
    else:
        data = http_get("microsoft", f"https://graph.microsoft.com/v1.0/me/calendars/{cal.external_calendar_id}/calendarView/delta",
                        token=token, params={"startDateTime": _fmt_google(_window()[0]), "endDateTime": _fmt_google(_window()[1])})
    items = data.get("value") or []
    _replace_busy_for_calendar(account, cal, [
        {"uid": i.get("iCalUId", str(i.get("id", ""))), "title": i.get("subject", ""),
         "start": datetime.fromisoformat(str(i["start"]["dateTime"]).replace("Z", "+00:00")) if i.get("start") else None,
         "end": datetime.fromisoformat(str(i["end"]["dateTime"]).replace("Z", "+00:00")) if i.get("end") else None}
        for i in items
        if i.get("isCancelled") is not True and i.get("@removed") is None and i.get("start") and i.get("end")
    ])
    link = data.get("@odata.deltaLink")
    if link:
        cal.sync_cursor = "https://graph.microsoft.com/v1.0/" + link.lstrip("/")
        cal.save(update_fields=["sync_cursor"])
    return len(items)


def _full_resync_busy(account, cal) -> int:
    busy = fetch_busy(account, [cal])
    apply_busy_blocks(account.user, account, busy)
    return len(busy)


def _replace_busy_for_calendar(account, cal, events: list[dict]) -> None:
    """Push the calendar's busy events into external_busy_blocks (delete+recreate)."""
    from apps.platform.models import ExternalBusyBlock

    ExternalBusyBlock.objects.filter(account=account, external_calendar_id=cal.external_calendar_id).delete()
    rows = []
    for ev in events:
        if ev["start"] is None or ev["end"] is None or ev["end"] <= ev["start"]:
            continue
        rows.append(ExternalBusyBlock(
            user=account.user, account=account, external_calendar_id=cal.external_calendar_id,
            external_event_uid=ev.get("uid", ""), starts_at=ev["start"], ends_at=ev["end"],
            title=ev.get("title", "")[:500], source=account.provider,
        ))
    if rows:
        ExternalBusyBlock.objects.bulk_create(rows, batch_size=200)


def register_watch(account, cal, site_url: str) -> dict:
    """Push-channel subscription so external edits land within seconds."""
    token = account_access_token(account)
    if account.provider == "google":
        data = http_post("google", f"https://www.googleapis.com/calendar/v3/calendars/{cal.external_calendar_id}/events/watch",
                         token=token, json_body={
                             "id": f"aether-watch-{cal.id}", "type": "web_hook",
                             "address": f"{site_url.rstrip('/')}/api/v1/public/webhooks/google",
                             "token": f"cal:{cal.id}",
                         })
        cal.watch_channel_id = data.get("id", "")
        cal.sync_cursor = cal.sync_cursor or data.get("resourceId", "")
        import datetime as _dt

        cal.watch_expires_at = utcnow() + _dt.timedelta(seconds=int(data.get("expiration", 86400000)) / 1000)
        cal.save(update_fields=["watch_channel_id", "sync_cursor", "watch_expires_at"])
        return data
    if account.provider == "microsoft":
        data = http_post("microsoft", "https://graph.microsoft.com/v1.0/subscriptions",
                         token=token, json_body={
                             "changeType": "created,updated,deleted",
                             "notificationUrl": f"{site_url.rstrip('/')}/api/v1/public/webhooks/microsoft",
                             "resource": f"/me/calendars/{cal.external_calendar_id}/events",
                             "expirationDateTime": _fmt_google(utcnow() + timedelta(days=3)),
                         })
        cal.watch_channel_id = data.get("id", "")
        import datetime as _dt

        cal.watch_expires_at = datetime.fromisoformat(str(data.get("expirationDateTime", "")).replace("Z", "+00:00")) if data.get("expirationDateTime") else None
        cal.save(update_fields=["watch_channel_id", "watch_expires_at"])
        return data
    return {}


# ---------------------------------------------------------------------------
# write-back: mirror bookings onto the host's primary external calendar
# ---------------------------------------------------------------------------


def primary_calendar_event_payload(booking, et, host_name: str) -> dict:
    """Google/Microsoft event body for a booking mirror."""
    start = booking.starts_at
    end = booking.ends_at
    title = f"{et.name} — {booking.attendee_name}"
    description = f"{et.name} with {host_name}\nAttendee: {booking.attendee_name} <{booking.attendee_email}>"
    location = booking.location_value or ""
    return {"start": start, "end": end, "title": title, "description": description, "location": location}


def calendar_create_event(account, booking, et, host_name) -> str | None:
    """Create the mirror event on the account's primary calendar; returns ext id."""
    token = account_access_token(account)
    if not token:
        return None
    cal = account.calendars.filter(is_primary=True).first() or account.calendars.first()
    if not cal:
        return None
    body = primary_calendar_event_payload(booking, et, host_name)
    if account.provider == "google":
        data = http_post("google", f"https://www.googleapis.com/calendar/v3/calendars/{cal.external_calendar_id}/events",
                         token=token, json_body={
                             "summary": body["title"], "description": body["description"],
                             "location": body["location"],
                             "start": {"dateTime": _fmt_google(body["start"])},
                             "end": {"dateTime": _fmt_google(body["end"])},
                             **({"conferenceData": _meet_conference()} if et.video_provider == "google_meet" else {}),
                         }, params={"conferenceDataVersion": 1} if et.video_provider == "google_meet" else None)
        _save_conference(booking, account.provider, data)
        return data.get("id")
    if account.provider == "microsoft":
        data = http_post("microsoft", f"https://graph.microsoft.com/v1.0/me/calendars/{cal.external_calendar_id}/events",
                         token=token, json_body={
                             "subject": body["title"], "body": {"contentType": "text", "content": body["description"]},
                             "location": {"displayName": body["location"]},
                             "start": {"dateTime": body["start"].isoformat(), "timeZone": "UTC"},
                             "end": {"dateTime": body["end"].isoformat(), "timeZone": "UTC"},
                             **({"isOnlineMeeting": True, "onlineMeetingProvider": "teamsForBusiness"} if et.video_provider == "ms_teams" else {}),
                         })
        _save_conference(booking, account.provider, data)
        return data.get("id")
    return None


def _meet_conference() -> dict:
    return {"createRequest": {"requestId": f"aether-{utcnow().timestamp():.0f}",
                              "conferenceSolutionKey": {"type": "eventHangout"}}}


def _save_conference(booking, provider: str, data: dict) -> None:
    url = None
    if provider == "google":
        url = (((data.get("conferenceData") or {}).get("entryPoints") or [{}])[0].get("uri")
               if data.get("conferenceData") else None)
    elif provider == "microsoft":
        url = data.get("onlineMeeting", {}).get("joinUrl")
    if url and not booking.location_value:
        booking.location_value = url
        booking.save(update_fields=["location_value"])


def calendar_update_event(account, booking, et, host_name, external_event_id: str) -> bool:
    token = account_access_token(account)
    if not token:
        return False
    cal = account.calendars.filter(is_primary=True).first() or account.calendars.first()
    if not cal:
        return False
    body = primary_calendar_event_payload(booking, et, host_name)
    if account.provider == "google":
        http_patch("google", f"https://www.googleapis.com/calendar/v3/calendars/{cal.external_calendar_id}/events/{external_event_id}",
                   token=token, json_body={
                       "summary": body["title"], "description": body["description"], "location": body["location"],
                       "start": {"dateTime": _fmt_google(body["start"])},
                       "end": {"dateTime": _fmt_google(body["end"])},
                   })
        return True
    if account.provider == "microsoft":
        http_patch("microsoft", f"https://graph.microsoft.com/v1.0/me/events/{external_event_id}",
                   token=token, json_body={
                       "subject": body["title"], "body": {"contentType": "text", "content": body["description"]},
                       "start": {"dateTime": body["start"].isoformat(), "timeZone": "UTC"},
                       "end": {"dateTime": body["end"].isoformat(), "timeZone": "UTC"},
                   })
        return True
    return False


def calendar_delete_event(account, external_event_id: str) -> bool:
    token = account_access_token(account)
    if not token:
        return False
    cal = account.calendars.filter(is_primary=True).first() or account.calendars.first()
    if not cal:
        return False
    if account.provider == "google":
        http_delete("google", f"https://www.googleapis.com/calendar/v3/calendars/{cal.external_calendar_id}/events/{external_event_id}", token=token)
        return True
    if account.provider == "microsoft":
        http_delete("microsoft", f"https://graph.microsoft.com/v1.0/me/events/{external_event_id}", token=token)
        return True
    return False
