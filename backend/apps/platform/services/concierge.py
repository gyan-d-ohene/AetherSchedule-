"""Concierge matching — natural-language booking requests for widget.js.

Parses the visitor's message ("Book a 30-min demo next Tuesday afternoon"),
matches it to a public event type of the org and returns the engine's ranked
slots for the best host. Deterministic parsing; the conversational layer is
Aether — the platform's own local open-weight AI (see apps.aetherai), so no
external AI provider is ever contacted. Output shape consumed by the widget's
inline slot picker.
"""
from __future__ import annotations

import re
from datetime import timedelta

from aether_shared.utils import utcnow

DURATION_PATTERNS = [
    (re.compile(r"(\d{1,3})\s*(?:-|\s)?\s*(min|minute)", re.I), "minutes"),
    (re.compile(r"(\d+)\s*(?:hour|hr)", re.I), "hours"),
]

DAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
PHRASE_DAYS = {"tomorrow": 1, "next week": 7}


def _parse_duration(message: str) -> int | None:
    m = DURATION_PATTERNS[0].search(message)
    if m:
        return int(m.group(1))
    m = DURATION_PATTERNS[1].search(message)
    if m:
        return int(m.group(1)) * 60
    return None


def _parse_day_offset(message: str) -> int | None:
    low = message.lower()
    for phrase, offset in PHRASE_DAYS.items():
        if phrase in low:
            return offset
    for i, day in enumerate(DAY_NAMES):
        if day in low or day[:3] in low:
            delta = (i - utcnow().weekday()) % 7
            return delta or 7
    if "afternoon" in low or "evening" in low:
        return 1
    return None


def _parse_afternoon(message: str) -> bool:
    low = message.lower()
    return "afternoon" in low or "evening" in low or "pm" in low


def match_request(org, message: str) -> dict:
    """Best public event type + ranked slots for the visitor's request."""
    from apps.scheduling.models import EventType

    et = _match_event_type(org, message)
    if et is None:
        catalog = list(EventType.objects.filter(org=org, status="active", visibility="public",
                                                deleted_at__isnull=True)[:6])
        return {"clarify": True,
                "message": "Which kind of meeting would you like to book?",
                "event_types": [{"id": str(e.id), "name": e.name, "duration_minutes": e.duration_minutes}
                                for e in catalog]}
    return {"event_type": {"id": str(et.id), "name": et.name, "duration_minutes": et.duration_minutes},
            **_slots_for(et, message)}


def _match_event_type(org, message):
    from apps.scheduling.models import EventType

    low = message.lower()
    ets = list(EventType.objects.filter(org=org, status="active", visibility="public",
                                        deleted_at__isnull=True))
    if not ets:
        return None
    # longest name/keyword match wins
    best, best_len = None, 0
    for et in ets:
        for token in (et.name.lower(), et.slug, *(et.description or "").lower().split()[:3]):
            if token and token in low and len(token) > best_len:
                best, best_len = et, len(token)
    if best is None:
        # duration-aware fallback: first event type matching the requested duration
        wanted = _parse_duration(low)
        for et in ets:
            if wanted and et.duration_minutes == wanted:
                return et
        return ets[0]
    return best


def _slots_for(et, message: str) -> dict:
    """Engine ranked slots, filtered to the visitor's day/time preferences."""
    from core.engine_client import engine_request

    now = utcnow()
    offset = _parse_day_offset(message) or 1
    frm = now + timedelta(days=max(1, offset))
    to = frm + timedelta(days=1)
    payload = {
        "event_type_id": str(et.id),
        "from": frm.isoformat(),
        "to": to.isoformat(),
        "duration_minutes": _parse_duration(message) or et.duration_minutes,
        "mode": "focus" if _wants_focus(message) else "default",
        "limit": 12,
    }
    try:
        data = engine_request("POST", "/recommendations", json_body=payload)
        slots = data.get("recommendations") or []
    except Exception:  # noqa: BLE001 — engine down -> plain slots endpoint
        try:
            data = engine_request("GET", "/slots", params={
                "event_type_id": str(et.id), "from": frm.isoformat(), "to": to.isoformat()})
            slots = data.get("available") or []
        except Exception:
            slots = []
    if _parse_afternoon(message):
        afternoon = [s for s in slots if int(s["start"][11:13]) >= 12]
        if afternoon:
            slots = afternoon
    return {"slots": slots[:10], "message": f"Great — {et.name} ({et.duration_minutes} min). Here are the open times."}


def _wants_focus(message: str) -> bool:
    low = message.lower()
    return any(k in low for k in ("focus", "batch", "deep work", "guardrail"))
