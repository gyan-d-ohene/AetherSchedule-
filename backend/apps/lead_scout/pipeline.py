"""The Hunter pipeline — one run of the full discovery loop.

    search (OSS adapter chain) -> harvest (dedupe -> CC_Lead) -> qualify (score)
    -> handoff (hot leads go to the close orchestration queue)

Stage isolation: each stage is wrapped; a failure is recorded in the run's
stage log and the pipeline proceeds to the next stage with whatever it has —
e.g. a dead Firecrawl key means tavily/deepr/ollama still deliver candidates,
and a discovery outage still lets signal-intake qualify inbound leads.
"""
from __future__ import annotations

import logging
import time

from aether_shared.utils import utcnow

from apps.customer_close.services.orchestrator import orchestrate_lead
from apps.lead_scout.models import ScoutRun, ScoutSource
from apps.lead_scout.services import discovery
from apps.lead_scout.services.harvest import qualify, upsert_candidate

log = logging.getLogger("aether.scout.pipeline")

HANDOFF_SCORE = 70  # leads scoring at/above this go straight to the closer


def run_source(source: ScoutSource | None, *, query: str = "", limit: int = 10,
               trigger: str = "manual", handoff: bool = True) -> ScoutRun:
    """Execute one scout run. Returns the persisted ScoutRun."""
    run = ScoutRun.objects.create(
        source=source, trigger=trigger,
        query=query or (source.query if source else ""),
    )
    try:
        _pipeline(run, source, query or (source.query if source else ""),
                  limit=limit or (source.limit if source else 10), handoff=handoff)
        run.status = "done"
    except Exception as exc:  # noqa: BLE001 — the run record must always exist
        run.status = "failed"
        run.error = f"{type(exc).__name__}: {exc}"[:1000]
        log.exception("scout run failed")
    run.finished_at = utcnow()
    run.save()
    if source:
        source.last_run_at = utcnow()
        source.total_leads_found += run.leads_created
        source.save(update_fields=["last_run_at", "total_leads_found", "updated_at"])
    return run


def _pipeline(run: ScoutRun, source: ScoutSource | None, query: str, *, limit: int,
              handoff: bool) -> None:
    if not query:
        run.log_stage("search", "skipped", "empty query")
        return

    # ---- stage 1: search ------------------------------------------------------
    started = time.monotonic()
    kind = source.kind if source and source.kind != "manual" else None
    candidates, adapter, degraded = discovery.discover(
        query, limit=limit, kind=kind,
        chain=None if kind else None,
    )
    for d in degraded:
        run.log_stage("search", "degraded", d)
    run.candidates_found = len(candidates)
    run.log_stage("search", "done" if candidates else "empty",
                  f"adapter={adapter}", adapter=adapter,
                  ms=int((time.monotonic() - started) * 1000))
    if not candidates:
        return

    # ---- stage 2: harvest -------------------------------------------------------
    icp = source.icp_keywords if source else []
    created_ids = []
    started = time.monotonic()
    for cand in candidates:
        try:
            lead, created = upsert_candidate(cand, run)
            if created:
                created_ids.append(str(lead.id))
            if icp:
                cand["icp_keywords"] = icp
        except Exception as exc:  # noqa: BLE001 — one bad candidate never kills the run
            run.log_stage("harvest", "degraded", f"{cand.get('company')}: {exc}")
    run.save(update_fields=["candidates_found", "leads_created", "leads_updated",
                            "stage_log", "updated_at"])
    run.log_stage("harvest", "done", f"created={len(created_ids)}",
                  ms=int((time.monotonic() - started) * 1000))

    # ---- stage 3: qualify ---------------------------------------------------------
    started = time.monotonic()
    qualified_ids = []
    for cand in candidates:
        try:
            lead, _ = upsert_candidate(cand) if cand.get("domain") or cand.get("company") \
                else (None, False)
            if lead is None:
                continue
            score, _reasons = qualify(lead, icp_keywords=icp)
            if score >= HANDOFF_SCORE:
                qualified_ids.append(str(lead.id))
        except Exception as exc:  # noqa: BLE001
            run.log_stage("qualify", "degraded", str(exc))
    run.qualified = len(qualified_ids)
    run.save(update_fields=["qualified", "stage_log", "updated_at"])
    run.log_stage("qualify", "done", f"qualified={len(qualified_ids)}",
                  ms=int((time.monotonic() - started) * 1000))

    # ---- stage 4: handoff ----------------------------------------------------------
    if handoff and qualified_ids:
        for lead_id in qualified_ids[:5]:  # bounded: a huge hit-list queues politely
            try:
                orchestrate_lead(lead_id, skip_research=False, actor_id="scout-handoff")
                run.log_stage("handoff", "done", f"lead={lead_id}")
            except Exception as exc:  # noqa: BLE001 — close pipeline down ≠ scout failure
                run.log_stage("handoff", "degraded", f"{lead_id}: {exc}")
        run.save(update_fields=["stage_log", "updated_at"])
