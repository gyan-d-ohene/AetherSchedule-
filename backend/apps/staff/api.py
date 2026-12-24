"""staff.api — the Staff Workspace API (4.1; directive §13).

Endpoints (all org-scoped, anti-enumeration 404 for non-members):
  GET/POST   /api/v1/staff/<org_slug>/shifts           shift schedule (POST: staff.manage)
  DELETE     /api/v1/staff/<org_slug>/shifts/<id>      remove a shift (staff.manage or own)
  GET/POST   /api/v1/staff/<org_slug>/leave            leave requests (GET: own, org-wide with staff.view)
  POST       /api/v1/staff/<org_slug>/leave/<id>/<action>   approve | reject | cancel
  GET/POST   /api/v1/staff/<org_slug>/tasks            task assignments (POST: staff.manage)
  PATCH      /api/v1/staff/<org_slug>/tasks/<id>       status by assignee; full edit with staff.manage
  GET/POST   /api/v1/staff/<org_slug>/handover-notes   shift handover notes

Authorization model:
  * every view resolves the org and 404s non-members (never 403 — existence
    of an organization is not leaked);
  * ``staff.view``  → org-wide reads (shifts of everyone, all tasks, notes);
  * ``staff.manage``→ create shifts, create/assign tasks, approve/reject leave;
  * plain members   → see and manage THEIR OWN shifts/leave/tasks and post
    handover notes; they can update the status of tasks assigned to them.

Leave approval is integrated with the availability engine: it writes
BlockedDate rows (the same model the dashboard's out-of-office uses), so the
FastAPI slot generator stops offering those days immediately. The created ids
are recorded on the request; a later rejection or cancellation deletes exactly
those rows."""
from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.db import transaction
from django.http import HttpResponse

from aether_shared.utils import utcnow
from core.api import ApiError, api_route, paginate
from core.audit import audit

from apps.staff.models import HandoverNote, LeaveRequest, Shift, StaffTask

LEAVE_KINDS = {k for k, _ in LeaveRequest.KINDS}
LEAVE_STATUSES = set(LeaveRequest.STATUSES)
TASK_STATUSES = set(StaffTask.STATUSES)
TASK_PRIORITIES = set(StaffTask.PRIORITIES)


# --------------------------------------------------------------------------------------
# local helpers (same anti-enumeration pattern as apps.scheduling.api)
# --------------------------------------------------------------------------------------


def _no_content() -> HttpResponse:
    return HttpResponse(status=204)


def _actor(request):
    from apps.accounts.models import User

    return User.objects.filter(id=request.auth.user_id).first()


def _is_admin(request) -> bool:
    return bool(request.auth and request.auth.is_platform_admin)


def _membership(request, org):
    from apps.orgs.models import Membership

    return Membership.objects.filter(org=org, user_id=request.auth.user_id, status="active").first()


def _org_for(request, org_slug):
    """Resolve the org from the URL and 404 non-members (anti-enumeration).
    Returns (org, membership-or-None)."""
    from apps.orgs.models import Organization

    org = Organization.objects.filter(slug=org_slug, status__in=("active", "suspended")).first()
    if not org:
        raise ApiError(404, "not_found", "Organization not found.")
    if _is_admin(request):
        return org, None
    m = _membership(request, org)
    if not m:
        raise ApiError(404, "not_found", "Organization not found.")
    return org, m


def _can_view_all(request, org, m) -> bool:
    """staff.view — org-wide reads. Platform admins pass."""
    if _is_admin(request):
        return True
    from core.permissions import has_permission

    return has_permission(m.role, str(org.id), "staff.view")


def _can_manage(request, org, m) -> bool:
    """staff.manage — shifts, task assignment, leave decisions."""
    if _is_admin(request):
        return True
    from core.permissions import has_permission

    return has_permission(m.role, str(org.id), "staff.manage")


def _parse_date(value: str, field: str):
    try:
        return datetime.strptime(str(value), "%Y-%m-%d").date()
    except (ValueError, TypeError):
        raise ApiError(400, "invalid_field", f"Field '{field}' must be a YYYY-MM-DD date.") from None


