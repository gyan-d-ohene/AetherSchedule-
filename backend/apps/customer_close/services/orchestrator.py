"""orchestrator — the stateful close pipeline (LangGraph + fallback runner).

Graph (each node is one function over a shared state dict):

    research  -> psych -> persuasion -> draft -> review -> deliver
                        (review can bounce once to `revise`)

LangGraph (OSS) owns the stateful execution when the package is importable;
otherwise an equivalent built-in runner executes the same node map, so the
pipeline's semantics — and its degradation contract — are identical either
way. Every node captures its own failures into ``state["degraded"][node]``
and returns; one broken OSS tool NEVER stops the run (the modularity
constraint), it only marks the affected stage degraded.
"""
from __future__ import annotations

import logging

from aether_shared.utils import utcnow

from apps.customer_close.models import CC_Lead, CC_PipelineRun
from apps.customer_close.services import drafting, psych_profile
from apps.lead_scout.services import discovery

log = logging.getLogger("aether.cc.orchestrator")

NODES = ("research", "psych", "persuasion", "draft", "review", "revise", "deliver")

MAX_REVISIONS = 1


# --------------------------------------------------------------------------------------
# node implementations (pure state -> state; never raise)
# --------------------------------------------------------------------------------------

def node_research(state: dict) -> dict:
    """Deep-crawl the lead's domain to Markdown (Firecrawl -> internal fetch),
    only when we do not already have a fresh digest."""
    if state.get("skip_research") or not state.get("domain"):
        if not state.get("domain"):
            state.setdefault("degraded", {}).setdefault(
                "research", "skipped (lead has no domain to crawl)")
        state["research"] = state.get("research") or ""
        return state
    try:
        url = state["domain"] if str(state["domain"]).startswith("http") \
            else f"https://{state['domain']}"
        md, engine = discovery.scrape_markdown(url)
        state["research"] = md[:12000]
        state["research_engine"] = engine
        state.setdefault("degraded", {})
    except Exception as exc:  # noqa: BLE001 — degraded, not fatal
        state.setdefault("degraded", {})["research"] = f"{type(exc).__name__}: {exc}"
        state["research"] = state.get("research") or ""
    return state


def node_psych(state: dict) -> dict:
    try:
        lead = CC_Lead.objects.get(id=state["lead_id"])
        metrics = psych_profile.profile_lead(lead, extra_text=state.get("extra_text", ""))
        state["psych"] = {
            "id": str(metrics.id), "intent": metrics.primary_intent,
            "sentiment": metrics.sentiment_compound, "trust": metrics.trust_index,
            "urgency": metrics.urgency_index, "price": metrics.price_sensitivity,
            "engine": metrics.engine,
        }
    except Exception as exc:  # noqa: BLE001
        state.setdefault("degraded", {})["psych"] = f"{type(exc).__name__}: {exc}"
    return state


def node_persuasion(state: dict) -> dict:
    """The persuasion plan is produced inside the psych snapshot; here we only
    validate it carried through (or compute a minimal fallback)."""
    if state.get("psych", {}).get("intent"):
        state["persuasion"] = "from-psych-plan"
        return state
    try:
        from apps.customer_close.services.persuasion import plan_persuasion

        state["persuasion"] = plan_persuasion(None).get("primary", "authority")
    except Exception as exc:  # noqa: BLE001
        state.setdefault("degraded", {})["persuasion"] = str(exc)
        state["persuasion"] = "authority"
    return state


def node_draft(state: dict) -> dict:
    try:
        lead = CC_Lead.objects.get(id=state["lead_id"])
        result = drafting.draft_message(
            lead, channel=state.get("channel", "email"), sku=state.get("sku", ""),
            qty=int(state.get("qty", 1)), extra_text=state.get("extra_text", ""),
            actor_id=state.get("actor_id", ""),
        )
        state["draft"] = {
            "message_id": str(result.id),
            "subject": result.subject, "body": result.body[:1500],
            "model": result.model_used,
        }
    except Exception as exc:  # noqa: BLE001
        state.setdefault("degraded", {})["draft"] = f"{type(exc).__name__}: {exc}"
    return state


def node_review(state: dict) -> dict:
    """Honesty + quality gate. Failures bounce to `revise` once, then pass
    with a warning flag — the pipeline must deliver something reviewable."""
    body = state.get("draft", {}).get("body", "")
    problems = []
    if not body.strip():
        problems.append("empty draft")
    low = body.lower()
    for phrase in ("100% guaranteed", "act now!!!", "today only"):
        if phrase in low:
            problems.append(f"hype phrase: {phrase}")
    if len(body) > 1800:
        problems.append("too long")
    state["review"] = {"ok": not problems, "problems": problems,
                       "revisions": state.get("review", {}).get("revisions", 0)}
    return state


def node_revise(state: dict) -> dict:
    """One revision lap: re-draft with the review problems surfaced."""
    if state.get("review", {}).get("revisions", 0) >= MAX_REVISIONS:
        state["review"]["ok"] = True  # pass with warnings after one fix attempt
        state["review"]["warning"] = "revision budget exhausted; delivered as-is"
        return state
    try:
        lead = CC_Lead.objects.get(id=state["lead_id"])
        result = drafting.draft_message(
            lead, channel=state.get("channel", "email"), sku=state.get("sku", ""),
            qty=int(state.get("qty", 1)),
            extra_text="REVIEW FEEDBACK — fix these problems: "
                       + "; ".join(state["review"]["problems"]),
            actor_id=state.get("actor_id", ""),
        )
        state["draft"] = {"message_id": str(result.id), "subject": result.subject,
                          "body": result.body[:1500], "model": result.model_used}
        state["review"]["revisions"] = state["review"].get("revisions", 0) + 1
        state["review"]["problems"] = []
        state["review"]["ok"] = True
    except Exception as exc:  # noqa: BLE001
        state.setdefault("degraded", {})["revise"] = str(exc)
    return state


