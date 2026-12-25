"""Lead Scout Celery tasks + scheduled sweeps."""
from __future__ import annotations

import logging

from celery import shared_task

from aether_shared.utils import utcnow

log = logging.getLogger("aether.scout.tasks")


@shared_task(name="lead_scout.run_source", bind=True, max_retries=2, default_retry_delay=60)
def run_source_task(self, source_id: str, *, limit: int | None = None) -> dict:
    """Run one configured source (scheduled or manual queue)."""
    from apps.lead_scout.models import ScoutSource
    from apps.lead_scout.pipeline import run_source

    source = ScoutSource.objects.filter(id=source_id, enabled=True).first()
    if source is None:
        return {"ok": False, "error": "source missing or disabled"}
    run = run_source(source, trigger="scheduled",
                     limit=limit or source.limit, handoff=True)
    return {"ok": run.status == "done", "run_id": str(run.id), "status": run.status,
            "candidates": run.candidates_found, "created": run.leads_created,
            "qualified": run.qualified, "degraded": [
                s["detail"] for s in run.stage_log if s.get("status") == "degraded"]}


@shared_task(name="lead_scout.sweep", bind=True, max_retries=1)
def sweep_task(self) -> dict:
    """Beat sweep: run every enabled source whose cadence elapsed."""
    from datetime import timedelta

    from apps.lead_scout.models import ScoutSource

    now = utcnow()
    triggered = []
    for source in ScoutSource.objects.filter(enabled=True):
        due = (source.last_run_at is None
               or now - source.last_run_at >= timedelta(minutes=source.cadence_minutes))
        if due:
            run_source_task.delay(str(source.id))
            triggered.append(str(source.id))
    if triggered:
        log.info("scout sweep triggered %d sources", len(triggered))
    return {"ok": True, "triggered": triggered}


@shared_task(name="lead_scout.signal_intake", bind=True, max_retries=1)
def signal_intake_task(self, payload: dict) -> dict:
    """Async intake for webhooks/forms hitting the scout."""
    from apps.lead_scout.services.signals import ingest_signal

    return ingest_signal(payload)