def _parse_dt(value: str, field: str):
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        raise ApiError(400, "invalid_field", f"Field '{field}' must be an ISO-8601 datetime.") from None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=utcnow().tzinfo)
    return dt


def _member_or_email(org, user_id):
    """Resolve a target member for assignment; must be an active member of the org."""
    from apps.orgs.models import Membership

    m = Membership.objects.filter(org=org, user_id=user_id, status="active").select_related("user").first()
    if not m:
        raise ApiError(400, "invalid_member", "Target must be an active member of this organization.")
    return m.user


def _leave_blocked_dates_added(req: LeaveRequest, org) -> list[int]:
    """Write BlockedDate rows for an approved leave request (org-timezone full
    days) and return their ids."""
    from apps.scheduling.models import BlockedDate

    tz = ZoneInfo(org.default_timezone or "UTC")
    ids: list[int] = []
    day = req.start_date
    while day <= req.end_date:
        start_local = datetime.combine(day, time.min, tzinfo=tz)
        end_local = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz)
        block = BlockedDate.objects.create(
            user=req.user,
            start_at=start_local,
            end_at=end_local,
            reason=f"staff leave ({req.kind})",
        )
        ids.append(block.id)
        day += timedelta(days=1)
    return ids


# --------------------------------------------------------------------------------------
# serializers
# --------------------------------------------------------------------------------------


def _user_brief(u) -> dict:
    if not u:
        return {"id": None, "name": "", "email": ""}
    return {"id": str(u.id), "name": u.full_name or u.email, "email": u.email}


def _shift_dict(s: Shift) -> dict:
    return {
        "id": str(s.id),
        "user": _user_brief(s.user),
        "starts_at": s.starts_at.isoformat(),
        "ends_at": s.ends_at.isoformat(),
        "note": s.note,
        "created_at": s.created_at.isoformat(),
    }


def _leave_dict(r: LeaveRequest) -> dict:
    return {
        "id": str(r.id),
        "user": _user_brief(r.user),
        "kind": r.kind,
        "start_date": r.start_date.isoformat(),
        "end_date": r.end_date.isoformat(),
        "status": r.status,
        "reason": r.reason,
        "reviewer": _user_brief(r.reviewer),
        "reviewed_at": r.reviewed_at.isoformat() if r.reviewed_at else None,
        "review_note": r.review_note,
        "created_at": r.created_at.isoformat(),
    }


def _task_dict(t: StaffTask) -> dict:
    return {
        "id": str(t.id),
        "title": t.title,
        "description": t.description,
        "assigned_to": _user_brief(t.assigned_to),
        "booking_id": str(t.booking_id) if t.booking_id else None,
        "priority": t.priority,
        "status": t.status,
        "due_at": t.due_at.isoformat() if t.due_at else None,
        "completed_at": t.completed_at.isoformat() if t.completed_at else None,
        "created_at": t.created_at.isoformat(),
    }


def _note_dict(n: HandoverNote) -> dict:
    return {
        "id": str(n.id),
        "author": _user_brief(n.author),
        "shift_id": str(n.shift_id) if n.shift_id else None,
        "body": n.body,
        "created_at": n.created_at.isoformat(),
    }


# --------------------------------------------------------------------------------------
# shifts
# --------------------------------------------------------------------------------------


