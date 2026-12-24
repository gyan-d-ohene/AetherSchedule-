"""Availability computation — deterministic, DST-correct, buffer- and
capacity-aware. All interval math uses integer UTC epoch seconds."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date as date_cls
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import and_, select, true

from aether_shared.enums import ACTIVE_BOOKING_STATUSES
from aether_shared.tables import (
    availability_overrides,
    availability_rules,
    availability_schedules,
    blocked_dates,
    booking_participants,
    booking_resources,
    bookings,
    event_type_resources,
    event_types,
    external_busy_blocks,
)
from aether_shared.utils import interval_intersect, interval_subtract, utcnow

# Slot-locking statuses — includes pending_payment (paid event types lock the
# slot until the gateway webhook confirms). Single source of truth: enums.
ACTIVE = ACTIVE_BOOKING_STATUSES

Interval = tuple[int, int]


@dataclass
class Slot:
    start: datetime
    end: datetime
    duration_minutes: int
    available: bool = True
    host_user_id: str | None = None
    reason: str | None = None

    def to_dict(self, tz: ZoneInfo) -> dict:
        return {
            "start": self.start.astimezone(timezone.utc).isoformat(),
            "end": self.end.astimezone(timezone.utc).isoformat(),
            "start_local": self.start.astimezone(tz).isoformat(timespec="minutes"),
            "duration_minutes": self.duration_minutes,
            "available": self.available,
            "host_user_id": self.host_user_id,
            "reason": self.reason,  # why a slot is unavailable ("slot full", "resource busy", ...)
        }


def local_to_utc(local_date: date_cls, t: time, tz: ZoneInfo) -> datetime:
    """DST-correct local -> UTC. Nonexistent times shift forward (fold=0),
    ambiguous times pick the first occurrence."""
    return datetime.combine(local_date, t, tzinfo=tz).astimezone(timezone.utc)


def epoch(dt: datetime) -> int:
    return int(dt.timestamp())


def _rules_intervals_for_date(
    rules: list[dict], overrides: list[dict], d: date_cls, tz: ZoneInfo
) -> list[Interval]:
    """Working windows for one local date from rules + overrides (all in seconds UTC)."""
    dow = d.weekday()  # 0=Monday .. 6=Sunday (ISO) — matches Django model docs
    day_rules = [r for r in rules if int(r["day_of_week"]) == dow]

    windows: list[Interval] = []
    for r in day_rules:
        s = epoch(local_to_utc(d, _as_time(r["start_time"]), tz))
        e = epoch(local_to_utc(d, _as_time(r["end_time"]), tz))
        if e > s:
            windows.append((s, e))

    for o in overrides:
        if str(o["date"]) != d.isoformat():
            continue
        if o["is_unavailable"]:
            if o.get("start_time") and o.get("end_time"):
                # partial block (e.g. "close early" for lunch, etc.)
                s = epoch(local_to_utc(d, _as_time(o["start_time"]), tz))
                e = epoch(local_to_utc(d, _as_time(o["end_time"]), tz))
                windows = interval_subtract(windows, [(s, e)])
            else:
                windows = []  # full-day block
        else:
            if o.get("start_time") and o.get("end_time"):
                # date-specific working hours replace the weekly pattern
                s = epoch(local_to_utc(d, _as_time(o["start_time"]), tz))
                e = epoch(local_to_utc(d, _as_time(o["end_time"]), tz))
                windows = [(s, e)] if e > s else []
    return windows


def effective_durations(et: dict) -> list[int]:
    """Union of duration_minutes + duration_options (engine-side dicts, no ORM)."""
    opts = et.get("duration_options") or []
    base = int(et.get("duration_minutes") or 0)
    return sorted({base, *[int(d) for d in opts]} - {0})


def _as_time(value) -> time:
    if isinstance(value, time):
        return value
    if isinstance(value, str):
        parts = value.split(":")
        return time(int(parts[0]), int(parts[1]))
    return value  # pragma: no cover


def fetch_schedule(session, user_id: str) -> dict | None:
    """Default (or first) availability schedule + rules + overrides."""
    sched = session.execute(
        select(availability_schedules)
        .where(availability_schedules.c.user_id == user_id)
        .order_by(availability_schedules.c.is_default.desc(), availability_schedules.c.created_at)
    ).mappings().first()
    if not sched:
        return None
    rules = session.execute(
        select(availability_rules).where(availability_rules.c.schedule_id == sched["id"])
    ).mappings().all()
    overrides = session.execute(
        select(availability_overrides).where(availability_overrides.c.schedule_id == sched["id"])
    ).mappings().all()
    return {
        "id": str(sched["id"]),
        "timezone": sched["timezone"] or "UTC",
        "rules": [dict(r) for r in rules],
        "overrides": [dict(o) for o in overrides],
    }


def user_busy(
    session, user_id: str, from_dt: datetime, to_dt: datetime,
    exclude_booking_id: str | None = None,
    exclusive_only: bool = False,
) -> list[Interval]:
    """All blocking windows for a user: hosted bookings, participations,
    blocked dates / out-of-office.

    exclusive_only mirrors the bookings_host_no_overlap exclusion constraint
    (WHERE exclusive_slot): non-exclusive rows (group-event seats) never
    conflict with the host calendar, otherwise a capacity>1 event could never
    take its 2nd seat."""
    ex_cond = bookings.c.id != exclude_booking_id if exclude_booking_id else true()
    host_cond = [
        bookings.c.host_user_id == user_id,
        bookings.c.status.in_(ACTIVE),
        bookings.c.ends_at > from_dt,
        bookings.c.starts_at < to_dt,
        ex_cond,
    ]
    if exclusive_only:
        host_cond.append(bookings.c.exclusive_slot.is_(True))
    rows = session.execute(
        select(bookings.c.starts_at, bookings.c.ends_at).where(and_(*host_cond))
    ).all()
    part_rows = session.execute(
        select(bookings.c.starts_at, bookings.c.ends_at)
        .join(booking_participants, booking_participants.c.booking_id == bookings.c.id)
        .where(
            booking_participants.c.user_id == user_id,
            bookings.c.status.in_(ACTIVE),
            bookings.c.ends_at > from_dt,
            bookings.c.starts_at < to_dt,
            ex_cond,
        )
    ).all()
    blocked = session.execute(
        select(blocked_dates.c.start_at, blocked_dates.c.end_at).where(
            blocked_dates.c.user_id == user_id,
            blocked_dates.c.end_at > from_dt,
            blocked_dates.c.start_at < to_dt,
        )
    ).all()
    # External calendar busy blocks (Google/Outlook/CalDAV) mirrored by the
    # backend sync tasks — external meetings prevent double-bookings.
    external = session.execute(
        select(external_busy_blocks.c.starts_at, external_busy_blocks.c.ends_at).where(
            external_busy_blocks.c.user_id == user_id,
            external_busy_blocks.c.ends_at > from_dt,
            external_busy_blocks.c.starts_at < to_dt,
        )
    ).all()
    out: list[Interval] = []
    for s, e in list(rows) + list(part_rows) + list(blocked) + list(external):
        out.append((epoch(s), epoch(e)))
    return out


def users_busy(
    session, user_ids: list[str], from_dt: datetime, to_dt: datetime,
    exclude_booking_id: str | None = None,
    exclusive_only: bool = False,
) -> list[Interval]:
    """Batched union of user_busy over many users (host + participants).

    Identical semantics to per-user user_busy, but four grouped queries
    instead of four per user — the ranking paths call this with every
    participant to avoid N+1 fan-out (20 participants -> 4 queries)."""
    if not user_ids:
        return []
    ids = list(user_ids)
    ex_cond = bookings.c.id != exclude_booking_id if exclude_booking_id else true()
    host_cond = [
        bookings.c.host_user_id.in_(ids),
        bookings.c.status.in_(ACTIVE),
        bookings.c.ends_at > from_dt,
        bookings.c.starts_at < to_dt,
        ex_cond,
    ]
    if exclusive_only:
        host_cond.append(bookings.c.exclusive_slot.is_(True))
    rows = session.execute(
        select(bookings.c.starts_at, bookings.c.ends_at).where(and_(*host_cond))
    ).all()
    part_rows = session.execute(
        select(bookings.c.starts_at, bookings.c.ends_at)
        .join(booking_participants, booking_participants.c.booking_id == bookings.c.id)
        .where(
            booking_participants.c.user_id.in_(ids),
            bookings.c.status.in_(ACTIVE),
            bookings.c.ends_at > from_dt,
            bookings.c.starts_at < to_dt,
            ex_cond,
        )
    ).all()
    blocked = session.execute(
        select(blocked_dates.c.start_at, blocked_dates.c.end_at).where(
            blocked_dates.c.user_id.in_(ids),
            blocked_dates.c.end_at > from_dt,
            blocked_dates.c.start_at < to_dt,
        )
    ).all()
    external = session.execute(
        select(external_busy_blocks.c.starts_at, external_busy_blocks.c.ends_at).where(
            external_busy_blocks.c.user_id.in_(ids),
            external_busy_blocks.c.ends_at > from_dt,
            external_busy_blocks.c.starts_at < to_dt,
        )
    ).all()
    out: list[Interval] = []
    for s, e in list(rows) + list(part_rows) + list(blocked) + list(external):
        out.append((epoch(s), epoch(e)))
    return out


def resource_reservations(
    session, resource_ids: list[str], from_dt: datetime, to_dt: datetime,
) -> list[tuple[str, datetime, datetime, str]]:
    """Raw active resource reservations in the window:
    (resource_id, starts_at, ends_at, event_type_id). Callers that need
    per-slot "same group slot" filtering use this instead of resource_busy
    so the shared-reservation logic can be applied per candidate start."""
    if not resource_ids:
        return []
    q = (
        select(booking_resources.c.resource_id, bookings.c.starts_at, bookings.c.ends_at,
               bookings.c.event_type_id)
        .join(bookings, bookings.c.id == booking_resources.c.booking_id)
        .where(
            booking_resources.c.resource_id.in_(resource_ids),
            booking_resources.c.is_active.is_(True),
            bookings.c.status.in_(ACTIVE),
            bookings.c.ends_at > from_dt,
            bookings.c.starts_at < to_dt,
        )
    )
    return [
        (str(rid), s, e, str(et_id))
        for rid, s, e, et_id in session.execute(q).all()
    ]


def resource_busy(
    session, resource_ids: list[str], from_dt: datetime, to_dt: datetime,
    share_event_type_id: str | None = None, share_start: datetime | None = None,
) -> list[Interval]:
    """Active resource reservations. Reservations belonging to the SAME group
    slot (same event type + same start) are shared, not blocking."""
    out: list[Interval] = []
    for _rid, s, e, et_id in resource_reservations(session, resource_ids, from_dt, to_dt):
        if (
            share_event_type_id
            and share_start
            and et_id == str(share_event_type_id)
            and s == share_start
        ):
            continue  # same group slot — shared resource
        out.append((epoch(s), epoch(e)))
    return out


def expand_busy(busy: list[Interval], before_min: int, after_min: int) -> list[Interval]:
    b = before_min * 60
    a = after_min * 60
    return [(s - b, e + a) for s, e in busy]


def group_slot_counts(session, event_type_id: str, from_dt: datetime, to_dt: datetime) -> dict[int, int]:
    q = (
        select(bookings.c.starts_at)
        .where(
            bookings.c.event_type_id == event_type_id,
            bookings.c.status.in_(ACTIVE),
            bookings.c.ends_at > from_dt,
            bookings.c.starts_at < to_dt,
        )
    )
    counts: dict[int, int] = {}
    for (s,) in session.execute(q).all():
        counts[epoch(s)] = counts.get(epoch(s), 0) + 1
    return counts


def _booking_step_minutes(session) -> int:
    """Slot grid step from system_settings.booking_step_minutes (default 15)."""
    try:
        from aether_shared.tables import system_settings

        row = session.execute(
            select(system_settings.c.value).where(system_settings.c.key == "booking_step_minutes")
        ).scalar()
        if row is not None:
            return int(row)
    except Exception:
        pass
    return 15


def required_resource_ids(session, event_type_id: str) -> list[str]:
    rows = session.execute(
        select(event_type_resources.c.resource_id).where(event_type_resources.c.event_type_id == event_type_id)
    ).all()
    return [str(r[0]) for r in rows]


def free_intervals_for_user(
    session,
    user_id: str,
    schedule: dict,
    from_dt: datetime,
    to_dt: datetime,
    buffer_before: int = 0,
    buffer_after: int = 0,
    exclusive_only: bool = False,
) -> tuple[list[Interval], ZoneInfo]:
    """UTC free windows for a user across [from_dt, to_dt), honoring rules,
    overrides, blocked dates, existing bookings (+ candidate buffers).
    exclusive_only mirrors the DB exclusion constraint for group events."""
    tz = ZoneInfo(schedule["timezone"])
    busy = user_busy(session, user_id, from_dt, to_dt, exclusive_only=exclusive_only)
    busy = expand_busy(busy, buffer_before, buffer_after)

    free: list[Interval] = []
    window = [(epoch(from_dt), epoch(to_dt))]
    day = from_dt.astimezone(tz).date()
    last_day = to_dt.astimezone(tz).date()
    while day <= last_day:
        windows = _rules_intervals_for_date(schedule["rules"], schedule["overrides"], day, tz)
        # trim to the requested window; days with no working windows are
        # skipped without further work (cheap fully-booked short-circuit)
        if windows:
            free.extend(interval_intersect(windows, window))
        day = date_cls.fromordinal(day.toordinal() + 1)

    return interval_subtract(free, busy), tz


def generate_slots(
    free: list[Interval],
    duration_minutes: int,
    step_minutes: int,
    from_dt: datetime,
    min_notice_minutes: int,
    horizon_days: int,
) -> list[datetime]:
    """Deterministic candidate starts aligned to the step grid."""
    now = utcnow()
    earliest = epoch(now) + min_notice_minutes * 60
    latest = epoch(now) + int(horizon_days * 86400)
    step = step_minutes * 60
    dur = duration_minutes * 60
    out: list[datetime] = []
    for s, e in sorted(free):
        # align to step grid
        first = s + (-s % step)
        t = max(first, s)
        while t + dur <= e:
            if t >= earliest and t <= latest:
                out.append(datetime.fromtimestamp(t, tz=timezone.utc))
            t += step
    return sorted(set(out))


def slot_is_free(
    session,
    *,
    user_id: str,
    schedule: dict | None,
    start: datetime,
    duration_minutes: int,
    buffer_before: int = 0,
    buffer_after: int = 0,
    resource_ids: list[str] | None = None,
    event_type_id: str | None = None,
    participants: list[str] | None = None,
    exclude_booking_id: str | None = None,
    exclusive_only: bool = False,
) -> tuple[bool, str]:
    """Re-validation of a single candidate slot (booking path). Returns (ok, reason).

    exclusive_only: ignore non-exclusive host rows (group seats) — mirrors the
    DB exclusion constraint so capacity>1 events can book multiple seats."""
    end = start + timedelta(minutes=duration_minutes)
    win_from = start - timedelta(minutes=buffer_before + 1)
    win_to = end + timedelta(minutes=buffer_after + 1)

    if schedule:
        tz = ZoneInfo(schedule["timezone"])
        d = start.astimezone(tz).date()
        windows = _rules_intervals_for_date(schedule["rules"], schedule["overrides"], d, tz)
        want = (epoch(start), epoch(end))
        if not any(ws <= want[0] and want[1] <= we for ws, we in windows):
            return False, "outside working hours"

    ex = exclude_booking_id
    busy = expand_busy(
        user_busy(session, user_id, win_from, win_to, exclude_booking_id=ex, exclusive_only=exclusive_only),
        buffer_before, buffer_after,
    )
    if any(s < epoch(end) and e > epoch(start) for s, e in busy):
        return False, "host busy"

    for pid in participants or []:
        pbusy = expand_busy(user_busy(session, pid, win_from, win_to, exclude_booking_id=ex), buffer_before, buffer_after)
        if any(s < epoch(end) and e > epoch(start) for s, e in pbusy):
            return False, "participant busy"

    if resource_ids:
        rbusy = resource_busy(session, resource_ids, win_from, win_to, event_type_id, start)
        if any(s < epoch(end) and e > epoch(start) for s, e in rbusy):
            return False, "resource busy"

    return True, "ok"


def list_slots(
    session,
    *,
    event_type_id: str,
    host_user_id: str | None,
    participant_user_ids: list[str],
    from_dt: datetime,
    to_dt: datetime,
    duration_minutes: int | None = None,
    mode: str = "single",  # single | round_robin | collective
) -> dict:
    """Compute available slots for an event type window.

    mode=single        → availability of the one resolved host
    mode=round_robin   → UNION of per-host availability across ALL team members
                         (any member can take the slot; the concrete assignee
                         is chosen by the fairness ledger at booking time)
    mode=collective    → intersection across all participants
    """
    et = session.execute(select(event_types).where(event_types.c.id == event_type_id)).mappings().first()
    if not et:
        raise ValueError("event type not found")
    duration = int(duration_minutes or et["duration_minutes"])
    buffer_before = int(et["buffer_before_minutes"])
    buffer_after = int(et["buffer_after_minutes"])
    capacity = int(et["capacity"])

    if mode == "collective":
        hosts = list(participant_user_ids)
    elif mode == "round_robin":
        # union over every team member, not a pre-picked member
        hosts = list(participant_user_ids) or ([host_user_id] if host_user_id else [])
    else:
        hosts = [host_user_id] if host_user_id else list(participant_user_ids)
    if not hosts:
        raise ValueError("no host or team members resolved")

    per_host_free: dict[str, list[Interval]] = {}
    tzinfo = timezone.utc
    for uid in hosts:
        sched = fetch_schedule(session, uid)
        if sched is None:
            per_host_free[uid] = []
            continue
        free, tzinfo = free_intervals_for_user(
            session, uid, sched, from_dt, to_dt, buffer_before, buffer_after,
            exclusive_only=capacity > 1,  # group seats never hide the slot
        )
        per_host_free[uid] = free

    if mode == "collective":
        acc = list(per_host_free[hosts[0]]) if hosts else []
        for uid in hosts[1:]:
            acc = interval_intersect(acc, per_host_free[uid])
    else:
        acc = sorted({iv for uid in hosts for iv in per_host_free[uid]})

    step_minutes = _booking_step_minutes(session)
    slots = generate_slots(
        acc, duration, step_minutes, from_dt,
        int(et["minimum_notice_minutes"]), int(et["booking_horizon_days"]),
    )

    # group capacity filter (capacity hoisted above — used for host-busy scoping)
    counts = group_slot_counts(session, event_type_id, from_dt, to_dt)

    # resource availability filter — fetched once, filtered per slot so a
    # group slot's own shared reservations do not mark the slot busy
    rids = required_resource_ids(session, event_type_id)
    reservations = resource_reservations(session, rids, from_dt, to_dt) if rids else []

    available, full = [], []
    for st in slots:
        en = st + timedelta(minutes=duration)
        blocking = [
            (epoch(s), epoch(e))
            for _rid, s, e, et_id in reservations
            if not (et_id == str(event_type_id) and s == st)
        ]
        if blocking and any(s < epoch(en) and e > epoch(st) for s, e in blocking):
            full.append(Slot(st, en, duration, False, reason="resource busy"))
            continue
        if capacity > 1 and counts.get(epoch(st), 0) >= capacity:
            full.append(Slot(st, en, duration, False, reason="slot full"))
            continue
        available.append(Slot(st, en, duration, True))

    return {
        "event_type_id": str(et["id"]),
        "timezone": str(tzinfo),
        "duration_minutes": duration,
        "available": [s.to_dict(timezone.utc) for s in available],
        "unavailable": [s.to_dict(timezone.utc) for s in full],
        "capacity": capacity,
        "mode": mode,
    }
