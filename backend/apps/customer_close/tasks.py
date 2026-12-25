"""Customer Close Celery tasks — supervised autonomous runs (internal queue)."""
from __future__ import annotations

import logging

from config.celery import app

log = logging.getLogger("aether.cc.tasks")


@app.task(name="cc.autonomous_hunt")
def autonomous_hunt(seed: dict | None = None) -> dict:
    """One supervised hunt cycle: plan → create candidate lead rows (status
    'new'). Outbound contact is NEVER automated without an operator approving
    the run outcome — leverage without liability."""
    from apps.customer_close import services
    from apps.customer_close.models import CrmLead

    plan = services.run_hunt(seed or {})
    created = 0
    for seg in (plan.get("target_segments") or [])[:5]:
        lead = CrmLead.objects.create(business_name=f"Hunt candidate — {seg}",
                                      segment=str(seg)[:80], source="hunt")
        created += 1
    return {"plan": plan, "candidates_created": created}


@app.task(name="cc.research_queue")
def research_queue(limit: int = 5) -> int:
    """Research new 'new'/'researching' leads (reasoner, vault-grounded)."""
    from apps.customer_close import services
    from apps.customer_close.models import CrmLead

    done = 0
    for lead in CrmLead.objects.filter(status__in=("new", "researching"))[:limit]:
        try:
            services.run_research(lead)
            done += 1
        except Exception:  # noqa: BLE001
            log.exception("cc research failed lead=%s", lead.id)
    return done


# --------------------------------------------------------------------------------------
# LinkedIn — house research, daily topics, periodic profile audits
# --------------------------------------------------------------------------------------

@app.task(name="cc.linkedin_daily_topic")
def linkedin_daily_topic(auto_publish: bool | None = None) -> dict:
    """The house AI posts ONE topic to LinkedIn every day. Publishing is
    operator-controlled: Configuration → LinkedIn → linkedin.auto_publish_daily."""
    from aether_shared import runtime_config

    if auto_publish is None:
        auto_publish = bool(runtime_config.get_config("linkedin.auto_publish_daily", False))
    try:
        from apps.customer_close import linkedin as cc_li

        return cc_li.daily_house_topic(auto_publish=bool(auto_publish))
    except Exception:  # noqa: BLE001
        log.exception("cc linkedin daily topic failed")
        return {"ok": False, "error": "task_failed"}


@app.task(name="cc.linkedin_profile_audit")
def linkedin_profile_audit() -> dict:
    """Weekly optimization audit of the house LinkedIn profile."""
    from apps.customer_close import linkedin as cc_li

    try:
        return {"audit": cc_li.house_profile_audit()}
    except Exception:  # noqa: BLE001
        log.exception("cc linkedin profile audit failed")
        return {"ok": False, "error": "task_failed"}


@app.task(name="cc.linkedin_research_queue")
def linkedin_research_queue(limit: int = 3) -> int:
    """Enrich queued leads with live LinkedIn research when the house token
    is connected (segment → vanity-name guesses from the domain)."""
    from apps.customer_close import linkedin as cc_li
    from apps.customer_close.models import CrmLead

    done = 0
    for lead in CrmLead.objects.filter(status__in=("new", "researching"))[:limit]:
        if not lead.domain:
            continue
        vanity = lead.domain.split(".")[0]
        try:
            cc_li.linkedin_research(vanity, lead=lead)
            done += 1
        except Exception:  # noqa: BLE001
            log.exception("cc linkedin research failed lead=%s", lead.id)
    return done
