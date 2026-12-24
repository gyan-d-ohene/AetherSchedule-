"""Round-robin assignment with a rolling fairness ledger, weights and
per-period caps. Deterministic: ties break on the lowest member id."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import and_, func, select

from aether_shared.enums import ACTIVE_BOOKING_STATUSES
from aether_shared.tables import bookings
from aether_shared.utils import utcnow

ACTIVE = ACTIVE_BOOKING_STATUSES  # slot-locking statuses incl. pending_payment


def assignment_counts(s, member_ids: list[str], window_days: int, now=None) -> dict[str, int]:
    now = now or utcnow()
    since = now - timedelta(days=window_days)
    rows = s.execute(
        select(bookings.c.host_user_id, func.count())
        .where(
            bookings.c.host_user_id.in_(member_ids),
            bookings.c.status.in_(ACTIVE),
            bookings.c.created_at >= since,
        )
        .group_by(bookings.c.host_user_id)
    ).all()
    counts = {str(mid): 0 for mid in member_ids}
    for uid, cnt in rows:
        counts[str(uid)] = int(cnt)
    return counts


def pick_round_robin_member(s, team_id: str, member_ids: list[str], cfg: dict) -> str:
    """Lowest weighted load in the rolling window wins; capped members are
    skipped; ties resolve to the lexicographically lowest id (deterministic)."""
    window_days = int(cfg.get("window_days") or 30)
    caps = cfg.get("max_per_period")  # int or None
    weights = cfg.get("weights") or {}

    counts = assignment_counts(s, member_ids, window_days)
    eligible = []
    for mid in member_ids:
        if caps is not None and counts[str(mid)] >= int(caps):
            continue
        weight = float(weights.get(str(mid), 1.0)) or 1.0
        eligible.append((counts[str(mid)] / weight, mid))
    if not eligible:
        # everyone at cap — degrade gracefully by least-loaded
        eligible = [(counts[str(m)], m) for m in member_ids]
    eligible.sort(key=lambda x: (x[0], x[1]))
    return eligible[0][1]