def node_deliver(state: dict) -> dict:
    """Delivery decision. Actual sending stays a human-approved action; the
    node marks the lead contacted and stages the next step."""
    try:
        lead = CC_Lead.objects.get(id=state["lead_id"])
        if state.get("voice"):
            from apps.customer_close.models import CC_VoiceMessage
            from apps.customer_close.services import voice_engine

            profile = voice_engine.create_profile(state.get("voice"))
            msg = CC_VoiceMessage.objects.create(profile=profile,
                                                 text=state.get("draft", {}).get("body", ""))
            voice_engine.synthesize(msg)
            state["voice_message"] = {"id": str(msg.id), "status": msg.status,
                                      "engine": msg.engine_used,
                                      "duration": msg.duration_seconds}
        state["delivered_at"] = utcnow().isoformat()
        if lead.stage == "profiled":
            lead.stage = "contacted"
            lead.save(update_fields=["stage", "updated_at"])
    except Exception as exc:  # noqa: BLE001
        state.setdefault("degraded", {})["deliver"] = f"{type(exc).__name__}: {exc}"
    return state


def node_voice(state: dict) -> dict:  # optional branch after deliver
    return state


# --------------------------------------------------------------------------------------
# engine selection: LangGraph when available, else the built-in runner
# --------------------------------------------------------------------------------------

def _run_langgraph(state: dict) -> tuple[dict, str]:
    from langgraph.graph import END, StateGraph

    graph = StateGraph(dict)
    graph.add_node("research", node_research)
    graph.add_node("psych", node_psych)
    graph.add_node("persuasion", node_persuasion)
    graph.add_node("draft", node_draft)
    graph.add_node("review", node_review)
    graph.add_node("revise", node_revise)
    graph.add_node("deliver", node_deliver)
    graph.set_entry_point("research")
    graph.add_edge("research", "psych")
    graph.add_edge("psych", "persuasion")
    graph.add_edge("persuasion", "draft")
    graph.add_edge("draft", "review")
    # conditional: bad review -> revise (once) -> deliver, else straight to deliver
    graph.add_conditional_edges(
        "review",
        lambda s: "revise" if not s.get("review", {}).get("ok", True) else "deliver",
        {"revise": "revise", "deliver": "deliver"},
    )
    graph.add_edge("revise", "review")
    graph.add_edge("deliver", END)
    app = graph.compile()
    return app.invoke(state, {"recursion_limit": 20}), "langgraph"


def _run_fallback(state: dict) -> tuple[dict, str]:
    """Same node map, same conditional edge, zero external dependencies."""
    state = node_research(state)
    state = node_psych(state)
    state = node_persuasion(state)
    state = node_draft(state)
    state = node_review(state)
    hops = 0
    while not state.get("review", {}).get("ok", True) and hops <= MAX_REVISIONS:
        state = node_revise(state)
        state = node_review(state)
        hops += 1
    state = node_deliver(state)
    return state, "fallback-graph"


def orchestrate_lead(lead_id: str, *, channel: str = "email", sku: str = "", qty: int = 1,
                     voice: str = "", extra_text: str = "", actor_id: str = "",
                     skip_research: bool = False) -> CC_PipelineRun:
    """Run the full close pipeline for one lead, persisting a CC_PipelineRun."""
    try:
        lead = CC_Lead.objects.get(id=lead_id)
    except CC_Lead.DoesNotExist as exc:
        raise ValueError(f"lead {lead_id} not found") from exc

    run = CC_PipelineRun.objects.create(
        lead=lead,
        options={"channel": channel, "sku": sku, "qty": qty, "voice": voice,
                 "skip_research": skip_research},
    )
    state: dict = {
        "lead_id": str(lead.id), "domain": lead.domain or "", "company": lead.company,
        "channel": channel, "sku": sku, "qty": qty, "voice": voice,
        "extra_text": extra_text, "actor_id": actor_id, "skip_research": skip_research,
        "degraded": {},
    }
    try:
        try:
            state, engine = _run_langgraph(state)
        except ImportError:
            state, engine = _run_fallback(state)
        except Exception as exc:  # noqa: BLE001 — graph wiring issue: fallback path
            log.warning("langgraph execution failed (%s); using fallback runner", exc)
            state, engine = _run_fallback(state)
        stages = sum(1 for k in ("research", "psych", "persuasion", "draft", "review",
                                 "deliver") if state.get(k) is not None)
        run.state = {k: v for k, v in state.items() if k != "extra_text"}
        run.degraded = state.get("degraded", {})
        run.engine = engine
        run.stages_completed = stages
        run.status = "done"
    except Exception as exc:  # noqa: BLE001 — total failure is still recorded
        run.status = "failed"
        run.error = f"{type(exc).__name__}: {exc}"[:1000]
        log.exception("orchestration failed for lead %s", lead_id)
    run.finished_at = utcnow()
    run.save()
    log.info("pipeline %s [%s] done=%s degraded=%s", run.id, run.engine,
             run.stages_completed, list(run.degraded))
    return run
