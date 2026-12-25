"""2050 event emission — wraps the devplatform signed webhook pipeline.

New events are appended to the devplatform EVENT_REGISTRY (see the patch in
this module's bottom: register_2050_events() is imported by devplatform.events
at load time? No — to stay strictly additive we call it from AppConfig.ready()
of this app). Emission goes through devplatform.eventbus.emit_event (audit
log; native webhooks were removed in the platform evolution) so the
standard signing, retry, DLQ and schema registry all apply unchanged.
"""
from __future__ import annotations

from apps.aether2050.models import AUTONOMY_LEVELS, TRUST_TIERS

# (event, description, schema)
_2050_EVENTS: list[dict] = [
    {"event": "agent.attested", "core": False,
     "description": "An agent passport was verified (attestation workflow).",
     "schema": {"did": "string", "name": "string", "vendor": "string"}},
    {"event": "agent.revoked", "core": False,
     "description": "An agent passport was revoked; its did stops booking.",
     "schema": {"did": "string", "reason": "string"}},
    {"event": "agent.trust_changed", "core": False,
     "description": "Trust rescore changed score/tier/autonomy for an agent.",
     "schema": {"did": "string", "previous_score": "integer", "score": "integer",
                "tier": "string", "autonomy": "string", "demoted": "boolean"}},
    {"event": "standing_order.triggered", "core": False,
     "description": "A standing order matched a booking decision.",
     "schema": {"order_id": "uuid", "action": "string", "event_type_id": "uuid|null"}},
    {"event": "negotiation.opened", "core": False,
     "description": "An agent opened a negotiation with a counterparty did.",
     "schema": {"negotiation_id": "uuid", "counterparty_did": "string", "subject": "object"}},
    {"event": "negotiation.counter", "core": False,
     "description": "A counter-offer was made in a negotiation.",
     "schema": {"negotiation_id": "uuid", "round": "integer", "offer": "object"}},
    {"event": "negotiation.accepted", "core": False,
     "description": "A negotiation was accepted by both sides.",
     "schema": {"negotiation_id": "uuid", "start": "iso8601", "price_micros": "integer"}},
    {"event": "negotiation.settled", "core": False,
     "description": "An accepted negotiation produced a booking; escrow settled.",
     "schema": {"negotiation_id": "uuid", "booking_id": "string", "escrow_txn_id": "string"}},
    {"event": "escrow.held", "core": False,
     "description": "Deposit moved into escrow for a commitment.",
     "schema": {"amount_micros": "integer", "ref": "object"}},
    {"event": "escrow.released", "core": False,
     "description": "Escrow released after attendance.",
     "schema": {"amount_micros": "integer", "ref": "object"}},
    {"event": "escrow.forfeited", "core": False,
     "description": "Escrow forfeited after a no-show.",
     "schema": {"amount_micros": "integer", "ref": "object"}},
    {"event": "escrow.refunded", "core": False,
     "description": "Escrow refunded after an in-policy cancellation.",
     "schema": {"amount_micros": "integer", "ref": "object"}},
    {"event": "superposition.created", "core": False,
     "description": "A superposition hold was opened across N candidate futures.",
     "schema": {"superposition_id": "uuid", "candidates": "integer", "observe_before": "iso8601"}},
    {"event": "superposition.collapsed", "core": False,
     "description": "A superposition collapsed to one future; others released.",
     "schema": {"superposition_id": "uuid", "collapsed_start": "iso8601"}},
    {"event": "intent.resolved", "core": False,
     "description": "A booking intent was resolved to ranked options.",
     "schema": {"intent_id": "uuid", "options": "integer"}},
    {"event": "intent.committed", "core": False,
     "description": "A booking intent option was committed to a booking.",
     "schema": {"intent_id": "uuid", "booking_id": "string", "start": "iso8601"}},
    {"event": "freeze.issued", "core": False,
     "description": "A scoped freeze was issued; agent writes of that scope stop.",
     "schema": {"freeze_id": "uuid", "scope": "string", "reason": "string"}},
    {"event": "freeze.lifted", "core": False,
     "description": "A freeze was lifted; agent writes resume.",
     "schema": {"freeze_id": "uuid", "scope": "string"}},
    {"event": "lottery.drawn", "core": False,
     "description": "A seeded lottery round drew winners; proof published.",
     "schema": {"round_id": "uuid", "winners": "string[]", "capacity": "integer"}},
    {"event": "guard.blocked", "core": False,
     "description": "The 2050 guard pipeline blocked a booking attempt.",
     "schema": {"reasons": "string[]", "checks": "object"}},
]


def register_2050_events() -> int:
    """Append the 2050 events into devplatform's EVENT_REGISTRY (idempotent)."""
    from apps.devplatform import events as dev_events

    existing = {e["event"] for e in dev_events.EVENT_REGISTRY}
    added = 0
    for entry in _2050_EVENTS:
        if entry["event"] in existing:
            continue
        dev_events.EVENT_REGISTRY.append({
            "event": entry["event"], "version": "1.0", "core": entry["core"],
            "description": entry["description"], "schema": entry["schema"],
        })
        added += 1
    # rebuild derived indexes
    dev_events.EVENT_NAMES = tuple(e["event"] for e in dev_events.EVENT_REGISTRY)
    dev_events.EVENT_CORE = tuple(e["event"] for e in dev_events.EVENT_REGISTRY if e["core"])
    dev_events.EVENT_INDEX = {e["event"]: e for e in dev_events.EVENT_REGISTRY}
    # 2050 events ride the "all" family (plan feature webhook_events=all)
    return added


def emit_2050_event(org, event: str, payload: dict, mode: str = "live") -> None:
    """Emit through the standard signed webhook pipeline (retries + DLQ)."""
    try:
        from apps.devplatform.eventbus import emit_event

        emit_event(org, event, payload, mode=mode)
    except Exception:  # noqa: BLE001
        # webhooks are best-effort for the 2050 layer; the audit chain is the
        # source of truth (append happens in the callers that need it)
        pass


__all__ = ["emit_2050_event", "register_2050_events", "_2050_EVENTS", "AUTONOMY_LEVELS", "TRUST_TIERS"]
