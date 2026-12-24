"""No-show risk scoring — internal, deterministic, rule-based. Surfaced to
hosts with reasons; never a black box."""
from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from aether_shared.tables import bookings
from aether_shared.tz_truth import is_valid_zone

SCORE_WEIGHTS = {
    "lead_time": 0.30,
    "prior_no_shows": 0.35,
    "time_of_day": 0.20,
    "confirmation_latency": 0.15,
}


def _lead_time_score(lead_hours: float) -> tuple[float, str]:
    """Very short notice is riskier."""
    if lead_hours < 2:
        return 1.0, "booked less than 2 hours ahead"
    if lead_hours < 24:
        return 0.6, "booked less than a day ahead"
    if lead_hours < 72:
        return 0.3, "booked within 3 days"
    return 0.05, "ample lead time"


def _prior_no_show_score(count: int) -> tuple[float, str]:
    if count == 0:
        return 0.0, "no prior no-shows"
    if count == 1:
        return 0.5, "1 prior no-show"
    return 1.0, f"{count} prior no-shows"


def _time_of_day_score(hour_local: int) -> tuple[float, str]:
    if hour_local < 8 or hour_local > 20:
        return 1.0, f"late/early local hour ({hour_local:02d}:00)"
    if hour_local < 9 or hour_local > 18:
        return 0.5, f"outside core hours ({hour_local:02d}:00)"
    return 0.0, "core hours"


def _confirmation_latency_score(minutes: float | None) -> tuple[float, str]:
    if minutes is None:
        return 0.2, "unconfirmed at scoring time"
    if minutes > 60 * 24 * 3:
        return 1.0, "confirmed days after booking"
    if minutes > 60 * 24:
        return 0.5, "confirmed over a day later"
    return 0.0, "confirmed promptly"


def _attendee_tz(name: str | None) -> ZoneInfo:
    """Validated attendee timezone — unvalidated strings fall back to UTC
    instead of raising (stored values may predate schema validation)."""
    if name and is_valid_zone(name):
        return ZoneInfo(name)
    return ZoneInfo("UTC")


def score_no_show(s, *, booking_id: str, attendee_email: str, starts_at: datetime,
                  attendee_timezone: str, created_at: datetime,
                  approved_at: datetime | None, org_id: str | None = None) -> dict:
    now = datetime.now(timezone.utc)
    if starts_at.tzinfo is None:
        starts_at = starts_at.replace(tzinfo=timezone.utc)
    lead_hours = max(0.0, (starts_at - created_at).total_seconds() / 3600)

    # 4.1: prior no-shows count ONLY within the same org — counting across
    # all orgs blended cross-tenant booking history into one score.
    prior_where = [
        bookings.c.attendee_email == attendee_email,
        bookings.c.status == "no_show",
        bookings.c.id != booking_id,
    ]
    if org_id:
        from uuid import UUID as _UUID

        org_key = org_id if isinstance(org_id, _UUID) else _UUID(str(org_id))
        prior_where.append(bookings.c.org_id == org_key)
    prior = s.execute(
        select(func.count()).select_from(bookings).where(*prior_where)
    ).scalar()

    tz = _attendee_tz(attendee_timezone)
    hour_local = starts_at.astimezone(tz).hour

    latency = None
    if approved_at is not None:
        latency = (approved_at - created_at).total_seconds() / 60

    s1, r1 = _lead_time_score(lead_hours)
    s2, r2 = _prior_no_show_score(int(prior))
    s3, r3 = _time_of_day_score(hour_local)
    s4, r4 = _confirmation_latency_score(latency)

    total = round(
        100 * (SCORE_WEIGHTS["lead_time"] * s1 + SCORE_WEIGHTS["prior_no_shows"] * s2
               + SCORE_WEIGHTS["time_of_day"] * s3 + SCORE_WEIGHTS["confirmation_latency"] * s4),
        1,
    )
    reasons = [r for r, sc in ((r1, s1), (r2, s2), (r3, s3), (r4, s4)) if sc > 0]
    band = "low" if total < 30 else ("medium" if total < 60 else "high")
    return {
        "score": total,
        "band": band,
        "weights": SCORE_WEIGHTS,
        "reasons": reasons or ["no risk factors detected"],
        "features": {
            "lead_hours": round(lead_hours, 1),
            "prior_no_shows": int(prior),
            "local_hour": hour_local,
            "confirmation_latency_minutes": round(latency, 1) if latency is not None else None,
        },
    }
