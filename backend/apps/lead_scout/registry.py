"""Lead Scout tool registration — exposes the hunter's OSS stack as callable
AI tools in core.local_ai's registry.

Every tool here is admin-gated at the API layer; the registry itself only
runs inside admin surfaces (scout API, operator console), never user flows.
"""
from __future__ import annotations

import logging

from core.local_ai import register_tool

log = logging.getLogger("aether.scout.registry")


# ---- Tavily — AI-optimized web search ------------------------------------------------

@register_tool(
    name="scout_search",
    kind="read",
    description="Run an AI-optimized web search (Tavily, with OpenDeepSearch and "
                "local-model fallbacks) for companies / leads matching a query.",
    args_schema={"query": "string", "limit": "integer"},
)
def scout_search(args: dict, context: dict) -> dict:
    from apps.lead_scout.services.discovery import discover

    query = str(args.get("query", "")).strip()
    if not query:
        return {"ok": False, "error": "field 'query' is required"}
    limit = max(1, min(20, int(args.get("limit", 8) or 8)))
    candidates, adapter, degraded = discover(query, limit)
    return {"ok": True, "adapter": adapter, "degraded": degraded,
            "candidates": candidates[:limit]}


# ---- Firecrawl — deep crawling ---------------------------------------------------------

@register_tool(
    name="scout_crawl",
    kind="read",
    description="Deep-crawl one website into clean Markdown (Firecrawl; internal "
                "fetcher fallback) for company research.",
    args_schema={"url": "string"},
    required=["url"],
)
def scout_crawl(args: dict, context: dict) -> dict:
    from apps.lead_scout.services.discovery import scrape_markdown

    url = str(args.get("url", "")).strip()
    if not url.startswith(("http://", "https://")):
        return {"ok": False, "error": "field 'url' must be an http(s) URL"}
    md, engine = scrape_markdown(url)
    return {"ok": True, "engine": engine, "markdown": md[:8000]}


# ---- social harvest --------------------------------------------------------------------

@register_tool(
    name="scout_social_harvest",
    kind="read",
    description="Ethically harvest PUBLIC professional profiles for a query "
                "(NAPALM/Inspyder when installed, conservative fallback otherwise).",
    args_schema={"query": "string", "limit": "integer"},
)
def scout_social_harvest(args: dict, context: dict) -> dict:
    from apps.lead_scout.services.discovery import social_harvest, safe_adapter

    query = str(args.get("query", "")).strip()
    if not query:
        return {"ok": False, "error": "field 'query' is required"}
    limit = max(1, min(10, int(args.get("limit", 5) or 5)))
    candidates, err = safe_adapter(social_harvest, "social")(query, limit)
    if err and not candidates:
        return {"ok": False, "error": err}
    return {"ok": True, "profiles": candidates}


# ---- lead persistence ------------------------------------------------------------------

@register_tool(
    name="scout_harvest_candidate",
    kind="write",
    description="Persist one discovered candidate into the lead database "
                "(deduped) and score it. Returns the CC_Lead id.",
    args_schema={"company": "string", "domain": "string", "email": "string",
                 "profile_url": "string", "snippet": "string", "adapter": "string"},
)
def scout_harvest_candidate(args: dict, context: dict) -> dict:
    from apps.lead_scout.models import ScoutRun
    from apps.lead_scout.services.harvest import qualify, upsert_candidate

    lead, created = upsert_candidate(dict(args))
    score, reasons = qualify(lead)
    if context.get("run_id"):
        try:
            run = ScoutRun.objects.get(id=context["run_id"])
            if created:
                run.leads_created += 1
            else:
                run.leads_updated += 1
            run.save(update_fields=["leads_created", "leads_updated", "updated_at"])
        except ScoutRun.DoesNotExist:
            pass
    return {"ok": True, "lead_id": str(lead.id), "created": created,
            "score": score, "reasons": reasons}


# ---- signal intake ----------------------------------------------------------------------

@register_tool(
    name="scout_signal_intake",
    kind="write",
    description="Record one inbound buying signal (form fill, mention, webhook) "
                "and match it to a lead.",
    args_schema={"kind": "form|webhook|email|mention|manual", "company": "string",
                 "domain": "string", "contact_email": "string", "text": "string"},
)
def scout_signal_intake(args: dict, context: dict) -> dict:
    from apps.lead_scout.services.signals import ingest_signal

    return ingest_signal(dict(args))


def register_all() -> None:
    """Import-time side effect has already registered everything; kept for
    explicit calls from apps.py and tests."""
    names = [t["name"] for t in ("scout_search", "scout_crawl", "scout_social_harvest",
                                 "scout_harvest_candidate", "scout_signal_intake")]
    log.info("lead_scout tools registered: %s", names)
