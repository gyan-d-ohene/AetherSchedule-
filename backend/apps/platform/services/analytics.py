"""Analytics queries — real SQL over real data. Every number the dashboards
render comes from these functions; empty databases produce zeros/empties.

All functions accept an optional org filter (None = platform-wide) and an
inclusive date range. Aggregates run server-side (PostgreSQL), no N+1."""
from __future__ import annotations

from datetime import timedelta

from django.db import connection
from django.utils import timezone

ACTIVE_STATUSES = ("hold", "pending_approval", "confirmed")


def _range(from_dt, to_dt):
    if from_dt is None:
        from_dt = timezone.now() - timedelta(days=30)
    if to_dt is None:
        to_dt = timezone.now()
    return from_dt, to_dt


def _org_clause(org_id, alias="b") -> tuple[str, list]:
    if org_id:
        return f" AND {alias}.org_id = %s", [org_id]
    return "", []


def _q(sql: str, params: list | None = None) -> list[dict]:
    params = params or []
    with connection.cursor() as cur:
        cur.execute(sql, params)
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


# --- KPIs ------------------------------------------------------------------

def kpis(org_id: str | None, from_dt, to_dt) -> dict:
    from_dt, to_dt = _range(from_dt, to_dt)
    span = to_dt - from_dt
    prev_from, prev_to = from_dt - span, from_dt
    org, params = _org_clause(org_id)

    bookings_now = _q(
        f"SELECT COUNT(*) AS c FROM bookings b WHERE b.created_at >= %s AND b.created_at < %s{org} AND b.status != 'hold'",
        [from_dt.isoformat(), to_dt.isoformat()] + params)[0]["c"]
    bookings_prev = _q(
        f"SELECT COUNT(*) AS c FROM bookings b WHERE b.created_at >= %s AND b.created_at < %s{org} AND b.status != 'hold'",
        [prev_from.isoformat(), prev_to.isoformat()] + params)[0]["c"]

    def status_count(status: str, a: str, b: str) -> int:
        # placeholder order: created_at >= a, created_at < b, [org_id], status
        return _q(
            f"SELECT COUNT(*) AS c FROM bookings b WHERE b.created_at >= %s AND b.created_at < %s{org} AND b.status = %s",
            [a, b] + params + [status])[0]["c"]

    users_now = _q("SELECT COUNT(*) AS c FROM users u WHERE u.created_at >= %s AND u.created_at < %s",
                   [from_dt.isoformat(), to_dt.isoformat()])[0]["c"]
    users_prev = _q("SELECT COUNT(*) AS c FROM users u WHERE u.created_at >= %s AND u.created_at < %s",
                    [prev_from.isoformat(), prev_to.isoformat()])[0]["c"]
    total_users = _q("SELECT COUNT(*) AS c FROM users u WHERE u.is_active = true")[0]["c"]
    active_users = _q(
        "SELECT COUNT(DISTINCT b.host_user_id) AS c FROM bookings b WHERE b.created_at >= %s",
        [from_dt.isoformat()])[0]["c"]
    orgs_total = _q("SELECT COUNT(*) AS c FROM organizations o WHERE o.status = 'active'")[0]["c"]
    upcoming = _q(
        f"SELECT COUNT(*) AS c FROM bookings b WHERE b.starts_at >= %s AND b.status IN ('pending_approval','confirmed','pending_payment') AND b.status != 'hold'{org}",
        [timezone.now().isoformat()] + params)[0]["c"]
    completed = status_count("completed", from_dt.isoformat(), to_dt.isoformat())
    cancelled = status_count("cancelled", from_dt.isoformat(), to_dt.isoformat())
    no_shows = status_count("no_show", from_dt.isoformat(), to_dt.isoformat())
    decided = completed + cancelled + no_shows
    no_show_rate = round(no_shows / decided * 100, 1) if decided else 0.0

    def pct(now_v: int, prev_v: int) -> float | None:
        if prev_v == 0:
            return None
        return round((now_v - prev_v) / prev_v * 100, 1)

    return {
        "total_users": total_users,
        "active_users": active_users,
        "new_registrations": users_now,
        "new_registrations_change": pct(users_now, users_prev),
        "total_organizations": orgs_total,
        "total_bookings": bookings_now,
        "total_bookings_change": pct(bookings_now, bookings_prev),
        "completed_bookings": completed,
        "cancelled_bookings": cancelled,
        "upcoming_appointments": upcoming,
        "no_show_rate": no_show_rate,
        "range": {"from": from_dt.isoformat(), "to": to_dt.isoformat()},
    }


