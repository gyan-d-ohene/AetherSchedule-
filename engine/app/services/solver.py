"""Smart scheduling engine — internal, deterministic, testable.

* Utility scoring over candidate slots (circadian, fragmentation/focus,
  fairness, lead time, timezone preference) with human-readable reasons.
* CSP/backtracking multi-meeting scheduler with dependency enforcement,
  density ceilings (focus-block preservation) and travel-time gaps.
* Timezone-fairness rotation for recurring collective meetings.

Determinism: identical inputs → identical ranked output. No randomness
anywhere; ties break on slot start, then stable ids.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from aether_shared.tables import bookings, system_settings
from aether_shared.utils import interval_subtract, utcnow

from app.services import availability as av
from app.services.round_robin import assignment_counts

DEFAULT_WEIGHTS = {
    "circadian": 0.25, "fragmentation": 0.25, "fairness": 0.15,
    "lead_time": 0.15, "preference": 0.20,
}


def solver_weights(s) -> dict:
    try:
        row = s.execute(
            select(system_settings.c.value).where(system_settings.c.key == "solver_weights")
        ).scalar()
        if row:
            return {**DEFAULT_WEIGHTS, **row}
    except Exception:
        pass
    return DEFAULT_WEIGHTS


def circadian_histogram(s, user_id: str, tz_name: str) -> dict[int, float]:
    """Hour-of-day preference learned from the user's OWN accepted bookings.
    Deterministic; falls back to a mid-morning/early-afternoon prior."""
    since = utcnow() - timedelta(days=180)
    rows = s.execute(
        select(bookings.c.starts_at).where(
            bookings.c.host_user_id == user_id,
            bookings.c.status.in_(("confirmed", "completed")),
            bookings.c.starts_at >= since,
        )
    ).all()
    tz = ZoneInfo(tz_name or "UTC")
    hist = {h: 0 for h in range(24)}
    for (st,) in rows:
        hist[st.astimezone(tz).hour] += 1
    total = sum(hist.values())
    if total < 5:
        # prior: peaks at 10:00 and 14:00 local
        prior = {}
        for h in range(24):
            d = min(abs(h - 10), abs(h - 14))
            prior[h] = max(0.0, 1.0 - d / 6.0)
        return prior
    peak = max(hist.values())
    return {h: hist[h] / peak for h in range(24)}


def meetings_on_day(s, user_id: str, day_utc_start: datetime) -> int:
    day_end = day_utc_start + timedelta(days=1)
    return int(
        s.execute(
            select(func.count()).select_from(bookings).where(
                bookings.c.host_user_id == user_id,
                bookings.c.status.in_(("hold", "pending_approval", "confirmed", "completed")),
                bookings.c.starts_at >= day_utc_start,
                bookings.c.starts_at < day_end,
            )
        ).scalar()
    )


def meetings_per_day(s, user_id: str, from_dt: datetime, to_dt: datetime) -> dict:
    """One grouped query for the whole window (N+1 prevention in ranking).
    Bounded by [from_dt, to_dt): candidates only need density inside the
    requested window, so a long history is never scanned."""
    rows = s.execute(
        select(bookings.c.starts_at, func.count())
        .where(
            bookings.c.host_user_id == user_id,
            bookings.c.status.in_(("hold", "pending_approval", "confirmed", "completed")),
            bookings.c.starts_at >= from_dt,
            bookings.c.starts_at < to_dt,
        )
        .group_by(bookings.c.starts_at)
    ).all()
    out: dict = {}
    for st, cnt in rows:
        key = st.astimezone(timezone.utc).date()
        out[key] = out.get(key, 0) + int(cnt)
    return out


@dataclass
class Candidate:
    start: datetime
    end: datetime
    host_id: str
    participants: list[str] = field(default_factory=list)
    score: float = 0.0
    factors: dict = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)


def _fmt_local(dt: datetime, tz_name: str) -> str:
    return dt.astimezone(ZoneInfo(tz_name)).strftime("%A %d %b %H:%M")


def score_candidate(
    s,
    cand: Candidate,
    *,
    weights: dict,
    user_tz: str,
    attendee_tzs: list[str] | None = None,
    density_ceiling: int = 6,
    fairness_counts: dict | None = None,
    now: datetime | None = None,
    series_index: int | None = None,
    circadian_map: dict[int, float] | None = None,
    meetings_map: dict | None = None,
) -> Candidate:
    now = now or utcnow()
    circ = circadian_map if circadian_map is not None else circadian_histogram(s, cand.host_id, user_tz)
    local_hour = cand.start.astimezone(ZoneInfo(user_tz)).hour
    circadian = circ.get(local_hour, 0.0)

    if meetings_map is not None:
        existing = meetings_map.get(cand.start.date(), 0)
    else:
        day_start = cand.start.replace(hour=0, minute=0, second=0, microsecond=0)
        existing = meetings_on_day(s, cand.host_id, day_start)
    fragmentation = max(0.0, 1.0 - existing / max(1, density_ceiling))

    fairness = 1.0
    if fairness_counts:
        loads = [fairness_counts.get(h, 0) for h in fairness_counts] or [0]
        my = fairness_counts.get(cand.host_id, 0)
        mx = max(loads) or 1
        fairness = 1.0 - (my / mx)

    lead_days = (cand.start - now).total_seconds() / 86400
    lead = 1.0 - min(1.0, max(0.0, lead_days / 60.0))  # sooner = better

    preference = 1.0
    pref_reason = None
    if attendee_tzs:
        host_tz = ZoneInfo(user_tz)
        offsets = [cand.start.astimezone(ZoneInfo(t)).hour for t in attendee_tzs]
        # convenience: hours inside 8..18 local for each participant
        bad = sum(1 for h in offsets if h < 8 or h > 18)
        preference = 1.0 - (bad / len(offsets))
        if bad:
            pref_reason = f"{bad}/{len(offsets)} participants outside comfortable hours"

    score = (
        weights.get("circadian", 0) * circadian
        + weights.get("fragmentation", 0) * fragmentation
        + weights.get("fairness", 0) * fairness
        + weights.get("lead_time", 0) * lead
        + weights.get("preference", 0) * preference
    )
    reasons = []
    if circadian >= 0.75:
        reasons.append(f"circadian peak ({local_hour:02d}:00 {user_tz})")
    elif circadian <= 0.2:
        reasons.append(f"off-peak hour ({local_hour:02d}:00 {user_tz})")
    if existing == 0:
        reasons.append("no prior meetings that day — preserves focus blocks")
    elif existing < density_ceiling:
        reasons.append(f"light day ({existing} existing meeting{'s' if existing != 1 else ''})")
    else:
        reasons.append(f"fragmented day ({existing} meetings, ceiling {density_ceiling})")
    if fairness_counts is not None:
        if fairness >= 0.9:
            reasons.append("fairest available host load")
        else:
            reasons.append(f"host load {fairness_counts.get(cand.host_id, 0)} (balanced)")
    if lead_days < 2:
        reasons.append("near-term slot")
    if pref_reason:
        reasons.append(pref_reason)
    else:
        reasons.append("all participants in comfortable local hours")

    cand.score = round(score, 6)
    cand.factors = {
        "circadian": round(circadian, 3),
        "fragmentation": round(fragmentation, 3),
        "fairness": round(fairness, 3),
        "lead_time": round(lead, 3),
        "preference": round(preference, 3),
        "existing_meetings_that_day": existing,
    }
    cand.reasons = reasons
    return cand


def rank_slots(
    s,
    *,
    host_id: str,
    participants: list[str],
    from_dt: datetime,
    to_dt: datetime,
    duration_minutes: int,
    schedule: dict | None,
    resource_ids: list[str] | None = None,
    event_type_id: str | None = None,
    attendee_tzs: list[str] | None = None,
    density_ceiling: int = 6,
    series_index: int | None = None,
    limit: int = 25,
) -> list[dict]:
    """Ranked candidate slots with deterministic ordering and reasons."""
    weights = solver_weights(s)
    free, tzinfo = av.free_intervals_for_user(
        s, host_id, schedule or {"timezone": "UTC", "rules": [], "overrides": []},
        from_dt, to_dt, 0, 0,
    )
    # N+1 prevention: subtract participant busy ONCE (interval math) instead
    # of re-validating every candidate slot with per-candidate queries.
    cuts: list[av.Interval] = []
    win_from = from_dt - timedelta(minutes=1)
    win_to = to_dt + timedelta(minutes=1)
    # batched participant busy (4 grouped queries instead of 4N)
    cuts.extend(av.users_busy(s, participants, win_from, win_to))
    free = interval_subtract(free, cuts)

    step = 15 * 60
    dur = duration_minutes * 60
    now = utcnow()
    cands: list[Candidate] = []
    # fairness spans every host of the window's meetings (host + participants
    # who may host) so the metric is not degenerate against itself
    fairness_counts = assignment_counts(s, list({host_id, *participants}), 30)
    circ_map = circadian_histogram(s, host_id, str(tzinfo))
    meet_map = meetings_per_day(s, host_id, from_dt, to_dt)

    # raw reservations fetched once; shared-resource groups (same event type +
    # same slot start) are filtered per candidate window
    reservations = av.resource_reservations(s, resource_ids, win_from, win_to) if resource_ids else []

    for st_epoch, en_epoch in sorted(free):
        t = st_epoch + (-(st_epoch % step))
        while t + dur <= en_epoch:
            start = datetime.fromtimestamp(t, tz=timezone.utc)
            end = start + timedelta(minutes=duration_minutes)
            rbusy = [
                (int(st_.timestamp()), int(en_.timestamp()))
                for _rid, st_, en_, et in reservations
                if not (event_type_id and et == str(event_type_id) and st_ == start)
            ]
            if any(st_ < end.timestamp() and en_ > start.timestamp() for st_, en_ in rbusy):
                t += step
                continue  # shared resource unavailable at this candidate start
            cands.append(Candidate(start=start, end=end, host_id=host_id, participants=participants))
            t += step

    scored = [
        score_candidate(
            s, c, weights=weights, user_tz=str(tzinfo), attendee_tzs=attendee_tzs,
            density_ceiling=density_ceiling, fairness_counts=fairness_counts, now=now,
            series_index=series_index, circadian_map=circ_map, meetings_map=meet_map,
        )
        for c in cands
    ]
    scored.sort(key=lambda c: (-c.score, c.start))
    return [
        {
            "start": c.start.astimezone(timezone.utc).isoformat(),
            "end": c.end.astimezone(timezone.utc).isoformat(),
            "score": c.score,
            "factors": c.factors,
            "reasons": c.reasons,
        }
        for c in scored[:limit]
    ]


# --- multi-meeting CSP ---------------------------------------------------------

@dataclass
class Meeting:
    id: str
    duration_minutes: int
    participants: list[str]
    in_person: bool = False
    not_before: datetime | None = None
    not_after: datetime | None = None


def schedule_multi(
    s,
    *,
    meetings: list[Meeting],
    host_id: str,
    from_dt: datetime,
    to_dt: datetime,
    schedule: dict | None,
    dependencies: list[dict] | None = None,
    density_ceiling: int = 6,
    travel_minutes: int = 30,
    weights: dict | None = None,
) -> dict:
    """Assign every meeting a slot subject to:
      - availability windows + busy calendars + buffers (via slot_is_free)
      - pairwise non-overlap for shared participants
      - dependencies: `before` must start (and end) before `after` starts
      - density ceiling: max meetings per day per participant
      - travel gap between consecutive in-person meetings (same host)
    Returns assignments with reasons, or per-meeting blocking constraints
    (ranked near-misses) when infeasible. Deterministic backtracking."""
    weights = weights or DEFAULT_WEIGHTS
    dependencies = dependencies or []
    now = utcnow()

    # candidate slots per meeting (ranked by utility) — top 200 for tractability
    all_party = sorted({host_id, *(p for m in meetings for p in m.participants)})
    attendee_tzs = None
    ranked: dict[str, list[Candidate]] = {}
    for m in meetings:
        free, tzinfo = av.free_intervals_for_user(
            s, host_id, schedule or {"timezone": "UTC", "rules": [], "overrides": []},
            from_dt, to_dt, 0, 0,
        )
        step = 15 * 60
        dur = m.duration_minutes * 60
        cands: list[Candidate] = []
        for st_epoch, en_epoch in sorted(free):
            t = st_epoch + (-(st_epoch % step))
            while t + dur <= en_epoch:
                start = datetime.fromtimestamp(t, tz=timezone.utc)
                if m.not_before and start < m.not_before:
                    t += step
                    continue
                if m.not_after and start >= m.not_after:
                    t += step
                    continue
                cands.append(Candidate(start=start, end=start + timedelta(minutes=m.duration_minutes),
                                       host_id=host_id, participants=m.participants))
                t += step
        fairness = assignment_counts(s, all_party, 30)
        scored = [
            score_candidate(s, c, weights=weights, user_tz=str(schedule["timezone"]) if schedule else "UTC",
                            density_ceiling=density_ceiling, fairness_counts=fairness, now=now)
            for c in cands
        ]
        scored.sort(key=lambda c: (-c.score, c.start))
        ranked[m.id] = scored[:200]

    order = _topological_order(meetings, dependencies)
    if order is None:
        return {"assignments": [], "feasible": False, "blocking": {"error": "dependency cycle detected"}}

    assignment: dict[str, Candidate] = {}

    def overlaps(c1: Candidate, c2: Candidate, shared: bool) -> bool:
        return shared and c1.start < c2.end and c2.start < c1.end

    def shared_participants(m1: Meeting, m2: Meeting) -> bool:
        # the HOST counts as a participant of every meeting: two meetings on
        # the same host must never overlap even when their guest lists differ
        return bool(
            (set(m1.participants) | {host_id}) & (set(m2.participants) | {host_id})
        )

    def consistent(m: Meeting, cand: Candidate) -> tuple[bool, str]:
        # pairwise overlap
        for other_id, ocand in assignment.items():
            om = next(x for x in meetings if x.id == other_id)
            if overlaps(cand, ocand, shared_participants(m, om)):
                return False, f"conflicts with {other_id} at {ocand.start.isoformat()}"
            if m.in_person and om.in_person:
                gap_ok = (cand.start >= ocand.end + timedelta(minutes=travel_minutes)
                          or ocand.start >= cand.end + timedelta(minutes=travel_minutes))
                if not gap_ok:
                    return False, f"travel gap ({travel_minutes}min) missing around {other_id}"
        # dependencies
        for dep in dependencies:
            if dep.get("after") == m.id and dep.get("before") in assignment:
                b = assignment[dep["before"]]
                if b.end > cand.start:
                    return False, f"dependency: {dep['before']} must complete first"
            if dep.get("before") == m.id and dep.get("after") in assignment:
                a = assignment[dep["after"]]
                if cand.end > a.start:
                    return False, f"dependency: must complete before {dep['after']}"
        # density ceiling per participant-day
        days: dict[tuple, int] = {}
        for mid, ocand in assignment.items():
            om = next(x for x in meetings if x.id == mid)
            for p in set(om.participants) & set(m.participants):
                key = (p, ocand.start.date())
                days[key] = days.get(key, 0) + 1
        for p in set(m.participants):
            key = (p, cand.start.date())
            if days.get(key, 0) >= density_ceiling:
                return False, f"focus block: {p} already at {density_ceiling} meetings that day"
        return True, "ok"

    def backtrack(idx: int) -> bool:
        if idx == len(order):
            return True
        m = next(x for x in meetings if x.id == order[idx])
        for cand in ranked[m.id]:
            ok, why = consistent(m, cand)
            if not ok:
                continue
            ok2, why2 = av.slot_is_free(
                s, user_id=host_id, schedule=schedule, start=cand.start,
                duration_minutes=m.duration_minutes,
                participants=m.participants,
            )
            if not ok2:
                continue
            assignment[m.id] = cand
            if backtrack(idx + 1):
                return True
            del assignment[m.id]
        return False

    feasible = backtrack(0)
    if not feasible:
        blocking: dict[str, list[str]] = {}
        for m in meetings:
            reasons = []
            for cand in ranked[m.id][:5]:
                ok, why = consistent(m, cand)
                reasons.append(why if not ok else "assignable alone")
            blocking[m.id] = sorted(set(reasons)) or ["no candidate slots in window"]
        return {"assignments": [], "feasible": False, "blocking": blocking}

    out = []
    for m in meetings:
        cand = assignment[m.id]
        out.append({
            "meeting_id": m.id,
            "start": cand.start.astimezone(timezone.utc).isoformat(),
            "end": cand.end.astimezone(timezone.utc).isoformat(),
            "score": cand.score,
            "reasons": cand.reasons,
        })
    out.sort(key=lambda x: x["start"])
    return {"assignments": out, "feasible": True, "blocking": {}}


def _topological_order(meetings: list[Meeting], dependencies: list[dict]) -> list[str] | None:
    """Kahn's algorithm; stable (input order preserved among ready nodes)."""
    ids = [m.id for m in meetings]
    indeg = {i: 0 for i in ids}
    adj: dict[str, list[str]] = {i: [] for i in ids}
    for dep in dependencies:
        b, a = dep.get("before"), dep.get("after")
        if b in indeg and a in indeg:
            adj[b].append(a)
            indeg[a] += 1
    ready = [i for i in ids if indeg[i] == 0]
    out: list[str] = []
    while ready:
        node = ready.pop(0)
        out.append(node)
        for nxt in adj[node]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                ready.append(nxt)
    if len(out) != len(ids):
        return None
    return out


