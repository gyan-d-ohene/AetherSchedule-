"""Intent solver (features 159/160/179) — declarative scheduling engine.

Agents submit constraints; the solver returns ranked candidate options, each
with per-component scores and human-readable explanations. Components (all
normalised to 0..1, weighted by the intent's `priority` map):

  freshness  — sooner is better (time decay across the window)
  morningness— proximity to the attendee's preferred morning hours (tz-aware)
  focus      — distance from the attendee's existing commitments that day
  certainty  — inverse contention: how many identical-capacity alternatives
               remain nearby (test mode: deterministic pseudo-load)
  price      — 1 - price/max_price when the event type is paid

Attention budgets (166) are enforced as a hard filter before scoring when
`respect_attention_budget` is set (default true for human attendees).
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone as dt_tz

from aether_shared.utils import utcnow

DEFAULT_PRIORITY = {"freshness": 0.3, "morningness": 0.2, "focus": 0.3, "certainty": 0.1, "price": 0.1}


def _pseudo_load(seed_text: str) -> float:
    """Deterministic pseudo-contention in [0,1) for sandbox solving — same
    input always yields the same load so tests and agent simulations replay."""
    return int(hashlib.sha256(seed_text.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF


def _morningness(start_utc: datetime, tzname: str) -> float:
    try:
        from zoneinfo import ZoneInfo

        local = start_utc.astimezone(ZoneInfo(tzname))
    except Exception:  # noqa: BLE001
        local = start_utc
    hour = local.hour + local.minute / 60.0
    preferred = 10.0  # 10am local — the canonical cognitive prime time
    distance = min(abs(hour - preferred), 24 - abs(hour - preferred))
    return max(0.0, 1.0 - distance / 12.0)


def _focus(day_events: list[tuple[datetime, datetime]], start: datetime) -> float:
    """Distance to the nearest neighbouring commitment (0.5h+, capped 4h → 1)."""
    if not day_events:
        return 1.0
    nearest = None
    for (s, e) in day_events:
        gap = min(abs((s - start).total_seconds()), abs((e - start).total_seconds()))
        nearest = gap if nearest is None else min(nearest, gap)
    return min(1.0, (nearest or 0) / (4 * 3600))


def _violates_attention(budget_row, start_utc: datetime, duration_minutes: int,
                        day_minutes: int) -> str | None:
    from apps.aether2050.guards import _in_windows

    if budget_row.max_meeting_minutes_per_day and (day_minutes + duration_minutes) > budget_row.max_meeting_minutes_per_day:
        return f"day_minutes {day_minutes}+{duration_minutes} > {budget_row.max_meeting_minutes_per_day}"
    if budget_row.no_meeting_windows:
        try:
            from zoneinfo import ZoneInfo

            local = start_utc.astimezone(ZoneInfo(budget_row.timezone or "UTC"))
        except Exception:  # noqa: BLE001
            local = start_utc
        if _in_windows(local, budget_row.no_meeting_windows):
            return "inside protected no-meeting window"
    return None


def solve(*, window_start: datetime, window_end: datetime, slots: list[dict],
          priority: dict | None = None, timezone: str = "UTC",
          day_events: list | None = None, day_minutes: int = 0,
          budget_row=None, max_price_cents: int = 0,
          price_cents: int = 0, duration_minutes: int = 30,
          respect_attention_budget: bool = True) -> list[dict]:
    """Score and rank slot dicts ({"start": iso, "end": iso}). Returns ranked
    options [{"start","end","score","components","explanations"}]."""
    pri = {**DEFAULT_PRIORITY, **(priority or {})}
    # keep only positive weights, renormalise
    weights = {k: float(v) for k, v in pri.items() if float(v) > 0}
    total_w = sum(weights.values()) or 1.0
    weights = {k: v / total_w for k, v in weights.items()}

    now = utcnow()
    span = max(1.0, (window_end - window_start).total_seconds())
    day_events_dt: list[tuple[datetime, datetime]] = []
    for ev in day_events or []:
        try:
            s = ev[0] if isinstance(ev, tuple) else datetime.fromisoformat(str(ev.get("start")).replace("Z", "+00:00"))
            e = ev[1] if isinstance(ev, tuple) else datetime.fromisoformat(str(ev.get("end")).replace("Z", "+00:00"))
            day_events_dt.append((s, e))
        except Exception:  # noqa: BLE001
            continue

    options: list[dict] = []
    for slot in slots:
        try:
            start = slot["start"] if isinstance(slot["start"], datetime) else datetime.fromisoformat(str(slot["start"]).replace("Z", "+00:00"))
            end = slot["end"] if isinstance(slot.get("end"), datetime) else start + timedelta(minutes=duration_minutes)
        except Exception:  # noqa: BLE001
            continue
        if start.tzinfo is None:
            start = start.replace(tzinfo=dt_tz.utc)
        if end.tzinfo is None:
            end = end.replace(tzinfo=dt_tz.utc)
        if start < window_start or end > window_end:
            continue

        if respect_attention_budget and budget_row is not None:
            violation = _violates_attention(budget_row, start, duration_minutes, day_minutes)
            if violation:
                continue

        comps = {}
        comps["freshness"] = max(0.0, 1.0 - (start - now).total_seconds() / span) if start >= now else 1.0
        comps["morningness"] = _morningness(start, timezone)
        comps["focus"] = _focus(day_events_dt, start)
        comps["certainty"] = 1.0 - _pseudo_load(f"{start.isoformat()}|{duration_minutes}")
        if max_price_cents and price_cents:
            comps["price"] = max(0.0, 1.0 - price_cents / max_price_cents)
        else:
            comps["price"] = 1.0

        score = sum(weights[k] * comps.get(k, 1.0) for k in weights)
        explanations = []
        for k in sorted(weights, key=lambda x: -weights[x]):
            if weights[k] < 0.05:
                continue
            explanations.append(f"{k}={comps.get(k, 1.0):.2f} (weight {weights[k]:.2f})")
        options.append({
            "start": start.isoformat(), "end": end.isoformat(),
            "score": round(score, 4),
            "components": {k: round(v, 4) for k, v in comps.items()},
            "explanations": explanations,
        })

    options.sort(key=lambda o: -o["score"])
    return options


def synthetic_slots(window_start: datetime, window_end: datetime,
                    duration_minutes: int = 30, tzname: str = "UTC") -> list[dict]:
    """Sandbox slot generator (test mode): weekdays 09:00-17:00 in `tzname`,
    every 30 minutes, capped at 64 slots. Deterministic — same window yields
    the same grid so agent simulations are reproducible."""
    try:
        from zoneinfo import ZoneInfo

        tz = ZoneInfo(tzname)
    except Exception:  # noqa: BLE001
        tz = dt_tz.utc
    slots: list[dict] = []
    cursor = window_start.astimezone(tz)
    end = window_end.astimezone(tz)
    step = timedelta(minutes=max(15, min(60, duration_minutes)))
    while cursor <= end and len(slots) < 64:
        if cursor.weekday() < 5 and 9 <= cursor.hour < 17:
            slots.append({"start": cursor.isoformat(),
                          "end": (cursor + timedelta(minutes=duration_minutes)).isoformat()})
        cursor += step
    return slots