# --- trends ------------------------------------------------------------------

def booking_trends(org_id: str | None, from_dt, to_dt, bucket: str = "day") -> list[dict]:
    from_dt, to_dt = _range(from_dt, to_dt)
    org, params = _org_clause(org_id)
    unit = {"day": "day", "week": "week", "month": "month"}[bucket]
    rows = _q(
        f"""SELECT date_trunc('{unit}', b.created_at) AS bucket,
                   COUNT(*) AS bookings,
                   COUNT(*) FILTER (WHERE b.status = 'completed') AS completed,
                   COUNT(*) FILTER (WHERE b.status = 'cancelled') AS cancelled,
                   COUNT(*) FILTER (WHERE b.status = 'no_show') AS no_shows
            FROM bookings b
            WHERE b.created_at >= %s AND b.created_at < %s{org} AND b.status != 'hold'
            GROUP BY 1 ORDER BY 1""",
        [from_dt.isoformat(), to_dt.isoformat()] + params,
    )
    return [
        {
            "bucket": r["bucket"].isoformat(),
            "bookings": r["bookings"], "completed": r["completed"],
            "cancelled": r["cancelled"], "no_shows": r["no_shows"],
            "cancellation_rate": round(r["cancelled"] / r["bookings"] * 100, 1) if r["bookings"] else 0.0,
        }
        for r in rows
    ]


def user_growth(from_dt, to_dt) -> list[dict]:
    from_dt, to_dt = _range(from_dt, to_dt)
    rows = _q(
        """SELECT date_trunc('day', u.created_at) AS bucket,
                  COUNT(*) AS new_users,
                  SUM(COUNT(*)) OVER (ORDER BY date_trunc('day', u.created_at)) AS cumulative
           FROM users u
           WHERE u.created_at >= %s AND u.created_at < %s
           GROUP BY 1 ORDER BY 1""",
        [from_dt.isoformat(), to_dt.isoformat()],
    )
    return [{"bucket": r["bucket"].isoformat(), "new_users": r["new_users"], "cumulative": r["cumulative"]} for r in rows]


def org_growth(from_dt, to_dt) -> list[dict]:
    from_dt, to_dt = _range(from_dt, to_dt)
    rows = _q(
        """SELECT date_trunc('day', o.created_at) AS bucket, COUNT(*) AS new_orgs,
                  SUM(COUNT(*)) OVER (ORDER BY date_trunc('day', o.created_at)) AS cumulative
           FROM organizations o
           WHERE o.created_at >= %s AND o.created_at < %s
           GROUP BY 1 ORDER BY 1""",
        [from_dt.isoformat(), to_dt.isoformat()],
    )
    return [{"bucket": r["bucket"].isoformat(), "new_orgs": r["new_orgs"], "cumulative": r["cumulative"]} for r in rows]


def event_type_distribution(org_id: str | None, from_dt, to_dt) -> list[dict]:
    from_dt, to_dt = _range(from_dt, to_dt)
    org, params = _org_clause(org_id)
    rows = _q(
        f"""SELECT e.name AS event_type, e.color AS color, COUNT(b.id) AS bookings,
                   COUNT(b.id) FILTER (WHERE b.status = 'completed') AS completed,
                   COUNT(b.id) FILTER (WHERE b.status = 'no_show') AS no_shows
            FROM bookings b JOIN event_types e ON e.id = b.event_type_id
            WHERE b.created_at >= %s AND b.created_at < %s{org}
            GROUP BY e.name, e.color ORDER BY bookings DESC LIMIT 20""",
        [from_dt.isoformat(), to_dt.isoformat()] + params,
    )
    return [
        {"event_type": r["event_type"], "color": r["color"], "bookings": r["bookings"],
         "completion_rate": round(r["completed"] / r["bookings"] * 100, 1) if r["bookings"] else 0.0,
         "no_show_rate": round(r["no_shows"] / r["bookings"] * 100, 1) if r["bookings"] else 0.0}
        for r in rows
    ]


