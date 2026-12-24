"""Slot generation + public booking-page slot listings.

Visibility rules (event_types.visibility):
  public  — listed on org/user pages, open slots to anyone
  hidden  — not listed, but reachable by direct link (by design: shareable
            private-ish booking pages without accounts)
  private — requires auth: JWT of the owning org's member (or the owner) or
            platform admin, or an API key of the owning org with
            read:availability.

Reads go through the read-replica session factory when configured
(db.get_read_session_factory); writes elsewhere always use the primary.
The listing window is clamped to MAX_RANGE_DAYS to bound query cost.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select

from aether_shared.enums import EVENT_VISIBILITY
from aether_shared.tables import analytics_events, event_types, organizations, users
from aether_shared.utils import utcnow

from app.db import get_read_session_factory, get_session_factory
from app.deps import AuthCtx, authorize_org_access, optional_user
from app.services import availability as av
from app.services.booking_service import _resolve_hosts
from app.services.rate_limit import limit_ip

router = APIRouter()

MAX_RANGE_DAYS = 62      # hard clamp on from→to listing windows (DoS bound)
MAX_DAYS_PARAM = 62      # matches MAX_RANGE_DAYS; `days` is a shorthand window
CAPTURE_LIMIT = 10       # analytics captures per IP per minute
CAPTURE_WINDOW_SECONDS = 60


def _resolve_event_type(s, *, event_type_id: str | None, org_slug: str | None,
                        user_slug: str | None, event_slug: str | None,
                        ctx: AuthCtx | None) -> dict:
    """Load the event type and enforce visibility (see module docstring)."""
    if event_type_id:
        row = s.execute(select(event_types).where(event_types.c.id == event_type_id)).mappings().first()
        if not row or row["deleted_at"] is not None or row["status"] != "active":
            raise HTTPException(404, "event type not found")
    else:
        if not (org_slug and event_slug):
            raise HTTPException(400, "event_type_id or (org_slug, event_slug) required")
        org = s.execute(select(organizations).where(organizations.c.slug == org_slug)).mappings().first()
        if not org:
            raise HTTPException(404, "organization not found")
        q = (
            select(event_types)
            .where(
                event_types.c.org_id == org["id"],
                event_types.c.slug == event_slug,
                event_types.c.status == "active",
            )
        )
        if user_slug:
            owner = s.execute(select(users.c.id).where(users.c.public_slug == user_slug)).scalar()
            if owner:
                q = q.where(event_types.c.owner_user_id == owner)
        row = s.execute(q).mappings().first()
        if not row:
            raise HTTPException(404, "event type not found")

    visibility = row["visibility"] if row["visibility"] in EVENT_VISIBILITY else "public"
    if visibility == "private":
        # direct-link friendly 404 for anonymous callers (no existence leak),
        # explicit 403 for authenticated callers that may not see it
        if ctx is None:
            raise HTTPException(401, "Authentication required for this booking page.")
        try:
            authorize_org_access(ctx, str(row["org_id"]))
        except HTTPException:
            raise HTTPException(403, "Not allowed to view this booking page.")
    # public and hidden are listable (hidden only by direct link / slug lookup)
    return dict(row)


def _clamp_window(from_time: datetime | None, to_time: datetime | None,
                  days: int) -> tuple[datetime, datetime]:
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
    return from_dt, to_dt


@router.get("/slots")
def slots(
    request: Request,
    event_type_id: str | None = None,
    org_slug: str | None = None,
    user_slug: str | None = None,
    event_slug: str | None = None,
    from_time: datetime | None = Query(default=None, alias="from"),
    to_time: datetime | None = Query(default=None, alias="to"),
    duration_minutes: int | None = None,
    days: int = Query(default=14, ge=1, le=MAX_DAYS_PARAM),
    capture_view: bool = Query(default=False, alias="capture"),
    ctx: AuthCtx | None = Depends(optional_user),
):
    """Public slot listing. `capture=1` opts in to a server-truth slot-view
    analytics write (per-IP rate limited); anonymous GETs are otherwise pure
    reads."""
    from_dt, to_dt = _clamp_window(from_time, to_time, days)

    s = get_read_session_factory()()
    try:
        et = _resolve_event_type(s, event_type_id=event_type_id, org_slug=org_slug,
                                 user_slug=user_slug, event_slug=event_slug, ctx=ctx)
        mode, participants, host, _team_id = _resolve_hosts(s, et, {})
        result = av.list_slots(
            s,
            event_type_id=str(et["id"]),
            host_user_id=host,
            participant_user_ids=participants,
            from_dt=from_dt,
            to_dt=to_dt,
            duration_minutes=duration_minutes,
            mode=mode if mode in ("collective", "round_robin") else "single",
        )
        result["event_type"] = {
            "id": str(et["id"]),
            "name": et["name"],
            "slug": et["slug"],
            "description": et["description"],
            "color": et["color"],
            "location_type": et["location_type"],
            "location_value": et["location_value"],
            "duration_options": av.effective_durations(et),
            "questions": et["questions"],
            "capacity": et["capacity"],
            "requires_approval": et["requires_approval"],
            "confirmation_message": et["confirmation_message"],
        }
        # funnel capture: opt-in only (capture=1), per-IP rate limited.
        # Analytics is a WRITE — always goes to the primary, never the replica.
        if capture_view:
            if limit_ip(request, "slot_view_capture", CAPTURE_LIMIT, CAPTURE_WINDOW_SECONDS):
                ws = get_session_factory()()
                try:
                    ws.execute(
                        analytics_events.insert().values(
                            org_id=et["org_id"], event_type="slot_view",
                            properties={"event_type_id": str(et["id"])},
                        )
                    )
                    ws.commit()
                except Exception:  # noqa: BLE001 — analytics never breaks reads
                    ws.rollback()
                finally:
                    ws.close()
        return result
    finally:
        s.close()
