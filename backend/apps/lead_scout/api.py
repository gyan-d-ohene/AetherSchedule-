"""Lead Scout REST surface (/api/v1/scout/*) — PLATFORM ADMIN ONLY.

Every route is staff=True (IsPlatformAdmin). Responses use the platform
envelope; all pipeline mutations are audited via core.audit.

  GET    /api/v1/scout/status                    — engine + adapter availability
  GET/POST /api/v1/scout/sources                 — list / create discovery sources
  PATCH/DELETE /api/v1/scout/sources/<id>        — update / delete one source
  POST   /api/v1/scout/sources/<id>/run          — run one source now
  POST   /api/v1/scout/runs                      — ad-hoc run {query, limit}
  GET    /api/v1/scout/runs                      — run history
  GET    /api/v1/scout/signals                   — inbound signal log
  POST   /api/v1/scout/signals                   — manual signal intake
"""
from __future__ import annotations

from django.http import JsonResponse

from core.api import ApiError, api_route
from core.audit import audit

from apps.lead_scout.models import ScoutRun, ScoutSignal, ScoutSource
from apps.lead_scout.pipeline import run_source
from apps.lead_scout.services import discovery
from apps.lead_scout.services.signals import ingest_signal


def _serialize_source(src: ScoutSource) -> dict:
    return {"id": str(src.id), "name": src.name, "kind": src.kind, "query": src.query,
            "enabled": src.enabled, "cadence_minutes": src.cadence_minutes,
            "limit": src.limit, "icp_keywords": src.icp_keywords,
            "config": src.config, "last_run_at": src.last_run_at.isoformat() if src.last_run_at else None,
            "total_leads_found": src.total_leads_found,
            "created_at": src.created_at.isoformat()}


def _serialize_run(run: ScoutRun) -> dict:
    return {"id": str(run.id), "source": str(run.source_id) if run.source_id else None,
            "trigger": run.trigger, "status": run.status, "query": run.query,
            "candidates_found": run.candidates_found, "leads_created": run.leads_created,
            "leads_updated": run.leads_updated, "qualified": run.qualified,
            "stage_log": run.stage_log, "error": run.error,
            "started_at": run.started_at.isoformat(),
            "finished_at": run.finished_at.isoformat() if run.finished_at else None}


def _serialize_signal(sig: ScoutSignal) -> dict:
    return {"id": str(sig.id), "kind": sig.kind, "source": sig.source,
            "company": sig.company, "contact_name": sig.contact_name,
            "contact_email": sig.contact_email, "domain": sig.domain,
            "status": sig.status, "lead": str(sig.lead_id) if sig.lead_id else None,
            "note": sig.note, "created_at": sig.created_at.isoformat()}


# ------------------------------------------------------------------ status

@api_route(methods=("GET",), auth="user", staff=True, rate="120/60")
def scout_status(request):
    from core.local_ai import model_inventory

    return JsonResponse({
        "adapters": {name: {"label": label, "probe": _probe(name)}
                     for name, (_fn, label) in discovery.ADAPTERS.items()},
        "models": model_inventory(),
        "open_handoff_score": 70,
    })


def _probe(name: str) -> str:
    """Cheap availability probe per adapter (no network calls beyond keys)."""
    from django.conf import settings

    if name == "tavily":
        return "configured" if getattr(settings, "TAVILY_API_KEY", "") else "no TAVILY_API_KEY"
    if name in ("firecrawl", "crawl"):
        return "configured" if getattr(settings, "FIRECRAWL_API_KEY", "") else "no FIRECRAWL_API_KEY"
    if name == "deeprsearch":
        try:
            import opendeepsearch  # noqa: F401

            return "package installed"
        except ImportError:
            return "package absent — local multi-step fallback"
    if name == "social":
        return "optional packages absent — conservative fallback"
    return "always available"


# ------------------------------------------------------------------ sources

@api_route(methods=("GET",), auth="user", staff=True, rate="120/60")
def sources_list(request):
    items = [_serialize_source(s) for s in ScoutSource.objects.all()[:200]]
    return JsonResponse({"items": items, "total": len(items)})