def hour_heatmap(org_id: str | None, from_dt, to_dt) -> list[dict]:
    """Booking count by day-of-week × hour-of-day (UTC)."""
    from_dt, to_dt = _range(from_dt, to_dt)
    org, params = _org_clause(org_id)
    rows = _q(
        f"""SELECT EXTRACT(ISODOW FROM b.starts_at)::int AS dow,
                   EXTRACT(HOUR FROM b.starts_at)::int AS hour,
                   COUNT(*) AS bookings
            FROM bookings b
            WHERE b.created_at >= %s AND b.created_at < %s{org} AND b.status != 'hold'
            GROUP BY 1, 2""",
        [from_dt.isoformat(), to_dt.isoformat()] + params,
    )
    return [{"dow": r["dow"], "hour": r["hour"], "bookings": r["bookings"]} for r in rows]


def funnel(org_id: str | None, from_dt, to_dt) -> dict:
    from_dt, to_dt = _range(from_dt, to_dt)
    org, params = _org_clause(org_id, "a")
    rows = _q(
        f"""SELECT a.event_type, COUNT(*) AS events
            FROM analytics_events a
            WHERE a.created_at >= %s AND a.created_at < %s{org}
              AND a.event_type IN ('booking_page_view','slot_view','booking_started','booking_completed')
            GROUP BY 1""",
        [from_dt.isoformat(), to_dt.isoformat()] + params,
    )
    counts = {r["event_type"]: r["events"] for r in rows}
    return {
        "stages": ["booking_page_view", "slot_view", "booking_started", "booking_completed"],
        "counts": [counts.get(s, 0) for s in ("booking_page_view", "slot_view", "booking_started", "booking_completed")],
    }


def cohorts(org_id: str | None, from_dt, to_dt) -> list[dict]:
    """Attendee cohort retention: repeat booking rate by first-booking month."""
    from_dt, to_dt = _range(from_dt, to_dt)
    org, params = _org_clause(org_id)
    rows = _q(
        f"""WITH first_booking AS (
                SELECT attendee_email, MIN(date_trunc('month', created_at)) AS cohort
                FROM bookings b WHERE 1=1{org} GROUP BY 1
            )
            SELECT f.cohort AS bucket,
                   COUNT(*) AS attendees,
                   COUNT(*) FILTER (WHERE (
                        SELECT COUNT(*) FROM bookings b2
                        WHERE b2.attendee_email = f.attendee_email AND b2.status NOT IN ('hold','cancelled')
                   ) > 1) AS repeat_attendees
            FROM first_booking f
            WHERE f.cohort >= date_trunc('month', %s::timestamptz) AND f.cohort <= date_trunc('month', %s::timestamptz)
            GROUP BY 1 ORDER BY 1""",
        # placeholder order: [org_id] (CTE) comes first in the SQL text
        params + [from_dt.isoformat(), to_dt.isoformat()],
    )
    return [
        {"bucket": r["bucket"].isoformat(), "attendees": r["attendees"],
         "repeat_attendees": r["repeat_attendees"],
         "retention_pct": round(r["repeat_attendees"] / r["attendees"] * 100, 1) if r["attendees"] else 0.0}
        for r in rows
    ]


def team_performance(org_id: str | None, from_dt, to_dt) -> list[dict]:
    """Round-robin fairness + no-show rates per team member."""
    from_dt, to_dt = _range(from_dt, to_dt)
    org, params = _org_clause(org_id)
    rows = _q(
        f"""SELECT u.display_name, u.full_name, u.email,
                   COUNT(b.id) AS bookings,
                   COUNT(b.id) FILTER (WHERE b.status = 'completed') AS completed,
                   COUNT(b.id) FILTER (WHERE b.status = 'no_show') AS no_shows,
                   AVG(EXTRACT(EPOCH FROM (b.approved_at - b.created_at))/60) FILTER (WHERE b.approved_at IS NOT NULL) AS avg_confirm_minutes
            FROM users u
            JOIN bookings b ON b.host_user_id = u.id
            WHERE b.created_at >= %s AND b.created_at < %s{org}
            GROUP BY u.id, u.display_name, u.full_name, u.email
            ORDER BY bookings DESC LIMIT 100""",
        [from_dt.isoformat(), to_dt.isoformat()] + params,
    )
    return [
        {
            "name": r["display_name"] or r["full_name"] or r["email"].split("@")[0],
            "bookings": r["bookings"], "completed": r["completed"], "no_shows": r["no_shows"],
            "no_show_rate": round(r["no_shows"] / r["bookings"] * 100, 1) if r["bookings"] else 0.0,
            "avg_confirm_minutes": round(r["avg_confirm_minutes"], 1) if r["avg_confirm_minutes"] is not None else None,
        }
        for r in rows
    ]


