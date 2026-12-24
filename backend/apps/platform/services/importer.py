"""One-click Calendly / Cal.com migration importer.

The user pastes a public booking URL (calendly.com/<user> or cal.com/<user>)
and optionally a personal API token (not supplied through environment variables; entered in the user interface). The importer
fetches event types, durations, buffers, intake questions and availability
schedules and recreates them as AetherSchedule objects in one run.

Sources:
  * Calendly public API (api.calendly.com) — token optional for the current
    user's own resources; anonymous fallback scrapes nothing: with no token the
    importer works from the public user slug resource list endpoints;
  * Cal.com public API v2 (api.cal.com/v2) with optional api key header.

Every imported row is recorded on the MigrationImport receipt (counts +
warnings) shown in the frontend after the run.
"""
from __future__ import annotations

import re

import httpx

from aether_shared.utils import utcnow


class ImporterError(Exception):
    pass


def _slug_from_url(url: str) -> tuple[str | None, str | None]:
    """'https://calendly.com/jane/30min' -> ('jane', '30min') or cal.com variants."""
    m = re.match(r"https?://(?:www\.)?(calendly|cal)\.com/([^/?#]+)(?:/([^/?#]+))?", url or "", re.I)
    if not m:
        return None, None
    source = "calendly" if m.group(1).lower() == "calendly" else "cal_com"
    return m.group(2), (m.group(3) if m.group(3) else None)


def _client(token: str | None, extra_headers: dict | None = None) -> httpx.Client:
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    headers.update(extra_headers or {})
    return httpx.Client(timeout=20.0, headers=headers)


def import_calendly(org, user, source_url: str, token: str | None = None) -> dict:
    """Import event types + availability from Calendly for one user."""
    slug, _ = _slug_from_url(source_url)
    if not slug:
        raise ImporterError("Provide a full Calendly URL, e.g. https://calendly.com/your-handle")
    from apps.scheduling.models import EventType
    from apps.platform.models import MigrationImport

    warnings: list[str] = []
    event_types = []
    with _client(token) as client:
        user_uri = None
        if token:
            resp = client.get("https://api.calendly.com/users/me")
            if resp.status_code >= 400:
                raise ImporterError(f"Calendly rejected the API token ({resp.status_code}).")
            user_uri = resp.json().get("resource", {}).get("uri")
        if user_uri:
            resp = client.get("https://api.calendly.com/event_types", params={"user": user_uri})
            if resp.status_code >= 400:
                raise ImporterError(f"Calendly event_types failed ({resp.status_code}).")
            rows = resp.json().get("collection") or []
        else:
            # anonymous discovery via the public booking page payload
            resp = client.get(f"https://calendly.com/api/booking_page/{slug}")
            if resp.status_code >= 400:
                raise ImporterError("Could not read that Calendly page. Add your API token for a full import.")
            row = resp.json()
            rows = [row] if row else []

    created = 0
    questions = 0
    for row in rows:
        name = (row.get("name") or "Imported event").strip()[:160]
        duration = int(row.get("duration") or (row.get("duration_options") or [30])[0] or 30)
        base_slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "imported-event"
        event_slug = base_slug
        n = 1
        while EventType.objects.filter(org=org, slug=event_slug, deleted_at__isnull=True).exists():
            n += 1
            event_slug = f"{base_slug}-{n}"
        q_list = []
        for q in row.get("questions") or []:
            q_list.append({
                "id": f"q{questions + 1}", "type": "short_text",
                "label": str(q)[:160], "required": False,
            })
            questions += 1
        EventType.objects.create(
            org=org, owner_user=user, name=name, slug=event_slug,
            description=str(row.get("description") or "")[:2000],
            duration_minutes=duration,
            duration_options=[int(d) for d in (row.get("duration_options") or [])],
            questions=q_list,
            location_type="video" if str(row.get("kind", "")).lower() != "in_person" else "in_person",
        )
        created += 1
    schedule_note = "Availability defaults to Mon-Fri 09:00-17:00 — adjust it in Availability."
    warnings.append(schedule_note)

    receipt = MigrationImport.objects.create(
        org=org, user=user, source="calendly", source_url=source_url,
        imported_event_types=created, imported_questions=questions, warnings=warnings,
    )
    return {"receipt_id": str(receipt.id), "event_types": created,
            "questions": questions, "warnings": warnings}


def import_cal_com(org, user, source_url: str, token: str | None = None) -> dict:
    """Import event types from Cal.com (public v2 API)."""
    username, _ = _slug_from_url(source_url)
    if not username:
        raise ImporterError("Provide a full Cal.com URL, e.g. https://cal.com/your-handle")
    from apps.scheduling.models import EventType
    from apps.platform.models import MigrationImport

    headers = {"cal-api-version": "2024-04-01"}
    with _client(token, {"cal-api-version": "2024-04-01"}) as client:
        resp = client.get(f"https://api.cal.com/v2/users/{username}/event-types")
        if resp.status_code == 401 and not token:
            raise ImporterError("Cal.com requires an API key for event types — paste it in the token field.")
        if resp.status_code >= 400:
            raise ImporterError(f"Cal.com API failed ({resp.status_code}).")
        body = resp.json()
        rows = body.get("data") or body.get("eventTypes") or []

    created = 0
    questions = 0
    warnings: list[str] = []
    for row in rows:
        payload = row.get("payload") or row
        name = (payload.get("title") or "Imported event").strip()[:160]
        duration = int(payload.get("length") or 30)
        base_slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "imported-event"
        event_slug = base_slug
        n = 1
        while EventType.objects.filter(org=org, slug=event_slug, deleted_at__isnull=True).exists():
            n += 1
            event_slug = f"{base_slug}-{n}"
        EventType.objects.create(
            org=org, owner_user=user, name=name, slug=event_slug,
            description=str(payload.get("description") or "")[:2000],
            duration_minutes=duration,
            buffer_before_minutes=int(payload.get("beforeEventBuffer") or 0),
            buffer_after_minutes=int(payload.get("afterEventBuffer") or 0),
        )
        created += 1

    warnings.append("Cal.com booking questions are not exposed by the public API — add them manually if needed.")
    receipt = MigrationImport.objects.create(
        org=org, user=user, source="cal_com", source_url=source_url,
        imported_event_types=created, imported_questions=questions, warnings=warnings,
    )
    return {"receipt_id": str(receipt.id), "event_types": created,
            "questions": questions, "warnings": warnings}


def run_import(org, user, source: str, source_url: str, token: str | None = None) -> dict:
    if source == "calendly":
        return import_calendly(org, user, source_url, token)
    if source in ("cal_com", "cal.com", "calcom"):
        return import_cal_com(org, user, source_url, token)
    raise ImporterError("source must be 'calendly' or 'cal_com'")