# --- "Batch My Meetings" / focus-time guardrails ------------------------------------
#
# Scores slots adjacent to existing bookings so calls cluster into shared
# windows and uninterrupted 3-4h deep-work blocks survive. Applies daily
# cognitive load caps: max meeting hours per day and max consecutive calls.

def cognitive_settings(s) -> dict:
    """Daily caps from system_settings.cognitive_load (overridable per request)."""
    try:
        row = s.execute(
            select(system_settings.c.value).where(system_settings.c.key == "cognitive_load")
        ).scalar()
        if row:
            return {
                "max_meeting_hours_per_day": float(row.get("max_meeting_hours_per_day", 4)),
                "max_consecutive_calls": int(row.get("max_consecutive_calls", 3)),
                "focus_block_minutes": int(row.get("focus_block_minutes", 180)),
            }
    except Exception:
        pass
    return {"max_meeting_hours_per_day": 4, "max_consecutive_calls": 3, "focus_block_minutes": 180}


def _day_load(s, user_id: str, day: datetime.date, tz: ZoneInfo) -> tuple[float, list[tuple[int, int]]]:
    """(total meeting minutes, ordered busy intervals) for one LOCAL day —
    day boundaries follow the user's timezone, not UTC."""
    day_start = datetime(day.year, day.month, day.day, tzinfo=tz).astimezone(timezone.utc)
    rows = s.execute(
        select(bookings.c.starts_at, bookings.c.ends_at).where(
            bookings.c.host_user_id == user_id,
            bookings.c.status.in_(("hold", "pending_approval", "confirmed", "completed")),
            bookings.c.starts_at >= day_start,
            bookings.c.starts_at < day_start + timedelta(days=1),
        ).order_by(bookings.c.starts_at)
    ).all()
    minutes = sum(int((e - st).total_seconds() // 60) for st, e in rows)
    return float(minutes), [(int(st.timestamp()), int(e.timestamp())) for st, e in rows]


def _consecutive_at(intervals: list[tuple[int, int]], start: int, end: int, gap_seconds: int = 900) -> int:
    """Number of distinct call runs touching/adjacent (<=15min gap) to the
    candidate window — the whole day's schedule with the candidate merged in."""
    merged = sorted(list(intervals) + [(start, end)])
    runs, current_end = 0, None
    for s0, e0 in merged:
        if current_end is None or s0 - current_end > gap_seconds:
            runs += 1
        current_end = max(current_end or 0, e0)
    return runs


def score_focus_candidate(
    s,
    cand: "Candidate",
    *,
    caps: dict,
    day_minutes: float,
    day_intervals: list[tuple[int, int]],
) -> "Candidate":
    """Batch-mode utility: proximity to existing meetings + cap feasibility."""
    dur_minutes = int((cand.end - cand.start).total_seconds() // 60)
    new_day_minutes = day_minutes + dur_minutes

    # distance to the nearest existing meeting (adjacency is the goal)
    start_e = int(cand.start.timestamp())
    end_e = int(cand.end.timestamp())
    nearest = min(
        (min(abs(start_e - s0), abs(s0 - end_e), abs(end_e - e0)) for s0, e0 in day_intervals),
        default=10 ** 9,
    )
    adjacency = max(0.0, 1.0 - (nearest / (4 * 3600)))  # within 4h scales to 1.0

    after_hours = new_day_minutes / 60.0
    hours_factor = max(0.0, 1.0 - max(0.0, after_hours - caps["max_meeting_hours_per_day"]) / 4.0)
    consecutive = _consecutive_at(day_intervals, start_e, end_e)
    consec_factor = max(0.0, 1.0 - max(0, consecutive - caps["max_consecutive_calls"]) / 3.0)

    score = 0.6 * adjacency + 0.2 * hours_factor + 0.2 * consec_factor
    reasons = []
    if adjacency > 0.75:
        reasons.append("clusters next to an existing meeting — preserves a long focus block")
    elif day_intervals:
        reasons.append("spreads the day out (no adjacent meetings)")
    else:
        reasons.append("first meeting of the day — whole afternoon remains available")
    if hours_factor < 1.0:
        reasons.append(f"exceeds daily meeting-hour cap ({caps['max_meeting_hours_per_day']}h)")
    if consec_factor < 1.0:
        reasons.append(f"exceeds consecutive-call cap ({caps['max_consecutive_calls']})")
    cand.score = round(score, 6)
    cand.factors = {"adjacency": round(adjacency, 3), "day_hours_after": round(after_hours, 2),
                    "consecutive": consecutive}
    cand.reasons = reasons
    return cand


def rank_slots_focus(
    s,
    *,
    host_id: str,
    participants: list[str],
    from_dt: datetime,
    to_dt: datetime,
    duration_minutes: int,
    schedule: dict | None,
    resource_ids: list[str] | None = None,
    event_type_id: str | None = None,
    attendee_tzs: list[str] | None = None,
    limit: int = 25,
    caps_overrides: dict | None = None,
    meetings: list[dict] | None = None,
) -> list[dict]:
    """'Batch My Meetings' ranked slots with cognitive-load guardrails."""
    caps = {**cognitive_settings(s), **(caps_overrides or {})}
    free, tzinfo = av.free_intervals_for_user(
        s, host_id, schedule or {"timezone": "UTC", "rules": [], "overrides": []},
        from_dt, to_dt, 0, 0,
    )
    cuts: list[av.Interval] = []
    win_from = from_dt - timedelta(minutes=1)
    win_to = to_dt + timedelta(minutes=1)
    # batched participant busy (4 grouped queries instead of 4N)
    cuts.extend(av.users_busy(s, participants, win_from, win_to))
    free = interval_subtract(free, cuts)

    step = 15 * 60
    dur = duration_minutes * 60
    cands: list[Candidate] = []
    days_cache: dict[datetime.date, tuple[float, list[tuple[int, int]]]] = {}

    reservations = av.resource_reservations(s, resource_ids, win_from, win_to) if resource_ids else []

    for st_epoch, en_epoch in sorted(free):
        t = st_epoch + (-(st_epoch % step))
        while t + dur <= en_epoch:
            start = datetime.fromtimestamp(t, tz=timezone.utc)
            end = start + timedelta(minutes=duration_minutes)
            rbusy = [
                (int(st_.timestamp()), int(en_.timestamp()))
                for _rid, st_, en_, et in reservations
                if not (event_type_id and et == str(event_type_id) and st_ == start)
            ]
            if any(st_ < end.timestamp() and en_ > start.timestamp() for st_, en_ in rbusy):
                t += step
                continue
            day = start.astimezone(tzinfo).date()
            if day not in days_cache:
                if meetings is not None:
                    day_meetings = [
                        m for m in meetings
                        if datetime.fromisoformat(m["start"]).astimezone(tzinfo).date() == day
                    ]
                    minutes = sum(
                        int((datetime.fromisoformat(m["end"]).timestamp()
                             - datetime.fromisoformat(m["start"]).timestamp()) // 60)
                        for m in day_meetings
                    )
                    ivals = [
                        (int(datetime.fromisoformat(m["start"]).timestamp()),
                         int(datetime.fromisoformat(m["end"]).timestamp()))
                        for m in day_meetings
                    ]
                    days_cache[day] = (float(minutes), sorted(ivals))
                else:
                    days_cache[day] = _day_load(s, host_id, day, tzinfo)
            day_minutes, day_intervals = days_cache[day]
            cands.append(Candidate(start=start, end=start + timedelta(minutes=duration_minutes),
                                   host_id=host_id, participants=participants))
            t += step

    scored = [
        score_focus_candidate(s, c, caps=caps, day_minutes=days_cache[c.start.astimezone(tzinfo).date()][0],
                              day_intervals=days_cache[c.start.astimezone(tzinfo).date()][1])
        for c in cands
    ]
    scored.sort(key=lambda c: (-c.score, c.start))
    return [
        {
            "start": c.start.astimezone(timezone.utc).isoformat(),
            "end": c.end.astimezone(timezone.utc).isoformat(),
            "score": c.score,
            "factors": c.factors,
            "reasons": c.reasons,
        }
        for c in scored[:limit]
    ]
