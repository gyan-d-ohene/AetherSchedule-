"""Smart scheduling recommendations + multi-meeting CSP scheduling.

Authorization: calendar free/busy of ANOTHER user is sensitive. Both routes
require strict auth (user JWT — or an API key that owns the host through its
org, with read:availability) via deps.authorize_calendar_access:
  * caller IS the host, or
  * caller shares an active org membership with the host, or
  * caller is a platform admin,
  * API keys only when the key's org owns the host + read:availability scope.

The requested window is clamped to ≤ 31 days.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from aether_shared.tables import availability_schedules

from app.db import get_session_factory
from app.deps import AuthCtx, authorize_calendar_access, auth_user
from app.schemas import RecommendationIn, SolverIn
from app.services.solver import Meeting, rank_slots, schedule_multi

router = APIRouter()

MAX_WINDOW_DAYS = 31  # free/busy read clamp


def _schedule_for(s, user_id: str) -> dict | None:
    sched = s.execute(
        select(availability_schedules)
        .where(availability_schedules.c.user_id == user_id)
        .order_by(availability_schedules.c.is_default.desc())
    ).mappings().first()
    if not sched:
        return None
    from app.services.availability import fetch_schedule

    return fetch_schedule(s, user_id)


def _window(from_time: datetime, to_time: datetime) -> tuple[datetime, datetime]:
    if from_time.tzinfo is None:
        from_time = from_time.replace(tzinfo=timezone.utc)
    if to_time.tzinfo is None:
        to_time = to_time.replace(tzinfo=timezone.utc)
    if to_time <= from_time:
        raise HTTPException(422, "'to' must be after 'from'.")
    if (to_time - from_time) > timedelta(days=MAX_WINDOW_DAYS):
        raise HTTPException(422, f"Requested window exceeds the {MAX_WINDOW_DAYS}-day maximum.")
    return from_time, to_time


@router.post("/recommendations")
def recommendations(payload: RecommendationIn, ctx: AuthCtx = Depends(auth_user)):
    """Deterministic ranked slots with human-readable reasons (authorized
    calendars only — see module docstring)."""
    authorize_calendar_access(ctx, payload.host_user_id)
    from_time, to_time = _window(payload.from_time, payload.to_time)
    s = get_session_factory()()
    try:
        schedule = _schedule_for(s, payload.host_user_id)
        if payload.mode == "focus":
            from app.services.solver import rank_slots_focus

            caps = {}
            if payload.max_meeting_hours_per_day is not None:
                caps["max_meeting_hours_per_day"] = payload.max_meeting_hours_per_day
            if payload.max_consecutive_calls is not None:
                caps["max_consecutive_calls"] = payload.max_consecutive_calls
            out = rank_slots_focus(
                s,
                host_id=payload.host_user_id,
                participants=payload.participants,
                from_dt=from_time,
                to_dt=to_time,
                duration_minutes=payload.duration_minutes,
                schedule=schedule,
                event_type_id=payload.event_type_id,
                attendee_tzs=payload.attendee_tzs,
                limit=payload.limit,
                caps_overrides=caps,
            )
            return {"recommendations": out, "deterministic": True, "mode": "focus",
                    "guardrails": caps or None,
                    "window": {"from": from_time.isoformat(), "to": to_time.isoformat()}}
        out = rank_slots(
            s,
            host_id=payload.host_user_id,
            participants=payload.participants,
            from_dt=from_time,
            to_dt=to_time,
            duration_minutes=payload.duration_minutes,
            schedule=schedule,
            event_type_id=payload.event_type_id,
            attendee_tzs=payload.attendee_tzs,
            density_ceiling=payload.density_ceiling,
            series_index=payload.series_index,
            limit=payload.limit,
        )
        return {"recommendations": out, "deterministic": True, "window": {"from": from_time.isoformat(), "to": to_time.isoformat()}}
    finally:
        s.close()


@router.post("/solver/schedule-multi")
def solver_schedule_multi(payload: SolverIn, ctx: AuthCtx = Depends(auth_user)):
    """CSP/backtracking assignment for multiple meetings with dependencies
    (authorized calendars only — see module docstring)."""
    authorize_calendar_access(ctx, payload.host_user_id)
    from_time, to_time = _window(payload.from_time, payload.to_time)
    s = get_session_factory()()
    try:
        schedule = _schedule_for(s, payload.host_user_id)
        meetings = [
            Meeting(
                id=m.id,
                duration_minutes=m.duration_minutes,
                participants=m.participants,
                in_person=m.in_person,
                not_before=m.not_before,
                not_after=m.not_after,
            )
            for m in payload.meetings
        ]
        return schedule_multi(
            s,
            meetings=meetings,
            host_id=payload.host_user_id,
            from_dt=from_time,
            to_dt=to_time,
            schedule=schedule,
            dependencies=payload.dependencies,
            density_ceiling=payload.density_ceiling,
            travel_minutes=payload.travel_minutes,
        )
    finally:
        s.close()