@api_route(methods=("POST",), auth="user", staff=True, rate="30/300")
def sources_create(request):
    body = request.json or {}
    name = (body.get("name") or "").strip()
    query = (body.get("query") or "").strip()
    if not name or not query:
        raise ApiError(400, "missing_fields", "Fields 'name' and 'query' are required.")
    kind = body.get("kind") or "tavily"
    if kind not in {"tavily", "firecrawl", "deeprsearch", "social", "manual"}:
        raise ApiError(400, "bad_kind", "Unknown source kind.")
    src = ScoutSource.objects.create(
        name=name[:120], kind=kind, query=query[:400],
        cadence_minutes=max(15, int(body.get("cadence_minutes", 3600) or 3600)),
        limit=max(1, min(50, int(body.get("limit", 10) or 10))),
        icp_keywords=[str(k)[:60] for k in (body.get("icp_keywords") or [])][:20],
        config=body.get("config") or {},
    )
    audit("scout.source_created", actor_id=str(request.auth.user_id),
          target_type="scout_source", target_id=str(src.id),
          metadata={"kind": kind}, request=request)
    return JsonResponse(_serialize_source(src), status=201)


@api_route(methods=("PATCH", "DELETE"), auth="user", staff=True, rate="60/60")
def source_detail(request, source_id):
    src = ScoutSource.objects.filter(id=source_id).first()
    if src is None:
        raise ApiError(404, "not_found", "Source not found.")
    if request.method == "DELETE":
        audit("scout.source_deleted", actor_id=str(request.auth.user_id),
              target_type="scout_source", target_id=str(src.id), request=request)
        src.delete()
        return JsonResponse({"ok": True})
    body = request.json or {}
    for field in ("name", "query", "kind", "config"):
        if field in body:
            setattr(src, field, body[field])
    for field in ("enabled",):
        if field in body:
            setattr(src, field, bool(body[field]))
    for field in ("cadence_minutes", "limit"):
        if field in body:
            setattr(src, field, max(15 if field == "cadence_minutes" else 1,
                                    int(body[field] or (3600 if field == "cadence_minutes" else 10))))
    if "icp_keywords" in body:
        src.icp_keywords = [str(k)[:60] for k in (body.get("icp_keywords") or [])][:20]
    src.save()
    audit("scout.source_updated", actor_id=str(request.auth.user_id),
          target_type="scout_source", target_id=str(src.id), request=request)
    return JsonResponse(_serialize_source(src))


@api_route(methods=("POST",), auth="user", staff=True, rate="20/300")
def source_run(request, source_id):
    src = ScoutSource.objects.filter(id=source_id, enabled=True).first()
    if src is None:
        raise ApiError(404, "not_found", "Source not found or disabled.")
    run = run_source(src, trigger="manual", handoff=bool((request.json or {}).get("handoff", True)))
    audit("scout.source_run", actor_id=str(request.auth.user_id),
          target_type="scout_run", target_id=str(run.id),
          metadata={"source": src.name, "candidates": run.candidates_found}, request=request)
    return JsonResponse(_serialize_run(run), status=201)


# ------------------------------------------------------------------ runs (ad-hoc + history)

@api_route(methods=("POST",), auth="user", staff=True, rate="20/300")
def runs_create(request):
    body = request.json or {}
    query = (body.get("query") or "").strip()
    if not query:
        raise ApiError(400, "missing_query", "Field 'query' is required.")
    run = run_source(None, query=query, limit=max(1, min(50, int(body.get("limit", 10) or 10))),
                     trigger="manual", handoff=bool(body.get("handoff", False)))
    audit("scout.adhoc_run", actor_id=str(request.auth.user_id),
          target_type="scout_run", target_id=str(run.id),
          metadata={"candidates": run.candidates_found}, request=request)
    return JsonResponse(_serialize_run(run), status=201)


@api_route(methods=("GET",), auth="user", staff=True, rate="120/60")
def runs_list(request):
    items = [_serialize_run(r) for r in ScoutRun.objects.all()[:100]]
    return JsonResponse({"items": items, "total": len(items)})


# ------------------------------------------------------------------ signals

@api_route(methods=("GET",), auth="user", staff=True, rate="120/60")
def signals_list(request):
    items = [_serialize_signal(s) for s in ScoutSignal.objects.all()[:200]]
    return JsonResponse({"items": items, "total": len(items)})


@api_route(methods=("POST",), auth="user", staff=True, rate="60/60")
def signals_create(request):
    result = ingest_signal(request.json or {})
    audit("scout.signal_intake", actor_id=str(request.auth.user_id),
          target_type="scout_signal", target_id=result.get("signal_id", ""),
          metadata={"status": result.get("status")}, request=request)
    return JsonResponse(result, status=201)
