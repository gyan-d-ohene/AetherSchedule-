"""Resource availability read paths.

Authorization mirrors the slots router: resource calendars belong to an
organization, so anonymous callers get 401; user JWTs must be org members
(or platform admins); API keys need read:availability scope + org match —
deps.authorize_org_access enforces all three.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select

from aether_shared.tables import resources
from aether_shared.utils import utcnow

from app.db import get_session_factory
from app.deps import AuthCtx, authorize_org_access, optional_user
from app.services import availability as av

router = APIRouter()

MAX_RANGE_DAYS = 62  # bound on from→to windows (DoS guard, mirrors /slots)


@router.get("/resources/availability")
def resource_availability(
    resource_ids: str = Query(..., description="comma-separated resource ids"),
    from_time: datetime | None = Query(default=None, alias="from"),
    to_time: datetime | None = Query(default=None, alias="to"),
    days: int = Query(default=7, ge=1, le=MAX_RANGE_DAYS),
    ctx: AuthCtx | None = Depends(optional_user),
):
    """Busy windows for one or more resources of organizations the caller may
    see (authenticated: org member / platform admin / owning API key)."""
    now = utcnow()
    from_dt = from_time or now
    to_dt = to_time or (from_dt + timedelta(days=days))
    if from_dt.tzinfo is None:
        from_dt = from_dt.replace(tzinfo=timezone.utc)
    if to_dt.tzinfo is None:
        to_dt = to_dt.replace(tzinfo=timezone.utc)
    if to_dt <= from_dt:
        raise HTTPException(422, "'to' must be after 'from'.")
    if (to_dt - from_dt) > timedelta(days=MAX_RANGE_DAYS):
        raise HTTPException(422, f"Requested window exceeds the {MAX_RANGE_DAYS}-day maximum.")

    ids = [r.strip() for r in resource_ids.split(",") if r.strip()]
    if not ids:
        raise HTTPException(422, "At least one resource id is required.")
    if ctx is None:
        raise HTTPException(401, detail="Authentication required")

    s = get_session_factory()()
    try:
        rows = s.execute(
            select(resources.c.id, resources.c.org_id).where(resources.c.id.in_(ids))
        ).all()
        if not rows:
            raise HTTPException(404, "No matching resources found.")
        for _rid, org_id in rows:
            authorize_org_access(ctx, str(org_id))
        busy = av.resource_busy(s, ids, from_dt, to_dt)
        return {
            "resource_ids": ids,
            "busy": [
                {
                    "start": datetime.fromtimestamp(st, tz=timezone.utc).isoformat(),
                    "end": datetime.fromtimestamp(en, tz=timezone.utc).isoformat(),
                }
                for st, en in sorted(busy)
            ],
        }
    finally:
        s.close()
