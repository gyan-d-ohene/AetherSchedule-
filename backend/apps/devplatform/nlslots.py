"""Natural-language slot query parser (features 27 / 61).

Deterministic parser with no external runtime dependencies for the phrases agents actually send:
  "next Tuesday afternoon", "tomorrow morning", "this Friday",
  "Dec 30", "30/12", "in 3 days", "next week", "asap", "Monday 15:00",
  "tomorrow at 2pm", "next 5 days", "weekend".
Returns a structured interpretation: {"start", "end", "date_range", "part_of_day",
"timezone", "confidence", "tokens"} — always UTC ISO-8601, DST-safe via ZoneInfo.

The engine still does the real availability math; this module only bounds the
window so agents get precise, self-explainable results.
"""
from __future__ import annotations

import re
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

DAY_NAMES = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}
DAY_ABBR = {"mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4, "sat": 5, "sun": 6}
PART_WINDOWS = {
    "morning": (time(6, 0), time(12, 0)),
    "afternoon": (time(12, 0), time(17, 0)),
    "evening": (time(17, 0), time(21, 0)),
    "night": (time(18, 0), time(23, 59)),
    "lunch": (time(11, 30), time(13, 30)),
    "business hours": (time(9, 0), time(17, 0)),
}


def _aware(dt: datetime, tz: ZoneInfo) -> datetime:
    return dt.replace(tzinfo=tz)


def parse_query(query: str, tz_name: str = "UTC", now: datetime | None = None) -> dict:
    q = (query or "").strip().lower()
    try:
        tz = ZoneInfo(tz_name or "UTC")
    except Exception:  # noqa: BLE001
        tz = ZoneInfo("UTC")
    local_now = (now or datetime.now(tz)).astimezone(tz)
    tokens = q.split()
    confidence = 0.4
    start_local = None
    end_local = None
    part_of_day = None

    # --- part of day -------------------------------------------------------
    for name, (w_start, w_end) in PART_WINDOWS.items():
        if name in q:
            part_of_day = name
            confidence += 0.15
            break

    # --- relative days -----------------------------------------------------
    base_date = None
    if "today" in q:
        base_date = local_now.date()
        confidence += 0.25
    elif "tomorrow" in q:
        base_date = local_now.date() + timedelta(days=1)
        confidence += 0.3
    elif re.search(r"in (\d+) days?", q):
        m = re.search(r"in (\d+) days?", q)
        base_date = local_now.date() + timedelta(days=int(m.group(1)))
        confidence += 0.3
    elif "weekend" in q:
        days_ahead = (5 - local_now.weekday()) % 7
        base_date = local_now.date() + timedelta(days=days_ahead)
        end_local = _aware(datetime.combine(base_date + timedelta(days=1), time(23, 59)), tz)
        confidence += 0.35
    elif "next week" in q:
        base_date = local_now.date() + timedelta(days=7 - local_now.weekday())
        end_local = _aware(datetime.combine(base_date + timedelta(days=4), time(23, 59)), tz)
        confidence += 0.35
    elif re.search(r"next (\d+) days?", q):
        m = re.search(r"next (\d+) days?", q)
        base_date = local_now.date() + timedelta(days=1)
        end_local = _aware(datetime.combine(base_date + timedelta(days=int(m.group(1)) - 1), time(23, 59)), tz)
        confidence += 0.35

    # --- weekday names -----------------------------------------------------
    if base_date is None:
        for name, dow in {**DAY_ABBR, **DAY_NAMES}.items():
            m = re.search(rf"\b(next |this |on )?{name}\b", q)
            if not m:
                continue
            prefix = (m.group(1) or "").strip()
            delta = (dow - local_now.weekday()) % 7
            if delta == 0:
                delta = 7
            if prefix == "next" and delta < 7:
                delta += 7 if "week" not in q else 0
            base_date = local_now.date() + timedelta(days=delta)
            confidence += 0.3
            break

    # --- explicit dates ----------------------------------------------------
    if base_date is None:
        month_abbrevs = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
                         "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
        m = re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]* (\d{1,2})\b", q)
        if m:
            month = month_abbrevs.get(m.group(1)[:3])
            day = int(m.group(2))
            if month is not None and 1 <= day <= 31:
                year = local_now.year
                try:
                    candidate = datetime(year, month, day)
                    if candidate.date() < local_now.date():
                        year += 1
                    base_date = datetime(year, month, day).date()
                    confidence += 0.4
                except ValueError:
                    pass
    if base_date is None:
        m = re.search(r"\b(\d{1,2})/(\d{1,2})\b", q)
        if m:
            d1, d2 = int(m.group(1)), int(m.group(2))
            # ambiguous formats: assume D/M (Europe-friendly default), accept M/D when > 12
            day, month = (d1, d2) if d1 <= 12 else (d2, d1)
            if d1 > 12 and d2 <= 12:
                day, month = d1, d2
            try:
                candidate = datetime(local_now.year, month, day)
                if candidate.date() < local_now.date():
                    candidate = datetime(local_now.year + 1, month, day)
                base_date = candidate.date()
                confidence += 0.35
            except ValueError:
                pass
    if base_date is None and ("asap" in q or "soon" in q or "earliest" in q):
        base_date = local_now.date()
        end_local = _aware(datetime.combine(base_date + timedelta(days=3), time(23, 59)), tz)
        confidence += 0.3

    # --- explicit clock times ----------------------------------------------
    clock = None
    m = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", q)
    if m:
        hour = int(m.group(1)) % 12
        if m.group(3) == "pm":
            hour += 12
        minute = int(m.group(2) or 0)
        clock = time(hour, minute)
        confidence += 0.25
    else:
        m = re.search(r"\b(\d{1,2}):(\d{2})\b", q)
        if m:
            clock = time(int(m.group(1)), int(m.group(2)))
            confidence += 0.25
        else:
            m = re.search(r"\bat (\d{1,2})\b", q)
            if m and 0 <= int(m.group(1)) <= 23:
                clock = time(int(m.group(1)), 0)
                confidence += 0.2

    if base_date is not None:
        if part_of_day and not clock:
            w_start, w_end = PART_WINDOWS[part_of_day]
            start_local = _aware(datetime.combine(base_date, w_start), tz)
            end_local = _aware(datetime.combine(base_date, w_end), tz)
        elif clock:
            start_local = _aware(datetime.combine(base_date, clock), tz)
            end_local = start_local + timedelta(hours=4)
        else:
            start_local = _aware(datetime.combine(base_date, time(0, 0)), tz)
            end_local = _aware(datetime.combine(base_date, time(23, 59)), tz)
    elif part_of_day:
        # no date: search the coming week inside that part of day
        start_local = _aware(datetime.combine(local_now.date(), PART_WINDOWS[part_of_day][0]), tz)
        if start_local < local_now:
            start_local += timedelta(days=1)
        end_local = start_local + timedelta(days=6)
    else:
        # generic: next 7 days
        start_local = local_now
        end_local = local_now + timedelta(days=7)

    start_utc = start_local.astimezone(ZoneInfo("UTC")) if start_local else None
    end_utc = end_local.astimezone(ZoneInfo("UTC")) if end_local else None
    return {
        "start": start_utc.isoformat() if start_utc else None,
        "end": end_utc.isoformat() if end_utc else None,
        "part_of_day": part_of_day,
        "timezone": str(tz),
        "confidence": round(min(0.95, confidence), 2),
        "date": base_date.isoformat() if base_date else None,
        "tokens": tokens,
    }