@api_route(methods=("GET", "POST"), auth="user", rate="120/60")
def shifts_collection(request, org_slug):
    org, m = _org_for(request, org_slug)
    if request.method == "GET":
        qs = Shift.objects.filter(org=org).select_related("user")
        if not _can_view_all(request, org, m):
            qs = qs.filter(user_id=request.auth.user_id)
        user_id = request.GET.get("user_id")
        if user_id and _can_view_all(request, org, m):
            qs = qs.filter(user_id=user_id)
        start = request.GET.get("start")
        if start:
            qs = qs.filter(ends_at__gt=_parse_dt(start, "start"))
        end = request.GET.get("end")
        if end:
            qs = qs.filter(starts_at__lt=_parse_dt(end, "end"))
        return paginate(request, qs.order_by("starts_at"), _shift_dict)

    # POST — creating shifts is a manager action (staff.manage)
    if not _can_manage(request, org, m):
        raise ApiError(403, "forbidden", "Missing permission: staff.manage")
    body = request.json
    target_id = body.get("user_id") or request.auth.user_id
    user = _member_or_email(org, target_id)
    starts_at = _parse_dt(body.get("starts_at"), "starts_at")
    ends_at = _parse_dt(body.get("ends_at"), "ends_at")
    if ends_at <= starts_at:
        raise ApiError(400, "invalid_field", "Field 'ends_at' must be after 'starts_at'.")
    shift = Shift.objects.create(
        org=org, user=user, starts_at=starts_at, ends_at=ends_at,
        note=(body.get("note") or "")[:300], created_by=_actor(request),
    )
    audit("staff.shift_created", actor_id=request.auth.user_id, org_id=str(org.id),
          target_type="shift", target_id=str(shift.id),
          metadata={"target_user": user.email}, request=request)
    return {"shift": _shift_dict(shift)}, 201


@api_route(methods=("DELETE",), auth="user", rate="60/60")
def shift_detail(request, org_slug, shift_id):
    org, m = _org_for(request, org_slug)
    shift = Shift.objects.filter(org=org, id=shift_id).select_related("user").first()
    if not shift:
        raise ApiError(404, "not_found", "Shift not found.")
    if not _can_manage(request, org, m) and str(shift.user_id) != request.auth.user_id:
        raise ApiError(403, "forbidden", "Missing permission: staff.manage")
    shift.delete()
    audit("staff.shift_deleted", actor_id=request.auth.user_id, org_id=str(org.id),
          target_type="shift", target_id=str(shift_id), request=request)
    return _no_content()


# --------------------------------------------------------------------------------------
# leave requests
# --------------------------------------------------------------------------------------


@api_route(methods=("GET", "POST"), auth="user", rate="60/60")
def leave_collection(request, org_slug):
    org, m = _org_for(request, org_slug)
    if request.method == "GET":
        qs = LeaveRequest.objects.filter(org=org).select_related("user", "reviewer")
        if not _can_view_all(request, org, m):
            qs = qs.filter(user_id=request.auth.user_id)
        status = request.GET.get("status")
        if status:
            if status not in LEAVE_STATUSES:
                raise ApiError(400, "invalid_field", "Field 'status' is not a valid leave status.")
            qs = qs.filter(status=status)
        return paginate(request, qs, _leave_dict)

    # POST — any member requests leave for THEMSELVES
    body = request.json
    kind = body.get("kind") or "vacation"
    if kind not in LEAVE_KINDS:
        raise ApiError(400, "invalid_field", f"Field 'kind' must be one of: {', '.join(sorted(LEAVE_KINDS))}.")
    start_date = _parse_date(body.get("start_date"), "start_date")
    end_date = _parse_date(body.get("end_date"), "end_date")
    if end_date < start_date:
        raise ApiError(400, "invalid_field", "Field 'end_date' must be on or after 'start_date'.")
    overlapping = LeaveRequest.objects.filter(
        org=org, user_id=request.auth.user_id, status__in=("pending", "approved"),
        start_date__lte=end_date, end_date__gte=start_date,
    ).exists()
    if overlapping:
        raise ApiError(409, "leave_overlap", "You already have a pending or approved leave overlapping this range.")
    req = LeaveRequest.objects.create(
        org=org, user_id=request.auth.user_id, kind=kind,
        start_date=start_date, end_date=end_date,
        reason=(body.get("reason") or "")[:500],
    )
    audit("staff.leave_requested", actor_id=request.auth.user_id, org_id=str(org.id),
          target_type="leave_request", target_id=str(req.id),
          metadata={"kind": kind, "start_date": start_date.isoformat(), "end_date": end_date.isoformat()},
          request=request)
    return {"leave_request": _leave_dict(req)}, 201