def revenue_trends(org_id: str | None, from_dt, to_dt) -> list[dict]:
    from_dt, to_dt = _range(from_dt, to_dt)
    org, params = _org_clause(org_id, "p")
    rows = _q(
        f"""SELECT date_trunc('day', p.created_at) AS bucket,
                   SUM(p.amount_cents) FILTER (WHERE p.status = 'paid') AS paid_cents,
                   SUM(p.amount_cents) FILTER (WHERE p.status = 'refunded') AS refunded_cents
            FROM payment_records p
            WHERE p.created_at >= %s AND p.created_at < %s{org}
            GROUP BY 1 ORDER BY 1""",
        [from_dt.isoformat(), to_dt.isoformat()] + params,
    )
    return [
        {"bucket": r["bucket"].isoformat(), "paid_cents": r["paid_cents"] or 0, "refunded_cents": r["refunded_cents"] or 0}
        for r in rows
    ]


# --- anomaly detection (rolling z-score, statistical, no ML API) ---------------

def detect_anomalies(window_days: int = 30, threshold: float = 2.5) -> list[dict]:
    flags: list[dict] = []
    for metric, label in (
        ("bookings", "booking volume"),
        ("cancelled", "cancellations"),
        ("no_shows", "no-shows"),
    ):
        col = {"bookings": "bookings", "cancelled": "cancelled", "no_shows": "no_shows"}[metric]
        rows = _q(
            f"""SELECT date_trunc('day', b.created_at) AS d, COUNT(*) AS bookings,
                       COUNT(*) FILTER (WHERE b.status = 'cancelled') AS cancelled,
                       COUNT(*) FILTER (WHERE b.status = 'no_show') AS no_shows
                FROM bookings b
                WHERE b.created_at >= %s AND b.status != 'hold'
                GROUP BY 1 ORDER BY 1""",
            [(timezone.now() - timedelta(days=window_days)).isoformat()],
        )
        series = [r[col] for r in rows]
        if len(series) < 7:
            continue
        import statistics

        baseline = series[:-1]
        mean = statistics.mean(baseline) if baseline else 0
        std = statistics.pstdev(baseline) if len(baseline) > 1 else 0
        last = series[-1]
        z = (last - mean) / std if std else 0
        if abs(z) >= threshold and (metric != "bookings" or last < mean):
            direction = "spike" if z > 0 else "drop"
            flags.append({
                "metric": metric,
                "label": label,
                "z": round(z, 2),
                "value": last,
                "baseline_mean": round(mean, 1),
                "message": f"{label} {direction}: {last} vs baseline {round(mean, 1)}",
                "window_days": window_days,
            })
    return flags


def recent_signups(limit: int = 8) -> list[dict]:
    return _q(
        "SELECT email, full_name, created_at FROM users ORDER BY created_at DESC LIMIT %s", [limit]
    )


def recent_bookings(org_id: str | None, limit: int = 8) -> list[dict]:
    org, params = _org_clause(org_id)
    rows = _q(
        f"""SELECT b.id, b.attendee_name, b.attendee_email, b.status, b.starts_at,
                   e.name AS event_type
            FROM bookings b JOIN event_types e ON e.id = b.event_type_id
            WHERE 1=1{org} ORDER BY b.created_at DESC LIMIT %s""",
        params + [limit],
    )
    return rows


def org_health(org_id: str | None) -> dict:
    """Org health score: booking volume stability + cancellation rate."""
    from_dt = timezone.now() - timedelta(days=30)
    trends = booking_trends(org_id, from_dt, timezone.now())
    total = sum(t["bookings"] for t in trends)
    cancelled = sum(t["cancelled"] for t in trends)
    cancel_rate = cancelled / total if total else 0
    volume = min(1.0, total / 50)  # 50 bookings/month = full score
    score = round((volume * 0.6 + (1 - min(1.0, cancel_rate * 2)) * 0.4) * 100)
    return {"score": score, "bookings_30d": total, "cancellation_rate": round(cancel_rate * 100, 1)}
