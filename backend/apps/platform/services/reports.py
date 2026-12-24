"""Report generation: row builders per report_type + CSV/JSON writers.

Files land in settings.REPORTS_DIR (never web-served directly — downloads go
through the permission-checked API route). tasks.py's scheduled_reports_runner
consumes run_due_scheduled_reports.

Schedule handling: ``schedule_cron`` is parsed with croniter to compute the
real next_run_at (UTC). One-shot reports (empty or invalid cron) are terminal:
after they run once they carry last_run_at set with next_run_at NULL — the
"completed" state — and the sweep query excludes exactly that combination so
the beat task never re-selects them.
"""
from __future__ import annotations

import csv
import io
import json
import uuid
from pathlib import Path

from croniter import croniter
from django.conf import settings

from aether_shared.enums import REPORT_TYPES
from aether_shared.utils import utcnow


# --- row builders -------------------------------------------------------------


def _bookings_rows(org_id: str, filters: dict) -> list[dict]:
    from apps.scheduling.models import Booking

    qs = Booking.objects.filter(org_id=org_id).select_related("event_type", "host_user")
    if filters.get("status"):
        qs = qs.filter(status=filters["status"])
    if filters.get("from"):
        qs = qs.filter(starts_at__gte=filters["from"])
    if filters.get("to"):
        qs = qs.filter(starts_at__lte=filters["to"])
    return [
        {
            "id": str(b.id),
            "event_type": b.event_type.name,
            "host": b.host_user.email,
            "status": b.status,
            "starts_at": b.starts_at.isoformat(),
            "ends_at": b.ends_at.isoformat(),
            "attendee_name": b.attendee_name,
            "attendee_email": b.attendee_email,
            "duration_minutes": b.duration_minutes,
        }
        for b in qs.order_by("-starts_at")[:10000]
    ]


def _users_rows(org_id: str, filters: dict) -> list[dict]:
    from apps.orgs.models import Membership

    qs = Membership.objects.filter(org_id=org_id, status="active").select_related("user")
    return [
        {
            "membership_id": str(m.id),
            "email": m.user.email,
            "full_name": m.user.full_name,
            "role": m.role,
            "joined_at": m.joined_at.isoformat(),
            "email_verified": m.user.email_verified,
        }
        for m in qs.order_by("joined_at")
    ]


def _teams_rows(org_id: str, filters: dict) -> list[dict]:
    from apps.orgs.models import Team

    return [
        {
            "id": str(t.id),
            "name": t.name,
            "slug": t.slug,
            "status": t.status,
            "member_count": t.memberships.count(),
            "created_at": t.created_at.isoformat(),
        }
        for t in Team.objects.filter(org_id=org_id, deleted_at__isnull=True).order_by("name")
    ]


def _cancellations_rows(org_id: str, filters: dict) -> list[dict]:
    from apps.scheduling.models import Booking

    qs = Booking.objects.filter(org_id=org_id, status="cancelled").select_related("event_type", "host_user")
    if filters.get("from"):
        qs = qs.filter(cancelled_at__gte=filters["from"])
    if filters.get("to"):
        qs = qs.filter(cancelled_at__lte=filters["to"])
    return [
        {
            "id": str(b.id),
            "event_type": b.event_type.name,
            "host": b.host_user.email,
            "attendee_email": b.attendee_email,
            "cancelled_at": (b.cancelled_at or b.updated_at).isoformat(),
            "cancellation_reason": b.cancellation_reason,
        }
        for b in qs.order_by("-cancelled_at")[:10000]
    ]


def _payments_enabled() -> bool:
    """FeatureFlag row wins; declared system-settings default is the fallback."""
    from apps.platform.models import FeatureFlag

    flag = FeatureFlag.objects.filter(key="payments_enabled").first()
    if flag:
        return bool(flag.is_enabled_globally)
    from apps.platform.services.settings_service import get_setting

    return bool(get_setting("payments_enabled"))


def _revenue_rows(org_id: str, filters: dict) -> list[dict]:
    # payments module disabled → the report is still generated, with empty rows
    if not _payments_enabled():
        return []
    from apps.platform.models import PaymentRecord

    qs = PaymentRecord.objects.filter(org_id=org_id)
    if filters.get("status"):
        qs = qs.filter(status=filters["status"])
    return [
        {
            "id": str(p.id),
            "amount_cents": p.amount_cents,
            "currency": p.currency,
            "status": p.status,
            "provider": p.provider,
            "refunded_at": p.refunded_at.isoformat() if p.refunded_at else "",
            "created_at": p.created_at.isoformat(),
        }
        for p in qs.order_by("-created_at")
    ]


