"""Customer Close tool registration — exposes the Sales Psychologist's stack
as callable AI tools in core.local_ai's registry.

These tools are danger/write-classed where appropriate (vault writes, operator
control, orchestration) so calling surfaces can require explicit confirmation.
"""
from __future__ import annotations

import logging

from core.local_ai import register_tool

log = logging.getLogger("aether.cc.registry")


# ---- psychology -----------------------------------------------------------------------

@register_tool(
    name="cc_psych_profile",
    kind="read",
    description="Analyze a lead's inbound messages (VADER + TextBlob + intent "
                "taxonomy) and persist a psych snapshot with a Cialdini plan.",
    args_schema={"lead_id": "string", "extra_text": "string"},
    required=["lead_id"],
)
def cc_psych_profile(args: dict, context: dict) -> dict:
    from apps.customer_close.models import CC_Lead
    from apps.customer_close.services.psych_profile import profile_lead

    lead = CC_Lead.objects.get(id=args["lead_id"])
    metrics = profile_lead(lead, extra_text=str(args.get("extra_text", "")))
    return {"ok": True, "metrics_id": str(metrics.id), "intent": metrics.primary_intent,
            "sentiment": metrics.sentiment_compound, "trust_index": metrics.trust_index,
            "urgency_index": metrics.urgency_index, "engine": metrics.engine,
            "persuasion_plan": metrics.persuasion_plan}


# ---- drafting -------------------------------------------------------------------------

@register_tool(
    name="cc_draft_message",
    kind="write",
    description="Draft an outbound sales message for a lead using psych + "
                "persuasion plan + vault-safe pricing. Honesty-reviewed.",
    args_schema={"lead_id": "string", "channel": "email|chat|voice", "sku": "string",
                 "qty": "integer", "extra_text": "string"},
    required=["lead_id"],
)
def cc_draft_message(args: dict, context: dict) -> dict:
    from apps.customer_close.models import CC_Lead
    from apps.customer_close.services.drafting import draft_message

    lead = CC_Lead.objects.get(id=args["lead_id"])
    msg = draft_message(lead, channel=str(args.get("channel", "email")),
                        sku=str(args.get("sku", "")), qty=int(args.get("qty", 1)),
                        extra_text=str(args.get("extra_text", "")),
                        actor_id=str(context.get("actor_id", "")))
    return {"ok": True, "message_id": str(msg.id), "subject": msg.subject,
            "body": msg.body, "rationale": msg.rationale, "model": msg.model_used}


# ---- vault -----------------------------------------------------------------------------

@register_tool(
    name="cc_vault_quote",
    kind="read",
    description="Vault-safe price quote for a SKU (floor-clamped, audited). "
                "The negotiation floor itself never leaves the vault.",
    args_schema={"sku": "string", "qty": "integer"},
    required=["sku"],
)
def cc_vault_quote(args: dict, context: dict) -> dict:
    from apps.customer_close.services import vault_access

    quote = vault_access.quote_price(str(args["sku"]), int(args.get("qty", 1)),
                                     actor_id=str(context.get("actor_id", "")))
    return {"ok": True, **quote}


# ---- voice ------------------------------------------------------------------------------

@register_tool(
    name="cc_voice_synthesize",
    kind="write",
    description="Convert text to speech with a cloned voice profile "
                "(Coqui XTTS v2; espeak/tone fallbacks).",
    args_schema={"profile": "string", "text": "string"},
    required=["profile", "text"],
)
def cc_voice_synthesize(args: dict, context: dict) -> dict:
    from apps.customer_close.services import voice_engine

    msg = voice_engine.synthesize_text(str(args["profile"]), str(args["text"]))
    return {"ok": msg.status == "done", "voice_message_id": str(msg.id),
            "status": msg.status, "engine": msg.engine_used,
            "duration_seconds": msg.duration_seconds, "error": msg.error}


# ---- orchestration ------------------------------------------------------------------------

@register_tool(
    name="cc_orchestrate_lead",
    kind="write",
    description="Run the full close pipeline for one lead: research -> psych -> "
                "persuasion -> draft -> review -> (optional voice).",
    args_schema={"lead_id": "string", "sku": "string", "voice": "string",
                 "skip_research": "boolean"},
    required=["lead_id"],
)
def cc_orchestrate_lead(args: dict, context: dict) -> dict:
    from apps.customer_close.services.orchestrator import orchestrate_lead

    run = orchestrate_lead(str(args["lead_id"]), sku=str(args.get("sku", "")),
                           voice=str(args.get("voice", "")),
                           skip_research=bool(args.get("skip_research", False)),
                           actor_id=str(context.get("actor_id", "")))
    return {"ok": run.status == "done", "run_id": str(run.id), "status": run.status,
            "engine": run.engine, "stages_completed": run.stages_completed,
            "degraded": run.degraded}


# ---- operator SDK ---------------------------------------------------------------------------

@register_tool(
    name="cc_operator_observe",
    kind="danger",
    description="Screenshot the sandboxed operator display and let the local "
                "vision model describe it + propose the next allowed action.",
    args_schema={"session_id": "string"},
    required=["session_id"],
)
def cc_operator_observe(args: dict, context: dict) -> dict:
    from apps.customer_close.models import CC_OperatorSession
    from apps.customer_close.services.operator_sdk import OperatorSession

    row = CC_OperatorSession.objects.get(id=args["session_id"])
    if row.status != "active":
        return {"ok": False, "error": f"session is {row.status}"}
    return OperatorSession(row).observe()


@register_tool(
    name="cc_operator_act",
    kind="danger",
    description="Execute ONE allowlisted sandboxed desktop action inside an "
                "operator session (move/click/type/hotkey/scroll/wait/screenshot).",
    args_schema={"session_id": "string", "action": "string", "args": "object"},
    required=["session_id", "action"],
)
def cc_operator_act(args: dict, context: dict) -> dict:
    from apps.customer_close.models import CC_OperatorSession
    from apps.customer_close.services.operator_sdk import OperatorSession

    row = CC_OperatorSession.objects.get(id=args["session_id"])
    return OperatorSession(row).execute(str(args["action"]), args.get("args") or {})


def register_all() -> None:
    log.info("customer_close tools registered: cc_psych_profile, cc_draft_message, "
             "cc_vault_quote, cc_voice_synthesize, cc_orchestrate_lead, "
             "cc_operator_observe, cc_operator_act")