@api_route(methods=("POST",), auth="user", rate="60/60")
def leave_action(request, org_slug, leave_id, action):
    org, m = _org_for(request, org_slug)
    req = LeaveRequest.objects.filter(org=org, id=leave_id).select_related("user").first()
    if not req:
        raise ApiError(404, "not_found", "Leave request not found.")

    is_own = str(req.user_id) == request.auth.user_id
    if action in ("approve", "reject"):
        if not _can_manage(request, org, m):
            raise ApiError(403, "forbidden", "Missing permission: staff.manage")
        if req.status != "pending":
            raise ApiError(409, "leave_not_pending", "Only pending leave requests can be decided.")
        req.status = "approved" if action == "approve" else "rejected"
        req.reviewer_id = request.auth.user_id
        req.reviewed_at = utcnow()
        req.review_note = (request.json.get("review_note") or "")[:500]
        if action == "approve":
            # Integration point: approval writes real availability blocks.
            req.blocked_date_ids = _leave_blocked_dates_added(req, org)
            audit("staff.leave_approved", actor_id=request.auth.user_id, org_id=str(org.id),
                  target_type="leave_request", target_id=str(req.id),
                  metadata={"blocked_dates_created": len(req.blocked_date_ids)}, request=request)
        else:
            audit("staff.leave_rejected", actor_id=request.auth.user_id, org_id=str(org.id),
                  target_type="leave_request", target_id=str(req.id), request=request)
        req.save(update_fields=["status", "reviewer", "reviewed_at", "review_note", "blocked_date_ids", "updated_at"])
        return {"leave_request": _leave_dict(req)}

    if action == "cancel":
        if not is_own:
            raise ApiError(403, "forbidden", "Only the requester can cancel their leave.")
        if req.status not in ("pending", "approved"):
            raise ApiError(409, "leave_not_cancellable", "Only pending or approved leave can be cancelled.")
        from apps.scheduling.models import BlockedDate

        if req.blocked_date_ids:
            BlockedDate.objects.filter(id__in=req.blocked_date_ids, user_id=req.user_id).delete()
        req.status = "cancelled"
        req.blocked_date_ids = []
        req.save(update_fields=["status", "blocked_date_ids", "updated_at"])
        audit("staff.leave_cancelled", actor_id=request.auth.user_id, org_id=str(org.id),
              target_type="leave_request", target_id=str(req.id), request=request)
        return {"leave_request": _leave_dict(req)}

    raise ApiError(400, "invalid_action", "Action must be approve, reject or cancel.")


# --------------------------------------------------------------------------------------
# tasks
# --------------------------------------------------------------------------------------


@api_route(methods=("GET", "POST"), auth="user", rate="120/60")
def tasks_collection(request, org_slug):
    org, m = _org_for(request, org_slug)
    if request.method == "GET":
        qs = StaffTask.objects.filter(org=org).select_related("assigned_to", "booking")
        if not _can_view_all(request, org, m):
            qs = qs.filter(assigned_to_id=request.auth.user_id)
        status = request.GET.get("status")
        if status:
            if status not in TASK_STATUSES:
                raise ApiError(400, "invalid_field", "Field 'status' is not a valid task status.")
            qs = qs.filter(status=status)
        mine = request.GET.get("mine") == "1"
        if mine:
            qs = qs.filter(assigned_to_id=request.auth.user_id)
        return paginate(request, qs, _task_dict)

    # POST — assigning tasks is a manager action
    if not _can_manage(request, org, m):
        raise ApiError(403, "forbidden", "Missing permission: staff.manage")
    body = request.json
    title = (body.get("title") or "").strip()
    if not title:
        raise ApiError(400, "missing_field", "Field 'title' is required.")
    priority = body.get("priority") or "normal"
    if priority not in TASK_PRIORITIES:
        raise ApiError(400, "invalid_field", f"Field 'priority' must be one of: {', '.join(TASK_PRIORITIES)}.")
    assigned_to = None
    if body.get("assigned_to"):
        assigned_to = _member_or_email(org, body["assigned_to"])
    booking = None
    if body.get("booking_id"):
        from apps.scheduling.models import Booking

        booking = Booking.objects.filter(org=org, id=body["booking_id"]).first()
        if not booking:
            raise ApiError(400, "invalid_field", "Field 'booking_id' does not reference a booking in this organization.")
    due_at = _parse_dt(body["due_at"], "due_at") if body.get("due_at") else None
    task = StaffTask.objects.create(
        org=org, title=title[:200], description=body.get("description") or "",
        assigned_to=assigned_to, created_by=_actor(request), booking=booking,
        priority=priority, due_at=due_at,
    )
    audit("staff.task_created", actor_id=request.auth.user_id, org_id=str(org.id),
          target_type="staff_task", target_id=str(task.id), request=request)
    return {"task": _task_dict(task)}, 201