def build_rows(report_type: str, org_id: str, filters: dict | None = None) -> list[dict]:
    """Rows for a report_type. Unknown types raise ValueError."""
    filters = filters or {}
    builders = {
        "bookings": _bookings_rows,
        "users": _users_rows,
        "teams": _teams_rows,
        "cancellations": _cancellations_rows,
        "revenue": _revenue_rows,
    }
    if report_type not in builders:
        raise ValueError(f"unknown report_type: {report_type}")
    return builders[report_type](org_id, filters)


# --- writers ------------------------------------------------------------------


def _columns(rows: list[dict]) -> list[str]:
    cols: list[str] = []
    for row in rows:
        for key in row:
            if key not in cols:
                cols.append(key)
    return cols


def write_csv(rows: list[dict], filename: str) -> str:
    """Write rows as CSV into REPORTS_DIR. Returns the relative filename."""
    target = _safe_report_path(filename)
    with open(target, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=_columns(rows) or ["empty"])
        writer.writeheader()
        writer.writerows(rows)
    return target.name


def write_json(rows: list[dict], filename: str) -> str:
    target = _safe_report_path(filename)
    with open(target, "w", encoding="utf-8") as fh:
        json.dump(rows, fh, indent=2, default=str)
    return target.name


def _safe_report_path(filename: str) -> Path:
    """Reject path tricks: the resolved file must live inside REPORTS_DIR."""
    reports_dir = Path(settings.REPORTS_DIR).resolve()
    target = (reports_dir / Path(filename).name).resolve()
    if target.parent != reports_dir:
        raise ValueError("report path escapes REPORTS_DIR")
    return target


def stream_csv(rows: list[dict], filename: str):
    """Streaming HttpResponse for ad-hoc CSV export (no disk write)."""
    from django.http import StreamingHttpResponse

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=_columns(rows) or ["empty"])
    writer.writeheader()
    for row in rows:
        writer.writerow(row)

    def gen():
        buf.seek(0)
        while True:
            chunk = buf.read(8192)
            if not chunk:
                break
            yield chunk

    resp = StreamingHttpResponse(gen(), content_type="text/csv")
    resp["Content-Disposition"] = f'attachment; filename="{Path(filename).name}"'
    return resp


# --- one-shot generation --------------------------------------------------------


def generate_report(*, report_type: str, org, user, fmt: str = "csv", filters: dict | None = None) -> "GeneratedReport":  # noqa: F821
    """Build rows, write the file into REPORTS_DIR, create the download-center row."""
    from apps.platform.models import GeneratedReport

    if report_type not in REPORT_TYPES:
        raise ValueError(f"unknown report_type: {report_type}")
    fmt = "json" if fmt == "json" else "csv"
    rows = build_rows(report_type, str(org.id), filters)
    stamp = utcnow().strftime("%Y%m%dT%H%M%S")
    filename = f"{report_type}-{org.slug}-{stamp}-{uuid.uuid4().hex[:8]}.{fmt}"
    if fmt == "json":
        rel_path = write_json(rows, filename)
    else:
        rel_path = write_csv(rows, filename)
    return GeneratedReport.objects.create(
        org=org,
        user=user,
        report_type=report_type,
        format=fmt,
        filters=filters or {},
        output_path=rel_path,
        row_count=len(rows),
    )


# --- scheduled runner (celery beat) ---------------------------------------------


def _next_run_from_cron(schedule_cron: str, base):
    """UTC next fire time computed by croniter (datetime output), or None when
    the cron string is missing/invalid (a one-shot or broken schedule has no
    next run)."""
    from datetime import datetime

    cron = (schedule_cron or "").strip()
    if not cron:
        return None
    try:
        return croniter(cron, base).get_next(datetime)
    except (ValueError, KeyError):
        return None


def run_due_scheduled_reports() -> int:
    """Generate reports for schedules whose next_run_at is due, or which have
    never run (next_run_at unset).

    After a run, the schedule is updated with croniter-derived next_run_at for
    valid cron strings. One-shot reports (no cron) and schedules with an
    invalid cron become "completed": last_run_at set, next_run_at NULL — and
    the sweep query excludes that state, so completed one-shots are never
    re-selected."""
    from apps.platform.models import ScheduledReport

    now = utcnow()
    due = list(ScheduledReport.objects.filter(next_run_at__lte=now)[:50])
    # never-run schedules only — last_run_at set + next_run_at NULL = completed
    due += list(ScheduledReport.objects.filter(next_run_at__isnull=True, last_run_at__isnull=True)[:50])
    count = 0
    for sched in due:
        try:
            generate_report(
                report_type=sched.report_type,
                org=sched.org,
                user=sched.user,
                fmt=sched.format,
                filters=sched.filters,
            )
            sched.last_run_at = now
            sched.next_run_at = _next_run_from_cron(sched.schedule_cron, now)
            sched.save(update_fields=["last_run_at", "next_run_at"])
            count += 1
        except Exception:  # noqa: BLE001 — one bad schedule must not block the rest
            continue
    return count