@api_route(methods=("PATCH",), auth="user", rate="120/60")
def task_detail(request, org_slug, task_id):
    org, m = _org_for(request, org_slug)
    task = StaffTask.objects.filter(org=org, id=task_id).select_related("assigned_to").first()
    if not task:
        raise ApiError(404, "not_found", "Task not found.")
    body = request.json
    can_manage = _can_manage(request, org, m)
    is_assignee = task.assigned_to_id == request.auth.user_id
    if not can_manage and not is_assignee:
        raise ApiError(403, "forbidden", "You can only update tasks assigned to you.")

    changed = []
    if can_manage:
        if "title" in body:
            title = (body["title"] or "").strip()
            if not title:
                raise ApiError(400, "invalid_field", "Field 'title' cannot be empty.")
            task.title = title[:200]
            changed.append("title")
        if "description" in body:
            task.description = body["description"] or ""
            changed.append("description")
        if "assigned_to" in body:
            task.assigned_to = _member_or_email(org, body["assigned_to"]) if body["assigned_to"] else None
            changed.append("assigned_to")
        if "priority" in body:
            if body["priority"] not in TASK_PRIORITIES:
                raise ApiError(400, "invalid_field", f"Field 'priority' must be one of: {', '.join(TASK_PRIORITIES)}.")
            task.priority = body["priority"]
            changed.append("priority")
        if "due_at" in body:
            task.due_at = _parse_dt(body["due_at"], "due_at") if body["due_at"] else None
            changed.append("due_at")
    elif set(body.keys()) - {"status"}:
        raise ApiError(403, "forbidden", "Assignees can only update the task status.")

    if "status" in body:
        status = body["status"]
        if status not in TASK_STATUSES:
            raise ApiError(400, "invalid_field", f"Field 'status' must be one of: {', '.join(TASK_STATUSES)}.")
        if task.status != status:
            task.status = status
            changed.append("status")
            task.completed_at = utcnow() if status == "done" else None

    if changed:
        task.save(update_fields=list(dict.fromkeys(changed + ["updated_at"])))
        audit("staff.task_updated", actor_id=request.auth.user_id, org_id=str(org.id),
              target_type="staff_task", target_id=str(task.id),
              metadata={"changed": changed}, request=request)
    return {"task": _task_dict(task)}


# --------------------------------------------------------------------------------------
# handover notes
# --------------------------------------------------------------------------------------


@api_route(methods=("GET", "POST"), auth="user", rate="60/60")
def handover_collection(request, org_slug):
    org, m = _org_for(request, org_slug)
    if request.method == "GET":
        qs = HandoverNote.objects.filter(org=org).select_related("author", "shift")
        if not _can_view_all(request, org, m):
            qs = qs.filter(author_id=request.auth.user_id)
        return paginate(request, qs, _note_dict)

    body = request.json
    text = (body.get("body") or "").strip()
    if not text:
        raise ApiError(400, "missing_field", "Field 'body' is required.")
    shift = None
    if body.get("shift_id"):
        shift = Shift.objects.filter(org=org, id=body["shift_id"]).first()
        if not shift:
            raise ApiError(400, "invalid_field", "Field 'shift_id' does not reference a shift in this organization.")
    note = HandoverNote.objects.create(org=org, author_id=request.auth.user_id, shift=shift, body=text)
    audit("staff.handover_posted", actor_id=request.auth.user_id, org_id=str(org.id),
          target_type="handover_note", target_id=str(note.id), request=request)
    return {"note": _note_dict(note)}, 201
