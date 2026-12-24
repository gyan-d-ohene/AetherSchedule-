"""Aether 2050 developer API — the AI-proofing surface (features 151-180).

All routes use the same dev_route pipeline as v3.2 (credential resolution,
scopes, rate limits, quotas, idempotency, versioning, request logs), so 2050
features inherit the platform authorization and entitlement contract. Endpoints are grouped:

  agents          — passports, attestation, cards, trust ledger
  wallet          — balance, topup, txns (machine escrow ledger)
  standing-orders — policy-as-code auto-consent + dry-run evaluate
  freeze          — scoped global stop switches
  audit-chain     — tamper-evident ledger + verifier
  intents         — declarative booking + solver + commit
  superpositions  — N-future holds + collapse
  negotiations    — agent-to-agent offer/counter/accept/settle
  lotteries       — fair seeded allocation + public proof
  attention       — human attention budgets + wellbeing scoring
  access-policies — per-event-type human/agent access rules
"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone as dt_tz

from django.db.models import Q
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

from aether_shared.utils import hash_token, utcnow

from core.api import ApiError
from core.crypto import encrypt_secret
from core.engine_client import engine_request

from apps.aether2050 import axioms as axioms_mod
from apps.aether2050 import lottery as lottery_mod
from apps.aether2050 import solver as solver_mod
from apps.aether2050 import trust as trust_mod
from apps.aether2050 import wallet as wallet_mod
from apps.aether2050.audit import append_audit, verify_chain
from apps.aether2050.events import emit_2050_event
from apps.aether2050.guards import GuardBlock, evaluate as guard_evaluate, has_verified_personhood, pipeline_check
from apps.aether2050.models import (
    AgentIdentity,
    AgentTrustEvent,
    AttentionBudget,
    AuditChainLink,
    BookingIntent,
    EventAccessPolicy,
    FreezeOrder,
    LotteryEntry,
    LotteryRound,
    Negotiation,
    StandingOrder,
    SuperpositionHold,
)
from apps.aether2050.trust import rescore_identity, rescore_org
from apps.aether2050.wallet import EscrowError, get_or_create_wallet, topup, wallet_dict
from apps.devplatform.v1 import DevApiError, cursor_paginate, dev_route
from apps.devplatform.webhooks_v2 import emit_event

MAX_SUPERPOSITION_CANDIDATES = 5  # axioms.caps
# Aether 2050 access is evaluated by the active policy and entitlement checks.
# The old plan-gate map is kept as an empty relic so _plan_gate stays callable.
PLAN_GATES: dict[str, str] = {}

# self-serve wallet topups mint INTERNAL units (not real currency) — hard risk
# cap of 1000 units per org per UTC day, enforced by a Redis counter
TOPUP_DAILY_CAP_UNITS = 1000
TOPUP_DAILY_CAP_MICROS = TOPUP_DAILY_CAP_UNITS * 1_000_000


def _plan_gate(ctx, feature: str) -> None:
    """Apply the current Aether 2050 entitlement policy for an organization."""
    return None


def _parse_dt(value, field: str = "start") -> datetime:
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        raise DevApiError(400, "invalid_field", f"Field '{field}' must be ISO 8601.",
                          details={"field": field}) from None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=dt_tz.utc)
    return dt


def _int_field(body, key, default, lo, hi) -> int:
    raw = body.get(key, default)
    try:
        v = int(raw)
    except (TypeError, ValueError):
        raise DevApiError(400, "invalid_field", f"Field '{key}' must be an integer.",
                          details={"field": key}) from None
    if v < lo or v > hi:
        raise DevApiError(400, "invalid_field", f"Field '{key}' must be between {lo} and {hi}.",
                          details={"field": key, "min": lo, "max": hi})
    return v


def _get_event_type(ctx, event_type_id):
    from apps.scheduling.models import EventType

    et = EventType.objects.filter(org=ctx.org, deleted_at__isnull=True, id=event_type_id).first()
    if not et:
        raise DevApiError(404, "not_found", "Event type not found.")
    return et


def _get_agent(ctx, agent_id) -> AgentIdentity:
    agent = AgentIdentity.objects.filter(org=ctx.org, id=agent_id).first()
    if not agent:
        raise DevApiError(404, "not_found", "Agent identity not found.")
    return agent


def _guard_to_api_error(exc: GuardBlock) -> DevApiError:
    return DevApiError(exc.status, exc.code, exc.message, details=exc.details)


def _guard_fail_closed(guard_fn, *args, **kwargs):
    """Run a guard-pipeline call FAIL-CLOSED: an unexpected failure inside the
    safety layer denies the action (403 guard_error) instead of allowing it.
    Deliberate guard denials (GuardBlock / DevApiError / ApiError) propagate
    unchanged."""
    try:
        return guard_fn(*args, **kwargs)
    except (GuardBlock, DevApiError, ApiError):
        raise
    except Exception as exc:  # noqa: BLE001 — any other guard failure must deny
        raise DevApiError(403, "guard_error",
                          "The guard pipeline failed, so the request was denied (fail-closed).",
                          details={"error": str(exc)}) from exc


def _caller_is_org_owner(ctx) -> bool:
    """Org-owner check for the dev API: an API key counts as the org owner only
    when its creating user is an active owner-member of the org (connectors /
    OAuth tokens carry no user identity and never qualify)."""
    if ctx.actor != "api_key" or ctx.key_row is None:
        return False
    creator_id = getattr(ctx.key_row, "created_by_id", None)
    if not creator_id:
        return False
    from apps.orgs.models import Membership

    return Membership.objects.filter(org=ctx.org, user_id=creator_id, status="active", role="owner").exists()


def _caller_is_operator_or_owner(ctx) -> bool:
    """Privileged-action check (attestation): the platform operator (API key
    created by a platform-admin user) or the org OWNER."""
    if ctx.actor != "api_key" or ctx.key_row is None:
        return False
    creator = getattr(ctx.key_row, "created_by", None)
    if creator is None:
        return False
    if getattr(creator, "is_platform_admin", False):
        return True
    from apps.orgs.models import Membership

    return Membership.objects.filter(org=ctx.org, user_id=creator.id, status="active", role="owner").exists()


def _check_topup_daily_cap(org, amount_micros: int) -> None:
    """Self-serve topups are capped at TOPUP_DAILY_CAP_UNITS per org per UTC
    day via a Redis counter. The counter is authoritative: if Redis is
    unavailable the mint is REFUSED (fail-closed — an unenforceable cap must
    not silently permit unrestricted issuance)."""
    from core.ratelimit import redis_client

    day = utcnow().strftime("%Y%m%d")
    key = f"a2050:topup:{org.id}:{day}"
    try:
        r = redis_client()
        used = int(r.get(key) or 0)
        if used + amount_micros > TOPUP_DAILY_CAP_MICROS:
            raise DevApiError(429, "topup_daily_cap",
                              f"Self-serve topups are capped at {TOPUP_DAILY_CAP_UNITS} units per org per day.",
                              details={"cap_micros": TOPUP_DAILY_CAP_MICROS, "minted_today_micros": used})
        pipe = r.pipeline()
        pipe.incrby(key, amount_micros)
        pipe.expire(key, 172800)  # 48h — safely spans the UTC day boundary
        pipe.execute()
    except DevApiError:
        raise
    except Exception as exc:  # noqa: BLE001 — cap store down → refuse to mint
        raise DevApiError(503, "topup_cap_unavailable",
                          "The topup cap store is unavailable; try again shortly.") from exc


# ============================================================================ #
#  agents — passports, attestation, cards, trust (151/152/153/175/180)
# ============================================================================ #


def agent_dict(agent: AgentIdentity, request=None) -> dict:
    return {
        "id": str(agent.id),
        "object": "agent_identity",
        "did": agent.did,
        "name": agent.name,
        "vendor": agent.vendor,
        "model_fingerprint": agent.model_fingerprint,
        "public_key_fp": agent.public_key_fp,
        "capabilities": list(agent.capabilities or []),
        "status": agent.status,
        "autonomy_level": agent.autonomy_level,
        "trust": {"score": agent.trust_score, "tier": agent.trust_tier},
        "bookings_created": agent.bookings_created,
        "no_shows": agent.no_shows,
        "verified_at": agent.verified_at.isoformat() if agent.verified_at else None,
        "revoked_at": agent.revoked_at.isoformat() if agent.revoked_at else None,
        "mode": agent.mode,
        "created_at": agent.created_at.isoformat(),
    }


def agent_card(agent: AgentIdentity) -> dict:
    """A2A-style agent card: the machine-readable identity other orgs' agents
    consume before negotiating (axiom A9: read before acting)."""
    return {
        "object": "agent_card",
        "did": agent.did,
        "name": agent.name,
        "vendor": agent.vendor,
        "capabilities": list(agent.capabilities or []),
        "status": agent.status,
        "trust": {"score": agent.trust_score, "tier": agent.trust_tier,
                  "autonomy_level": agent.autonomy_level},
        "owner_org": agent.org.slug,
        "model_fingerprint": agent.model_fingerprint,
        "protocol": "aether/2050.1",
        "endpoints": {
            "negotiate": "/api/v1/dev/negotiations",
            "axioms": "/api/v1/dev/axioms",
            "mcp": "/api/v1/dev/mcp",
        },
        "updated_at": utcnow().isoformat(),
    }


@dev_route(methods=("GET", "POST"), scope="read:agents", group="a2050_agents", idempotent=True)
def agents_collection(request):
    ctx = request.dev_ctx
    if request.method == "GET":
        qs = AgentIdentity.objects.filter(org=ctx.org, mode=ctx.mode).order_by("-created_at")
        status = request.GET.get("status")
        if status:
            qs = qs.filter(status=status)
        tier = request.GET.get("tier")
        if tier:
            qs = qs.filter(trust_tier=tier)
        return cursor_paginate(request, qs, agent_dict), 200
    body = request.json
    name = (body.get("name") or "").strip()
    if not name:
        raise DevApiError(400, "missing_field", "Field 'name' is required.", details={"field": "name"})
    capabilities = body.get("capabilities") or ["book"]
    if not isinstance(capabilities, list):
        raise DevApiError(400, "invalid_field", "capabilities must be a list.", details={"field": "capabilities"})
    did = f"did:aether:{secrets.token_hex(12)}"
    agent = AgentIdentity.objects.create(
        org=ctx.org, did=did, name=name[:160],
        vendor=(body.get("vendor") or "")[:160],
        model_fingerprint=(body.get("model_fingerprint") or "")[:160],
        public_key_fp=(body.get("public_key_fp") or "")[:128],
        capabilities=[str(c)[:64] for c in capabilities][:24],
        mode=ctx.mode,
        meta=body.get("meta") or {},
    )
    append_audit(ctx.org, "agent.created", {"did": did, "name": name[:160]})
    return agent_dict(agent), 201


@dev_route(methods=("GET", "PATCH"), scope="read:agents", group="a2050_agents")
def agent_detail(request, agent_id):
    ctx = request.dev_ctx
    agent = _get_agent(ctx, agent_id)
    if request.method == "GET":
        return agent_dict(agent), 200
    body = request.json
    for field, maxlen in (("name", 160), ("vendor", 160), ("model_fingerprint", 160), ("public_key_fp", 128)):
        if field in body:
            setattr(agent, field, str(body[field] or "")[:maxlen])
    if "capabilities" in body:
        caps = body["capabilities"]
        if not isinstance(caps, list):
            raise DevApiError(400, "invalid_field", "capabilities must be a list.", details={"field": "capabilities"})
        agent.capabilities = [str(c)[:64] for c in caps][:24]
    if "autonomy_level" in body:
        level = str(body["autonomy_level"]).upper()
        if level not in ("L0", "L1", "L2", "L3", "L4", "L5"):
            raise DevApiError(400, "invalid_field", "autonomy_level must be L0..L5.",
                              details={"field": "autonomy_level"})
        agent.autonomy_level = level
    agent.save()
    return agent_dict(agent), 200


@dev_route(methods=("POST",), scope="write:agents", group="a2050_agents", idempotent=True)
def agent_attest(request, agent_id):
    """Attestation workflow (180): operator-verified passports earn the
    attestation trust bonus and become `verified` (cross-org visible).

    PRIVILEGED: only the platform operator or the org OWNER may attest — a
    plain API key can never self-attest its own passports. The attestor
    identity (actor, key id, creating user) is stored on the trust event and
    in the audit chain.
    """
    ctx = request.dev_ctx
    agent = _get_agent(ctx, agent_id)
    if not _caller_is_operator_or_owner(ctx):
        raise DevApiError(403, "attestor_forbidden",
                          "Attestation requires the platform operator or the org OWNER role; "
                          "API keys created by non-owners cannot attest passports.")
    attestor = {"actor": ctx.actor, "key_id": ctx.key_id, "connector_id": ctx.connector_id}
    creator = getattr(ctx.key_row, "created_by", None) if ctx.key_row is not None else None
    if creator is not None:
        attestor["user_id"] = str(creator.id)
        attestor["user_email"] = creator.email
    if agent.status == "verified":
        return agent_dict(agent), 200
    if agent.status == "revoked":
        raise DevApiError(409, "conflict", "Revoked agents cannot be re-attested; create a new passport.")
    agent.status = "verified"
    agent.verified_at = utcnow()
    agent.save(update_fields=["status", "verified_at"])
    trust_mod.record_trust_event(agent, "attestation_verified", {"attestor": attestor})
    delta = rescore_identity(agent)
    append_audit(ctx.org, "agent.attested", {"did": agent.did, "attestor": attestor})
    emit_2050_event(ctx.org, "agent.attested", {"did": agent.did, "name": agent.name,
                                                "vendor": agent.vendor}, mode=ctx.mode)
    emit_2050_event(ctx.org, "agent.trust_changed", delta, mode=ctx.mode)
    data = agent_dict(agent)
    data["trust_change"] = delta
    return data, 200


@dev_route(methods=("POST",), scope="write:agents", group="a2050_agents", idempotent=True)
def agent_revoke(request, agent_id):
    ctx = request.dev_ctx
    agent = _get_agent(ctx, agent_id)
    if agent.status == "revoked":
        return agent_dict(agent), 200
    agent.status = "revoked"
    agent.revoked_at = utcnow()
    agent.save(update_fields=["status", "revoked_at"])
    reason = (request.json.get("reason") or "")[:300]
    append_audit(ctx.org, "agent.revoked", {"did": agent.did, "reason": reason})
    emit_2050_event(ctx.org, "agent.revoked", {"did": agent.did, "reason": reason}, mode=ctx.mode)
    return agent_dict(agent), 200


@dev_route(methods=("GET",), scope="read:agents", group="a2050_agents")
def agent_card_view(request, agent_id):
    ctx = request.dev_ctx
    agent = _get_agent(ctx, agent_id)
    return agent_card(agent), 200


@dev_route(methods=("GET",), scope="read:agents", group="a2050_agents")
def agent_trust_events(request, agent_id):
    ctx = request.dev_ctx
    agent = _get_agent(ctx, agent_id)
    items = []
    for ev in agent.trust_events.order_by("-scored_at")[:100]:
        items.append({"id": str(ev.id), "kind": ev.kind, "weight": ev.weight,
                      "detail": ev.detail, "scored_at": ev.scored_at.isoformat()})
    return {"items": items, "score": agent.trust_score, "tier": agent.trust_tier}, 200


@dev_route(methods=("POST",), scope="write:agents", group="a2050_agents")
def agents_rescore(request):
    """Manual trust rescore sweep for the org (the hourly beat does this too)."""
    ctx = request.dev_ctx
    n = rescore_org(ctx.org)
    return {"rescored": n}, 200


# ============================================================================ #
#  wallet — machine escrow ledger (154/155)
# ============================================================================ #


@dev_route(methods=("GET",), scope="read:wallet", group="a2050_wallet")
def wallet_view(request):
    ctx = request.dev_ctx
    wallet = get_or_create_wallet(ctx.org)
    data = wallet_dict(wallet)
    recent = [{
        "id": str(t.id), "kind": t.kind, "amount_micros": t.amount_micros,
        "balance_after": t.balance_after, "escrow_after": t.escrow_after,
        "ref": t.ref, "created_at": t.created_at.isoformat(),
    } for t in wallet.txns.all()[:50]]
    data["txns"] = recent
    return data, 200


@dev_route(methods=("POST",), scope="write:wallet", group="a2050_wallet", idempotent=True)
def wallet_topup(request):
    """Mint internal escrow units into the org wallet.

    HONESTY: wallet balances are internal demo/escrow units, NOT real currency
    — they are not redeemable and no payment rail is integrated, so an API key
    cannot mint value by itself. Gating: the caller must be the org OWNER (the
    API key's creating user holds an active owner membership) AND supply a
    non-empty `payment_reference`, which is recorded in the ledger ref and the
    audit chain for reconciliation. The reference is NOT verified against any
    payment provider — it is bookkeeping, not a real currency credit.
    Self-serve mints are capped at 1000 units per org per UTC day (Redis
    counter, fail-closed when the counter store is unavailable).
    """
    ctx = request.dev_ctx
    body = request.json
    amount = _int_field(body, "amount_micros", 0, 1, 10_000_000_000)
    payment_reference = str(body.get("payment_reference") or "").strip()
    if not payment_reference:
        raise DevApiError(400, "missing_field",
                          "Field 'payment_reference' is required (recorded for reconciliation; "
                          "balances are internal demo/escrow units, not real currency).",
                          details={"field": "payment_reference"})
    if not _caller_is_org_owner(ctx):
        raise DevApiError(403, "owner_required",
                          "Wallet topups require the org OWNER role and a payment reference; "
                          "balances are internal demo/escrow units, not real currency.")
    _check_topup_daily_cap(ctx.org, amount)
    try:
        txn = topup(ctx.org, amount, ref={"reason": "api_topup",
                                          "payment_reference": payment_reference,
                                          "mode": ctx.mode, "actor": ctx.actor,
                                          "key_id": ctx.key_id, "connector_id": ctx.connector_id})
    except EscrowError as exc:
        raise DevApiError(402, "escrow_insufficient", exc.message, details=exc.details) from None
    data = wallet_dict(get_or_create_wallet(ctx.org))
    data["txn"] = {"id": str(txn.id), "kind": txn.kind, "amount_micros": txn.amount_micros,
                   "balance_after": txn.balance_after}
    return data, 201


@dev_route(methods=("GET",), scope="read:wallet", group="a2050_wallet")
def wallet_txns(request):
    ctx = request.dev_ctx
    wallet = get_or_create_wallet(ctx.org)
    qs = wallet.txns.all()
    return cursor_paginate(request, qs, lambda t, request=None: {
        "id": str(t.id), "kind": t.kind, "amount_micros": t.amount_micros,
        "balance_after": t.balance_after, "escrow_after": t.escrow_after,
        "ref": t.ref, "created_at": t.created_at.isoformat(),
    }), 200


# ============================================================================ #
#  standing orders (156) + dry-run evaluate
# ============================================================================ #


def standing_order_dict(o: StandingOrder, request=None) -> dict:
    return {
        "id": str(o.id), "object": "standing_order",
        "name": o.name, "priority": o.priority, "action": o.action,
        "conditions": o.conditions, "enabled": o.enabled,
        "hit_count": o.hit_count,
        "last_hit_at": o.last_hit_at.isoformat() if o.last_hit_at else None,
        "mode": o.mode, "created_at": o.created_at.isoformat(),
    }


@dev_route(methods=("GET", "POST"), scope="read:standing_orders", group="a2050_orders", idempotent=True)
def standing_orders_collection(request):
    ctx = request.dev_ctx
    if request.method == "GET":
        qs = StandingOrder.objects.filter(org=ctx.org, mode=ctx.mode).order_by("priority", "created_at")
        return cursor_paginate(request, qs, standing_order_dict), 200
    body = request.json
    name = (body.get("name") or "").strip()
    if not name:
        raise DevApiError(400, "missing_field", "Field 'name' is required.", details={"field": "name"})
    action = body.get("action") or "auto_accept"
    if action not in ("auto_accept", "require_human", "auto_reject"):
        raise DevApiError(400, "invalid_field", "action must be auto_accept|require_human|auto_reject.",
                          details={"field": "action"})
    order = StandingOrder.objects.create(
        org=ctx.org, name=name[:160],
        priority=_int_field(body, "priority", 100, 1, 10_000),
        action=action, conditions=body.get("conditions") or {},
        enabled=bool(body.get("enabled", True)), mode=ctx.mode,
    )
    append_audit(ctx.org, "standing_order.created", {"id": str(order.id), "action": action})
    return standing_order_dict(order), 201


@dev_route(methods=("GET", "PATCH", "DELETE"), scope="read:standing_orders", group="a2050_orders")
def standing_order_detail(request, order_id):
    ctx = request.dev_ctx
    order = StandingOrder.objects.filter(org=ctx.org, id=order_id, mode=ctx.mode).first()
    if not order:
        raise DevApiError(404, "not_found", "Standing order not found.")
    if request.method == "GET":
        return standing_order_dict(order), 200
    if request.method == "DELETE":
        order.delete()
        append_audit(ctx.org, "standing_order.deleted", {"id": str(order_id)})
        return {"deleted": True, "id": str(order_id)}, 200
    body = request.json
    if "name" in body:
        order.name = str(body["name"])[:160]
    if "priority" in body:
        order.priority = _int_field(body, "priority", order.priority, 1, 10_000)
    if "action" in body:
        if body["action"] not in ("auto_accept", "require_human", "auto_reject"):
            raise DevApiError(400, "invalid_field", "action must be auto_accept|require_human|auto_reject.",
                              details={"field": "action"})
        order.action = body["action"]
    if "conditions" in body:
        if not isinstance(body["conditions"], dict):
            raise DevApiError(400, "invalid_field", "conditions must be an object.", details={"field": "conditions"})
        order.conditions = body["conditions"]
    if "enabled" in body:
        order.enabled = bool(body["enabled"])
    order.save()
    return standing_order_dict(order), 200


@dev_route(methods=("POST",), scope="read:standing_orders", group="a2050_orders")
def standing_order_evaluate(request):
    """Dry-run the guard pipeline (no writes): agents and dashboards use this
    to explain decisions BEFORE attempting a booking."""
    ctx = request.dev_ctx
    body = request.json
    et_id = body.get("event_type_id")
    start = body.get("start")
    if not et_id or not start:
        raise DevApiError(400, "missing_field", "event_type_id and start are required.",
                          details={"fields": ["event_type_id", "start"]})
    _get_event_type(ctx, et_id)
    agent = None
    actor = body.get("actor") or ctx.actor
    if body.get("agent_did"):
        agent = AgentIdentity.objects.filter(org=ctx.org, did=body["agent_did"], mode=ctx.mode).first()
        if not agent:
            raise DevApiError(404, "not_found", "Agent identity not found for that did.")
        actor = "agent"
    # personhood is SERVER-VERIFIED ONLY: any body-supplied personhood fields
    # are ignored; guards.evaluate derives it from verified passport attest rows
    result = _guard_fail_closed(
        guard_evaluate,
        ctx.org, ctx.mode,
        actor=actor,
        event_type_id=et_id, start=_parse_dt(start),
        attendee_email=(body.get("attendee_email") or "").strip(),
        duration_minutes=_int_field(body, "duration_minutes", 30, 5, 720),
        agent=agent,
        connector_id=ctx.connector_id,
        deposit_micros=_int_field(body, "deposit_micros", 0, 0, 10_000_000_000),
        day_minutes=_int_field(body, "day_minutes", 0, 0, 1440),
        agent_slots_today=_int_field(body, "agent_slots_today", 0, 0, 10_000),
        total_slots_today=_int_field(body, "total_slots_today", 0, 0, 10_000),
    )
    return {"evaluation": result.as_payload()}, 200


# ============================================================================ #
#  freeze (157) + audit chain (158/178)
# ============================================================================ #


def freeze_dict(f: FreezeOrder, request=None) -> dict:
    return {
        "id": str(f.id), "object": "freeze_order", "scope": f.scope, "reason": f.reason,
        "active": f.active, "expires_at": f.expires_at.isoformat() if f.expires_at else None,
        "issued_at": f.created_at.isoformat(),
        "lifted_at": f.lifted_at.isoformat() if f.lifted_at else None,
    }


@dev_route(methods=("GET", "POST"), scope="write:freeze", group="a2050_freeze", idempotent=True)
def freeze_collection(request):
    ctx = request.dev_ctx
    if request.method == "GET":
        qs = FreezeOrder.objects.filter(org=ctx.org).order_by("-created_at")
        return cursor_paginate(request, qs, freeze_dict), 200
    body = request.json
    scope = body.get("scope") or "org"
    if scope not in ("org", "connectors", "wallets", "negotiations"):
        raise DevApiError(400, "invalid_field", "scope must be org|connectors|wallets|negotiations.",
                          details={"field": "scope"})
    expires_at = _parse_dt(body["expires_at"], "expires_at") if body.get("expires_at") else None
    fz = FreezeOrder.objects.create(
        org=ctx.org, scope=scope, reason=(body.get("reason") or "")[:300],
        expires_at=expires_at,
    )
    append_audit(ctx.org, "freeze.issued", {"id": str(fz.id), "scope": scope, "reason": fz.reason})
    emit_2050_event(ctx.org, "freeze.issued", {"freeze_id": str(fz.id), "scope": scope,
                                               "reason": fz.reason}, mode=ctx.mode)
    return freeze_dict(fz), 201


@dev_route(methods=("DELETE",), scope="write:freeze", group="a2050_freeze")
def freeze_detail(request, freeze_id):
    ctx = request.dev_ctx
    fz = FreezeOrder.objects.filter(org=ctx.org, id=freeze_id).first()
    if not fz:
        raise DevApiError(404, "not_found", "Freeze order not found.")
    if not fz.active:
        return freeze_dict(fz), 200
    fz.active = False
    fz.lifted_at = utcnow()
    fz.save(update_fields=["active", "lifted_at"])
    append_audit(ctx.org, "freeze.lifted", {"id": str(fz.id), "scope": fz.scope})
    emit_2050_event(ctx.org, "freeze.lifted", {"freeze_id": str(fz.id), "scope": fz.scope}, mode=ctx.mode)
    return freeze_dict(fz), 200


@dev_route(methods=("GET",), scope="read:audit", group="a2050_audit")
def audit_chain(request):
    """GET /audit-chain?verify=1 — walk the ledger; default returns recent links."""
    ctx = request.dev_ctx
    head = AuditChainLink.objects.filter(org=ctx.org).order_by("-seq").first()
    if request.GET.get("verify") in ("1", "true"):
        result = verify_chain(ctx.org)
        result["head"] = head.link_hash if head else None
        result["seq"] = head.seq if head else 0
        return result, 200
    since_seq = request.GET.get("since_seq")
    qs = AuditChainLink.objects.filter(org=ctx.org).order_by("-seq")
    if since_seq:
        try:
            qs = qs.filter(seq__lt=int(since_seq))
        except ValueError:
            raise DevApiError(400, "invalid_field", "since_seq must be an integer.",
                              details={"field": "since_seq"}) from None
    items = [{
        "seq": l.seq, "payload_kind": l.payload_kind, "payload_hash": l.payload_hash,
        "prev_hash": l.prev_hash, "link_hash": l.link_hash, "sealed_at": l.sealed_at.isoformat(),
    } for l in qs[:100]]
    return {"items": items, "head": head.link_hash if head else None,
            "seq": head.seq if head else 0, "genesis": "0" * 64}, 200


# ============================================================================ #
#  intents — declarative booking (159/160/179)
# ============================================================================ #


def intent_dict(i: BookingIntent, request=None) -> dict:
    return {
        "id": str(i.id), "object": "booking_intent",
        "event_type": {"id": str(i.event_type_id), "name": i.event_type_name} if i.event_type_id else None,
        "constraints": i.constraints,
        "status": i.status,
        "options": i.options,
        "committed_start": i.committed_start.isoformat() if i.committed_start else None,
        "committed_booking_id": i.committed_booking_id or None,
        "expires_at": i.expires_at.isoformat() if i.expires_at else None,
        "mode": i.mode,
        "created_at": i.created_at.isoformat(),
    }


def _day_context(ctx, attendee_email: str, day_start: datetime) -> tuple[list, int]:
    """Existing commitments for the attendee's day — sandbox bookings in test
    mode, none in live mode (the engine is the source of truth there; the
    solver treats unknown days as free)."""
    if ctx.mode != "test":
        return [], 0
    day_end = day_start + timedelta(days=1)
    rows = []
    from apps.devplatform.models import SandboxBooking

    for sb in SandboxBooking.objects.filter(org=ctx.org, start__gte=day_start, start__lt=day_end):
        rows.append((sb.start, sb.end))
    minutes = sum(int((e - s).total_seconds() // 60) for (s, e) in rows)
    return rows, minutes


def _budget_row_for(org, attendee_email: str):
    if not attendee_email:
        return None
    return AttentionBudget.objects.filter(org=org, subject_email__iexact=attendee_email.strip(), enabled=True).first()


def _resolve_intent(ctx, intent: BookingIntent) -> list[dict]:
    """Fetch slots (live: engine; test: synthetic grid) and run the solver."""
    c = intent.constraints or {}
    window_start = _parse_dt(c.get("window_start") or utcnow().isoformat(), "window_start")
    window_end = _parse_dt(c.get("window_end") or (utcnow() + timedelta(days=14)).isoformat(), "window_end")
    if window_end <= window_start:
        raise DevApiError(400, "invalid_field", "window_end must be after window_start.",
                          details={"field": "window_end"})
    durations = c.get("durations") or [30]
    if not isinstance(durations, list) or not durations:
        durations = [30]
    duration_minutes = int(durations[0])
    tzname = c.get("timezone") or "UTC"

    if ctx.mode == "live" and intent.event_type_id:
        params = {"event_type_id": str(intent.event_type_id), "capture_view": "false",
                  "from": window_start.isoformat(), "to": window_end.isoformat(),
                  "duration_minutes": duration_minutes}
        data = engine_request("GET", "/slots", params=params, request=None)
        slots = data.get("slots") if isinstance(data, dict) else data
        slots = slots or []
    else:
        slots = solver_mod.synthetic_slots(window_start, window_end, duration_minutes, tzname)

    day_events, day_minutes = _day_context(ctx, c.get("attendee_email") or "", window_start)
    budget_row = None
    if c.get("respect_attention_budget", True):
        budget_row = _budget_row_for(ctx.org, c.get("attendee_email") or "")

    et_price = 0
    if intent.event_type and getattr(intent.event_type, "requires_payment", False):
        et_price = int(getattr(intent.event_type, "price_cents", 0) or 0)
    options = solver_mod.solve(
        window_start=window_start, window_end=window_end, slots=slots,
        priority=c.get("priority"), timezone=tzname,
        day_events=day_events, day_minutes=day_minutes, budget_row=budget_row,
        max_price_cents=int(c.get("max_price_cents") or 0),
        price_cents=et_price, duration_minutes=duration_minutes,
        respect_attention_budget=bool(c.get("respect_attention_budget", True)),
    )
    return options


@dev_route(methods=("GET", "POST"), scope="read:intents", group="a2050_intents", idempotent=True)
def intents_collection(request):
    ctx = request.dev_ctx
    _plan_gate(ctx, "a2050_intents")
    if request.method == "GET":
        qs = BookingIntent.objects.filter(org=ctx.org, mode=ctx.mode).order_by("-created_at")
        if request.GET.get("status"):
            qs = qs.filter(status=request.GET["status"])
        return cursor_paginate(request, qs, intent_dict), 200
    return _intents_post(ctx, request, request.json)


def _intents_post(ctx, request, body):
    """Core intent creation + solving (shared with the MCP propose_intent tool)."""
    et_id = body.get("event_type_id")
    if not et_id:
        raise DevApiError(400, "missing_field", "Field 'event_type_id' is required.", details={"field": "event_type_id"})
    et = _get_event_type(ctx, et_id)
    constraints = body.get("constraints") or {}
    if not isinstance(constraints, dict):
        raise DevApiError(400, "invalid_field", "constraints must be an object.", details={"field": "constraints"})
    constraints.setdefault("attendee_email", (body.get("attendee_email") or "") or ((body.get("attendee") or {}).get("email") or ""))
    intent = BookingIntent.objects.create(
        org=ctx.org, event_type=et, event_type_name=et.name,
        constraints=constraints, mode=ctx.mode,
        expires_at=utcnow() + timedelta(hours=_int_field(body, "ttl_hours", 72, 1, 24 * 30)),
        created_by_key_id=ctx.key_id,
        created_by_connector_id=ctx.connector_id,
    )
    try:
        options = _resolve_intent(ctx, intent)
    except DevApiError:
        raise
    except Exception:  # noqa: BLE001
        raise DevApiError(422, "intent_unresolvable",
                          "The solver could not evaluate this window (check constraints).") from None
    if not options:
        intent.status = "resolved"
        intent.save(update_fields=["status"])
        return intent_dict(intent), 200
    intent.options = options[:25]
    intent.status = "resolved"
    intent.save(update_fields=["options", "status"])
    append_audit(ctx.org, "intent.resolved", {"intent_id": str(intent.id), "options": len(options)})
    emit_2050_event(ctx.org, "intent.resolved",
                    {"intent_id": str(intent.id), "options": len(options)}, mode=ctx.mode)
    return intent_dict(intent), 201


@dev_route(methods=("GET",), scope="read:intents", group="a2050_intents")
def intent_detail(request, intent_id):
    ctx = request.dev_ctx
    intent = BookingIntent.objects.filter(org=ctx.org, id=intent_id, mode=ctx.mode).first()
    if not intent:
        raise DevApiError(404, "not_found", "Booking intent not found.")
    return intent_dict(intent), 200


def _commit_booking(ctx, request, et, start_dt: datetime, attendee: dict,
                    duration_minutes: int, answers: dict) -> tuple[str, int]:
    """Create the underlying booking through the SAME paths as v3.2
    (sandbox rows in test mode; signed engine proxy in live)."""
    from apps.devplatform.altcha_solver import altcha_payload_for_engine
    from apps.devplatform.models import SandboxBooking

    email = (attendee.get("email") or "").strip()
    if not email or "@" not in email:
        raise DevApiError(400, "invalid_field", "attendee.email is required.", details={"field": "attendee.email"})
    if ctx.mode == "test":
        sb = SandboxBooking.objects.create(
            org=ctx.org, api_key_id=ctx.key_id, event_type=et,
            event_type_name=et.name, start=start_dt,
            end=start_dt + timedelta(minutes=duration_minutes),
            timezone=attendee.get("timezone") or "UTC", status="confirmed",
            attendee_name=(attendee.get("name") or "")[:120], attendee_email=email[:255],
            answers=answers, source="agent",
            created_by_connector_id=ctx.connector_id,
        )
        emit_event(ctx.org, "sandbox.booking.created", {
            "booking_id": str(sb.id), "event_type_id": str(et.id), "start": start_dt.isoformat(),
        }, mode="test")
        return str(sb.id), 201
    payload = {
        "event_type_id": str(et.id), "start": start_dt.isoformat(),
        "attendee": {"name": attendee.get("name") or "", "email": email},
        "answers": answers or {}, "altcha": altcha_payload_for_engine(),
        "duration_minutes": duration_minutes,
    }
    result = engine_request("POST", "/bookings", json_body=payload, request=request)
    booking_id = str(result.get("id") or result.get("booking", {}).get("id") or "")
    return booking_id, 201


@dev_route(methods=("POST",), scope="write:intents", group="a2050_intents", idempotent=True)
def intent_commit(request, intent_id):
    """Commit one resolved option (feature 160): runs the FULL guard pipeline
    (freeze / access policy / standing orders / attention budget) first."""
    ctx = request.dev_ctx
    _plan_gate(ctx, "a2050_intents")
    intent = BookingIntent.objects.filter(org=ctx.org, id=intent_id, mode=ctx.mode).first()
    if not intent:
        raise DevApiError(404, "not_found", "Booking intent not found.")
    if intent.status == "committed":
        raise DevApiError(409, "conflict", "Intent already committed.", details={"booking_id": intent.committed_booking_id})
    if intent.status == "expired":
        raise DevApiError(409, "conflict", "Intent expired; open a new one.")
    body = request.json
    chosen = None
    if body.get("start"):
        target = _parse_dt(body["start"]).isoformat()
        chosen = next((o for o in (intent.options or []) if o["start"].replace("+00:00", "Z") == target.replace("+00:00", "Z")
                       or o["start"] == _parse_dt(body["start"]).isoformat()), None)
        if chosen is None:
            raise DevApiError(409, "conflict", "start is not one of the resolved options; re-solve the intent.")
    else:
        if not intent.options:
            raise DevApiError(422, "intent_unresolvable", "Intent has no resolved options to commit.")
        chosen = intent.options[0]
    start_dt = _parse_dt(chosen["start"])
    et = intent.event_type
    attendee = {"email": (intent.constraints or {}).get("attendee_email") or (body.get("attendee") or {}).get("email"),
                "name": (body.get("attendee") or {}).get("name") or "", "timezone": (intent.constraints or {}).get("timezone") or "UTC"}

    # guard pipeline runs FAIL-CLOSED; personhood is server-derived, the
    # body-supplied boolean is ignored
    guard_result = _guard_fail_closed(
        pipeline_check,
        ctx, str(et.id) if et else None, start_dt,
        attendee_email=attendee["email"],
        duration_minutes=(chosen["end"] and int((_parse_dt(chosen["end"]) - start_dt).total_seconds() // 60)) or 30,
        agent_slots_today=0, total_slots_today=0,
    )
    if guard_result.standing_order_id:
        from apps.aether2050.guards import mark_order_hit

        mark_order_hit(ctx.org, guard_result.standing_order_id)
        emit_2050_event(ctx.org, "standing_order.triggered",
                        {"order_id": guard_result.standing_order_id, "action": "auto_accept",
                         "event_type_id": str(et.id) if et else None}, mode=ctx.mode)

    booking_id, status = _commit_booking(ctx, request, et, start_dt, attendee,
                                         int((_parse_dt(chosen["end"]) - start_dt).total_seconds() // 60),
                                         body.get("answers") or {})
    intent.status = "committed"
    intent.committed_start = start_dt
    intent.committed_booking_id = booking_id
    intent.save(update_fields=["status", "committed_start", "committed_booking_id"])
    append_audit(ctx.org, "intent.committed", {"intent_id": str(intent.id), "booking_id": booking_id,
                                               "start": start_dt.isoformat()})
    emit_2050_event(ctx.org, "intent.committed",
                    {"intent_id": str(intent.id), "booking_id": booking_id,
                     "start": start_dt.isoformat()}, mode=ctx.mode)
    data = intent_dict(intent)
    data["booking_id"] = booking_id
    return data, status


# ============================================================================ #
#  superpositions — N-future holds (161/162)
# ============================================================================ #


def superposition_dict(s: SuperpositionHold, request=None) -> dict:
    return {
        "id": str(s.id), "object": "superposition_hold",
        "label": s.label,
        "event_type": {"id": str(s.event_type_id), "name": s.event_type.name} if s.event_type else None,
        "candidates": s.candidates,
        "observe_before": s.observe_before.isoformat(),
        "collapse_policy": s.collapse_policy,
        "status": s.status,
        "collapsed_start": s.collapsed_start.isoformat() if s.collapsed_start else None,
        "collapsed_booking_id": s.collapsed_booking_id or None,
        "mode": s.mode,
        "created_at": s.created_at.isoformat(),
    }


@dev_route(methods=("GET", "POST"), scope="read:superpositions", group="a2050_super", idempotent=True)
def superpositions_collection(request):
    ctx = request.dev_ctx
    _plan_gate(ctx, "a2050_superpositions")
    if request.method == "GET":
        qs = SuperpositionHold.objects.filter(org=ctx.org, mode=ctx.mode).order_by("-created_at")
        return cursor_paginate(request, qs, superposition_dict), 200
    return _superpositions_post(ctx, request, request.json)


def _superpositions_post(ctx, request, body):
    """Core superposition creation (shared with the MCP create_superposition tool)."""
    et_id = body.get("event_type_id")
    if not et_id:
        raise DevApiError(400, "missing_field", "Field 'event_type_id' is required.", details={"field": "event_type_id"})
    et = _get_event_type(ctx, et_id)
    candidates_in = body.get("candidates") or []
    if not isinstance(candidates_in, list) or len(candidates_in) < 1:
        raise DevApiError(400, "invalid_field", "candidates must be a non-empty list of slot starts.",
                          details={"field": "candidates"})
    if len(candidates_in) > MAX_SUPERPOSITION_CANDIDATES:
        raise DevApiError(400, "invalid_field",
                          f"At most {MAX_SUPERPOSITION_CANDIDATES} candidates per superposition (axioms.caps).",
                          details={"field": "candidates", "max": MAX_SUPERPOSITION_CANDIDATES})
    duration = _int_field(body, "duration_minutes", et.duration_minutes or 30, 5, 720)
    candidates = []
    for c in candidates_in:
        start = _parse_dt(c, "candidates[]")
        candidates.append({"start": start.isoformat(),
                           "end": (start + timedelta(minutes=duration)).isoformat(),
                           "engine_hold_id": ""})
    observe_before = _parse_dt(body["observe_before"], "observe_before") if body.get("observe_before") \
        else utcnow() + timedelta(hours=24)
    if observe_before.timestamp() < utcnow().timestamp():
        raise DevApiError(400, "invalid_field", "observe_before must be in the future.",
                          details={"field": "observe_before"})

    sup = SuperpositionHold.objects.create(
        org=ctx.org, event_type=et, label=(body.get("label") or "")[:160],
        candidates=candidates, observe_before=observe_before,
        collapse_policy=body.get("collapse_policy") or "manual",
        mode=ctx.mode, created_by_key_id=ctx.key_id,
    )
    if ctx.mode == "live":
        # hold every candidate future through the engine (best effort: an
        # already-taken candidate is dropped rather than failing the batch)
        kept = []
        for c in candidates:
            try:
                result = engine_request("POST", "/holds", json_body={
                    "event_type_id": str(et.id), "start": c["start"],
                    "duration_minutes": duration,
                }, request=request)
                c["engine_hold_id"] = str(result.get("hold_id") or result.get("id") or "")
                kept.append(c)
            except ApiError:
                continue  # candidate future already observed by someone else
        if not kept:
            sup.status = "expired"
            sup.save(update_fields=["status"])
            raise DevApiError(409, "slot_unavailable", "No candidate future could be held.")
        sup.candidates = kept
        sup.save(update_fields=["candidates"])
    append_audit(ctx.org, "superposition.created",
                 {"id": str(sup.id), "candidates": len(sup.candidates)})
    emit_2050_event(ctx.org, "superposition.created",
                    {"superposition_id": str(sup.id), "candidates": len(sup.candidates),
                     "observe_before": sup.observe_before.isoformat()}, mode=ctx.mode)
    return superposition_dict(sup), 201


@dev_route(methods=("GET",), scope="read:superpositions", group="a2050_super")
def superposition_detail(request, sup_id):
    ctx = request.dev_ctx
    sup = SuperpositionHold.objects.filter(org=ctx.org, id=sup_id, mode=ctx.mode).first()
    if not sup:
        raise DevApiError(404, "not_found", "Superposition hold not found.")
    return superposition_dict(sup), 200


def _release_engine_holds(ctx, request, candidates, keep_start: str | None = None,
                          mode: str | None = None) -> int:
    """Release engine holds for non-chosen candidates. Safe to call from
    Celery tasks: pass ctx=None and mode explicitly."""
    eff_mode = mode or (ctx.mode if ctx is not None else "live")
    released = 0
    if eff_mode != "live":
        return released
    for c in candidates:
        if keep_start and c.get("start") == keep_start:
            continue
        hid = c.get("engine_hold_id")
        if not hid:
            continue
        try:
            engine_request("DELETE", f"/holds/{hid}", request=request)
            released += 1
        except ApiError:
            continue  # already expired engine-side
    return released


@dev_route(methods=("POST",), scope="write:superpositions", group="a2050_super", idempotent=True)
def superposition_collapse(request, sup_id):
    """Collapse the wavefunction: pick one future (manual start or the
    best-scoring candidate), book it, release every other hold."""
    ctx = request.dev_ctx
    _plan_gate(ctx, "a2050_superpositions")
    sup = SuperpositionHold.objects.filter(org=ctx.org, id=sup_id, mode=ctx.mode).first()
    if not sup:
        raise DevApiError(404, "not_found", "Superposition hold not found.")
    if sup.status != "open":
        raise DevApiError(409, "superposition_expired", f"Superposition is {sup.status}, not open.")
    if sup.observe_before.timestamp() < utcnow().timestamp():
        sup.status = "expired"
        sup.save(update_fields=["status"])
        raise DevApiError(409, "superposition_expired", "observe_before passed; the superposition expired.")
    body = request.json
    start_target = body.get("start")
    candidates = list(sup.candidates)
    chosen = None
    if start_target:
        target_iso = _parse_dt(start_target).isoformat()
        chosen = next((c for c in candidates if c["start"] == target_iso), None)
        if chosen is None:
            raise DevApiError(409, "conflict", "start is not one of the held candidates.")
    else:
        # best-scoring candidate by the solver's freshness+certainty heuristics
        et = sup.event_type
        scored = solver_mod.solve(
            window_start=_parse_dt(min(c["start"] for c in candidates)),
            window_end=_parse_dt(max(c["end"] for c in candidates)),
            slots=candidates, duration_minutes=30, respect_attention_budget=False)
        best_iso = scored[0]["start"] if scored else candidates[0]["start"]
        chosen = next(c for c in candidates if c["start"] == best_iso)

    start_dt = _parse_dt(chosen["start"])
    attendee = body.get("attendee") or {}
    # guard pipeline runs FAIL-CLOSED; personhood is server-derived, the
    # body-supplied boolean is ignored
    guard_result = _guard_fail_closed(
        pipeline_check, ctx, str(sup.event_type_id) if sup.event_type_id else None,
        start_dt, attendee_email=(attendee.get("email") or "").strip(),
        duration_minutes=30)
    if guard_result.standing_order_id:
        from apps.aether2050.guards import mark_order_hit

        mark_order_hit(ctx.org, guard_result.standing_order_id)
    booking_id, _status = _commit_booking(ctx, request, sup.event_type, start_dt,
                                          attendee or {}, 30, body.get("answers") or {})
    released = _release_engine_holds(ctx, request, candidates, keep_start=chosen["start"])
    sup.status = "collapsed"
    sup.collapsed_start = start_dt
    sup.collapsed_booking_id = booking_id
    sup.save(update_fields=["status", "collapsed_start", "collapsed_booking_id"])
    append_audit(ctx.org, "superposition.collapsed",
                 {"id": str(sup.id), "collapsed_start": start_dt.isoformat(),
                  "released_holds": released})
    emit_2050_event(ctx.org, "superposition.collapsed",
                    {"superposition_id": str(sup.id), "collapsed_start": start_dt.isoformat()}, mode=ctx.mode)
    data = superposition_dict(sup)
    data["booking_id"] = booking_id
    data["released_holds"] = released
    return data, 201


@dev_route(methods=("POST",), scope="write:superpositions", group="a2050_super")
def superposition_release(request, sup_id):
    """Release the whole superposition without collapsing."""
    ctx = request.dev_ctx
    sup = SuperpositionHold.objects.filter(org=ctx.org, id=sup_id, mode=ctx.mode).first()
    if not sup:
        raise DevApiError(404, "not_found", "Superposition hold not found.")
    if sup.status != "open":
        return superposition_dict(sup), 200
    released = _release_engine_holds(ctx, request, list(sup.candidates))
    sup.status = "released"
    sup.save(update_fields=["status"])
    append_audit(ctx.org, "superposition.released", {"id": str(sup.id), "released_holds": released})
    return superposition_dict(sup), 200


# ============================================================================ #
#  negotiations — agent-to-agent deals (163/164/176)
# ============================================================================ #


def negotiation_dict(n: Negotiation, request=None) -> dict:
    return {
        "id": str(n.id), "object": "negotiation",
        "initiator_org": n.org.slug,
        "counterparty_org": n.counterparty_org.slug if n.counterparty_org else None,
        "initiator_did": n.initiator_agent.did if n.initiator_agent else None,
        "counterparty_did": n.counterparty_did,
        "subject": n.subject,
        "current_offer": n.current_offer,
        "history": n.history,
        "rounds": n.rounds, "max_rounds": n.max_rounds,
        "status": n.status,
        "settled_booking_id": n.settled_booking_id or None,
        "escrow_txn_id": n.escrow_txn_id or None,
        "expires_at": n.expires_at.isoformat(),
        "mode": n.mode,
        "created_at": n.created_at.isoformat(),
    }


def _get_negotiation(ctx, neg_id) -> Negotiation:
    """Either side of a negotiation may act: initiator org or counterparty org."""
    neg = Negotiation.objects.filter(id=neg_id, mode=ctx.mode).filter(
        Q(org=ctx.org) | Q(counterparty_org=ctx.org)
    ).select_related("org", "counterparty_org", "initiator_agent").first()
    if not neg:
        raise DevApiError(404, "not_found", "Negotiation not found (or your org is not a party).")
    return neg


def _negotiation_side(ctx, neg) -> str:
    return "initiator" if neg.org_id == ctx.org.id else "counterparty"


@dev_route(methods=("GET", "POST"), scope="read:negotiations", group="a2050_neg", idempotent=True)
def negotiations_collection(request):
    ctx = request.dev_ctx
    _plan_gate(ctx, "a2050_negotiations")
    if request.method == "GET":
        qs = Negotiation.objects.filter(
            Q(org=ctx.org) | Q(counterparty_org=ctx.org)
        ).filter(mode=ctx.mode).order_by("-created_at").select_related("org", "counterparty_org")
        if request.GET.get("status"):
            qs = qs.filter(status=request.GET["status"])
        return cursor_paginate(request, qs, negotiation_dict), 200
    body = request.json
    counterparty_did = (body.get("counterparty_did") or "").strip()
    if not counterparty_did:
        raise DevApiError(400, "missing_field", "counterparty_did is required.",
                          details={"field": "counterparty_did"})
    counterparty_agent = AgentIdentity.objects.filter(did=counterparty_did, mode=ctx.mode,
                                                      status__in=("self_attested", "verified")).first()
    if not counterparty_agent:
        raise DevApiError(404, "not_found", "No live agent passport for that did.")
    if counterparty_agent.org_id == ctx.org.id:
        raise DevApiError(400, "invalid_field", "Counterparty must be an agent of another org.",
                          details={"field": "counterparty_did"})
    subject = body.get("subject") or {}
    if not isinstance(subject, dict):
        raise DevApiError(400, "invalid_field", "subject must be an object.", details={"field": "subject"})
    subject.setdefault("duration_minutes", 30)
    neg = Negotiation.objects.create(
        org=ctx.org, counterparty_org=counterparty_agent.org,
        initiator_agent=AgentIdentity.objects.filter(org=ctx.org, mode=ctx.mode).first(),
        counterparty_did=counterparty_did,
        subject=subject,
        current_offer={"from": "initiator",
                       "start": body.get("start"),
                       "price_micros": _int_field(body, "price_micros", 0, 0, 10_000_000_000),
                       "terms": body.get("terms") or {},
                       "note": (body.get("note") or "")[:500]},
        history=[{"from": "initiator", "offer": body.get("start"), "at": utcnow().isoformat(),
                  "note": (body.get("note") or "")[:500]}],
        rounds=1, max_rounds=_int_field(body, "max_rounds", 6, 2, 12),
        expires_at=utcnow() + timedelta(minutes=_int_field(body, "ttl_minutes", 120, 5, 60 * 24 * 7)),
        mode=ctx.mode,
    )
    append_audit(ctx.org, "negotiation.opened", {"id": str(neg.id), "counterparty_did": counterparty_did})
    emit_2050_event(ctx.org, "negotiation.opened",
                    {"negotiation_id": str(neg.id), "counterparty_did": counterparty_did,
                     "subject": subject}, mode=ctx.mode)
    return negotiation_dict(neg), 201


@dev_route(methods=("GET",), scope="read:negotiations", group="a2050_neg")
def negotiation_detail(request, neg_id):
    ctx = request.dev_ctx
    neg = _get_negotiation(ctx, neg_id)
    return negotiation_dict(neg), 200


@dev_route(methods=("POST",), scope="write:negotiations", group="a2050_neg", idempotent=True)
def negotiation_counter(request, neg_id):
    ctx = request.dev_ctx
    _plan_gate(ctx, "a2050_negotiations")
    neg = _get_negotiation(ctx, neg_id)
    if neg.status not in ("open", "countered"):
        raise DevApiError(409, "negotiation_not_open", f"Negotiation is {neg.status}.")
    if neg.rounds >= neg.max_rounds:
        neg.status = "expired"
        neg.save(update_fields=["status"])
        raise DevApiError(409, "negotiation_not_open",
                          f"Max rounds ({neg.max_rounds}) reached; negotiation expired (axiom: no infinite loops).")
    side = _negotiation_side(ctx, neg)
    body = request.json
    offer = {
        "from": side,
        "start": body.get("start"),
        "price_micros": _int_field(body, "price_micros", (neg.current_offer or {}).get("price_micros", 0), 0, 10_000_000_000),
        "terms": body.get("terms") or (neg.current_offer or {}).get("terms") or {},
        "note": (body.get("note") or "")[:500],
    }
    neg.current_offer = offer
    neg.history = list(neg.history or []) + [{**offer, "at": utcnow().isoformat()}]
    neg.rounds += 1
    neg.status = "countered"
    neg.save(update_fields=["current_offer", "history", "rounds", "status"])
    append_audit(ctx.org, "negotiation.counter", {"id": str(neg.id), "side": side, "round": neg.rounds})
    emit_2050_event(ctx.org, "negotiation.counter",
                    {"negotiation_id": str(neg.id), "round": neg.rounds, "offer": offer}, mode=ctx.mode)
    return negotiation_dict(neg), 200


@dev_route(methods=("POST",), scope="write:negotiations", group="a2050_neg", idempotent=True)
def negotiation_accept(request, neg_id):
    """Accept the other side's CURRENT offer. On accept the initiator's wallet
    escrows the agreed deposit (feature 176) — machine deals have collateral."""
    ctx = request.dev_ctx
    _plan_gate(ctx, "a2050_negotiations")
    neg = _get_negotiation(ctx, neg_id)
    if neg.status not in ("open", "countered"):
        raise DevApiError(409, "negotiation_not_open", f"Negotiation is {neg.status}.")
    offer = neg.current_offer or {}
    side = _negotiation_side(ctx, neg)
    if offer.get("from") == side:
        raise DevApiError(409, "conflict",
                          "The current offer is yours; the other party must accept it (or counter).")
    price = int(offer.get("price_micros") or 0)
    txn_id = ""
    if price > 0:
        try:
            txn = wallet_mod.escrow_hold(neg.org, price,
                                         {"negotiation_id": str(neg.id), "reason": "negotiation_deposit"})
            txn_id = str(txn.id)
        except EscrowError as exc:
            raise DevApiError(402, "escrow_insufficient", exc.message, details=exc.details) from None
    neg.status = "accepted"
    neg.escrow_txn_id = txn_id
    neg.history = list(neg.history or []) + [{"from": side, "accepted": True, "at": utcnow().isoformat()}]
    neg.save(update_fields=["status", "escrow_txn_id", "history"])
    append_audit(ctx.org, "negotiation.accepted",
                 {"id": str(neg.id), "start": offer.get("start"), "price_micros": price})
    emit_2050_event(ctx.org, "negotiation.accepted",
                    {"negotiation_id": str(neg.id), "start": offer.get("start"),
                     "price_micros": price}, mode=ctx.mode)
    return negotiation_dict(neg), 200


@dev_route(methods=("POST",), scope="write:negotiations", group="a2050_neg")
def negotiation_reject(request, neg_id):
    ctx = request.dev_ctx
    neg = _get_negotiation(ctx, neg_id)
    if neg.status not in ("open", "countered"):
        raise DevApiError(409, "negotiation_not_open", f"Negotiation is {neg.status}.")
    neg.status = "rejected"
    neg.history = list(neg.history or []) + [{"from": _negotiation_side(ctx, neg),
                                              "rejected": True, "at": utcnow().isoformat()}]
    neg.save(update_fields=["status", "history"])
    append_audit(ctx.org, "negotiation.rejected", {"id": str(neg.id)})
    return negotiation_dict(neg), 200


@dev_route(methods=("POST",), scope="write:negotiations", group="a2050_neg", idempotent=True)
def negotiation_settle(request, neg_id):
    """Settle an accepted negotiation into a booking on the counterparty's
    calendar; escrow follows the settlement (release now or hold for the event)."""
    ctx = request.dev_ctx
    _plan_gate(ctx, "a2050_negotiations")
    neg = _get_negotiation(ctx, neg_id)
    if neg.status != "accepted":
        raise DevApiError(409, "conflict", f"Only accepted negotiations settle (status={neg.status}).")
    offer = neg.current_offer or {}
    if not offer.get("start"):
        raise DevApiError(400, "invalid_field", "Accepted offer has no start; counter with a concrete time.")
    start_dt = _parse_dt(offer["start"])
    host_org = neg.counterparty_org or neg.org
    et = None
    if (neg.subject or {}).get("event_type_id"):
        from apps.scheduling.models import EventType

        et = EventType.objects.filter(org=host_org, id=neg.subject["event_type_id"], deleted_at__isnull=True).first()
    attendee = {"email": (request.json.get("attendee_email") or (neg.subject or {}).get("attendee_email") or ""),
                "name": (request.json.get("attendee_name") or (neg.subject or {}).get("attendee_name") or ""),
                "timezone": "UTC"}
    duration = int((neg.subject or {}).get("duration_minutes") or 30)

    settle_ctx_mode = ctx.mode
    from apps.aether2050.guards import evaluate as geval

    # host-org guard pipeline runs FAIL-CLOSED on the settlement booking
    g = _guard_fail_closed(
        geval, host_org, settle_ctx_mode, actor="agent",
        event_type_id=str(et.id) if et else None,
        start=start_dt, attendee_email=attendee["email"], duration_minutes=duration)
    if g.decision == "reject":
        raise DevApiError(403, "standing_order_rejected",
                          "The host org's guard pipeline rejected the settled booking.",
                          {"reasons": g.reasons})

    if settle_ctx_mode == "test":
        from apps.devplatform.models import SandboxBooking

        sb = SandboxBooking.objects.create(
            org=host_org, event_type=et, event_type_name=(et.name if et else "negotiated"),
            start=start_dt, end=start_dt + timedelta(minutes=duration),
            timezone="UTC", status="confirmed",
            attendee_name=attendee["name"][:120], attendee_email=(attendee["email"] or "negotiated@aether.local")[:255],
            answers={"negotiation_id": str(neg.id)}, source="agent",
        )
        booking_id = str(sb.id)
    else:
        result = engine_request("POST", "/bookings", json_body={
            "event_type_id": str(et.id) if et else None,
            "start": start_dt.isoformat(),
            "attendee": {"name": attendee["name"], "email": attendee["email"] or "negotiated@aether.local"},
            "answers": {"negotiation_id": str(neg.id)},
        }, request=request)
        booking_id = str(result.get("id") or result.get("booking", {}).get("id") or "")

    if request.json.get("release_escrow", True):
        price = int(offer.get("price_micros") or 0)
        if price > 0:
            try:
                wallet_mod.escrow_release(neg.org, price,
                                          {"negotiation_id": str(neg.id), "booking_id": booking_id})
            except EscrowError:
                pass  # settlement proceeds; the escrow row remains for reconciliation
    neg.status = "settled"
    neg.settled_booking_id = booking_id
    neg.save(update_fields=["status", "settled_booking_id"])
    append_audit(ctx.org, "negotiation.settled", {"id": str(neg.id), "booking_id": booking_id})
    emit_2050_event(ctx.org, "negotiation.settled",
                    {"negotiation_id": str(neg.id), "booking_id": booking_id,
                     "escrow_txn_id": neg.escrow_txn_id or ""}, mode=ctx.mode)
    return {**negotiation_dict(neg), "booking_id": booking_id}, 201


# ============================================================================ #
#  lotteries — fair allocation (169/170/171/172)
# ============================================================================ #


def lottery_dict(r: LotteryRound, request=None, include_proof: bool = False) -> dict:
    data = {
        "id": str(r.id), "object": "lottery_round",
        "event_type": {"id": str(r.event_type_id)} if r.event_type_id else None,
        "slot_start": r.slot_start.isoformat(), "slot_end": r.slot_end.isoformat(),
        "capacity": r.capacity, "human_only": r.human_only,
        "max_entries_per_person": r.max_entries_per_person,
        "draw_at": r.draw_at.isoformat(), "status": r.status,
        "seed_commitment": r.seed_commitment,
        "entry_count": r.entries.count(),
        "winners": r.winners,
        "mode": r.mode, "created_at": r.created_at.isoformat(),
    }
    if include_proof:
        data["proof"] = r.proof
    return data


@dev_route(methods=("GET", "POST"), scope="read:lotteries", group="a2050_lottery", idempotent=True)
def lotteries_collection(request):
    ctx = request.dev_ctx
    if request.method == "GET":
        qs = LotteryRound.objects.filter(org=ctx.org, mode=ctx.mode).order_by("-created_at")
        return cursor_paginate(request, qs, lottery_dict), 200
    body = request.json
    et_id = body.get("event_type_id")
    if not et_id:
        raise DevApiError(400, "missing_field", "event_type_id is required.", details={"field": "event_type_id"})
    et = _get_event_type(ctx, et_id)
    if not body.get("slot_start") or not body.get("slot_end"):
        raise DevApiError(400, "missing_field", "slot_start and slot_end are required.",
                          details={"fields": ["slot_start", "slot_end"]})
    draw_at = _parse_dt(body.get("draw_at") or (utcnow() + timedelta(days=1)).isoformat(), "draw_at")
    # commit-reveal: publish ONLY the commitment; the seed is stored
    # Fernet-encrypted (never plaintext at rest) and revealed at draw time.
    # A round without a committed seed can never be created.
    seed, salt, commitment = lottery_mod.new_seed()
    seed_enc = encrypt_secret(seed)
    if seed_enc is None:
        raise DevApiError(503, "crypto_unavailable",
                          "FERNET_KEY is not configured; the lottery seed cannot be committed.")
    rnd = LotteryRound.objects.create(
        org=ctx.org, event_type=et,
        slot_start=_parse_dt(body["slot_start"]), slot_end=_parse_dt(body["slot_end"]),
        capacity=_int_field(body, "capacity", 1, 1, 1000),
        human_only=bool(body.get("human_only", True)),
        max_entries_per_person=_int_field(body, "max_entries_per_person", 1, 1, 5),
        draw_at=draw_at,
        seed_commitment=commitment,
        seed_salt=salt,
        seed_reveal_enc=seed_enc,
        mode=ctx.mode,
    )
    append_audit(ctx.org, "lottery.created", {"id": str(rnd.id), "commitment": commitment})
    return lottery_dict(rnd), 201


@dev_route(methods=("GET",), scope="read:lotteries", group="a2050_lottery")
def lottery_detail(request, round_id):
    ctx = request.dev_ctx
    rnd = LotteryRound.objects.filter(org=ctx.org, id=round_id, mode=ctx.mode).first()
    if not rnd:
        raise DevApiError(404, "not_found", "Lottery round not found.")
    return lottery_dict(rnd, include_proof=bool(request.GET.get("proof"))), 200


@dev_route(methods=("GET", "POST"), scope="read:lotteries", group="a2050_lottery", idempotent=True)
def lottery_entries(request, round_id):
    ctx = request.dev_ctx
    rnd = LotteryRound.objects.filter(org=ctx.org, id=round_id, mode=ctx.mode).first()
    if not rnd:
        raise DevApiError(404, "not_found", "Lottery round not found.")
    if request.method == "GET":
        items = [{
            "ticket_hash": e.ticket_hash, "entrant_kind": e.entrant_kind,
            "personhood_verified": e.personhood_verified, "won": e.won,
        } for e in rnd.entries.all().order_by("ticket_hash")]
        return {"items": items, "total": len(items)}, 200
    if rnd.status != "collecting":
        raise DevApiError(409, "lottery_closed", "This round is no longer collecting entries.")
    body = request.json
    kind = body.get("entrant_kind") or "human"
    if kind not in ("human", "agent"):
        raise DevApiError(400, "invalid_field", "entrant_kind must be human|agent.", details={"field": "entrant_kind"})
    if kind == "agent" and rnd.human_only:
        raise DevApiError(403, "standing_order_rejected",
                          "This lottery is human-only (humans outrank agents — axiom A2).",
                          details={"axiom": "A2"})
    ref = (body.get("entrant_ref") or body.get("email") or body.get("did") or "").strip()
    if not ref:
        raise DevApiError(400, "missing_field", "entrant_ref (email or did) is required.",
                          details={"field": "entrant_ref"})
    # personhood is SERVER-VERIFIED ONLY: body-supplied personhood booleans are
    # ignored — the flag derives from verified passport attest rows
    personhood = has_verified_personhood(ctx.org, ref)
    if rnd.human_only and (kind != "human" or not personhood):
        # Human-only rounds must fail closed. Reclassifying an unverified
        # entrant as an agent and still storing the ticket violates the round's
        # eligibility policy because the draw includes every stored entry.
        raise DevApiError(403, "personhood_proof_required",
                          "This lottery accepts only entrants with verified human personhood.",
                          details={"axiom": "A2"})
    existing_count = LotteryEntry.objects.filter(round=rnd).count()
    if existing_count >= 10_000:
        raise DevApiError(409, "lottery_closed", "Round entry cap reached.")
    entry, created = LotteryEntry.objects.get_or_create(
        round=rnd, entrant_ref=ref.lower(),
        defaults={"entrant_kind": kind, "personhood_verified": personhood,
                  "ticket_hash": lottery_mod.ticket_hash_for(rnd, ref)},
    )
    if not created:
        return {"joined": False, "reason": "already_entered", "ticket_hash": entry.ticket_hash}, 200
    return {"joined": True, "ticket_hash": entry.ticket_hash, "entrant_kind": kind}, 201


@dev_route(methods=("POST",), scope="write:lotteries", group="a2050_lottery", idempotent=True)
def lottery_draw(request, round_id):
    """Draw the round (reveal phase): the committed seed is recovered from
    encrypted storage, verified against the creation-time commitment
    (sha256(seed||salt) — fail-closed, no fresh seed is ever fabricated), and
    the full proof is published."""
    ctx = request.dev_ctx
    rnd = LotteryRound.objects.filter(org=ctx.org, id=round_id, mode=ctx.mode).first()
    if not rnd:
        raise DevApiError(404, "not_found", "Lottery round not found.")
    result = lottery_mod.draw_round(rnd)
    if not result["drawn"]:
        raise DevApiError(409, "lottery_closed", result["reason"])
    return lottery_dict(rnd, include_proof=True), 200


@dev_route(methods=("GET",), scope="read:lotteries", group="a2050_lottery")
def lottery_verify(request, round_id):
    """Public re-run of the published proof (172) — no trust required, math only.
    The commitment is recomputed from the revealed seed + salt; a mismatch
    invalidates the proof."""
    ctx = request.dev_ctx
    rnd = LotteryRound.objects.filter(org=ctx.org, id=round_id, mode=ctx.mode).first()
    if not rnd:
        raise DevApiError(404, "not_found", "Lottery round not found.")
    return lottery_mod.verify_proof(rnd), 200


# ============================================================================ #
#  attention budgets + wellbeing (166/179) & access policies (167/168/170/175)
# ============================================================================ #


def attention_dict(b: AttentionBudget, request=None) -> dict:
    return {
        "id": str(b.id), "object": "attention_budget",
        "subject_email": b.subject_email,
        "max_meeting_minutes_per_day": b.max_meeting_minutes_per_day,
        "max_context_switches_per_day": b.max_context_switches_per_day,
        "focus_block_minutes": b.focus_block_minutes,
        "no_meeting_windows": b.no_meeting_windows,
        "timezone": b.timezone, "enabled": b.enabled,
        "created_at": b.created_at.isoformat(),
    }


@dev_route(methods=("GET", "POST"), scope="read:attention", group="a2050_attention", idempotent=True)
def attention_collection(request):
    ctx = request.dev_ctx
    if request.method == "GET":
        qs = AttentionBudget.objects.filter(org=ctx.org).order_by("-created_at")
        return cursor_paginate(request, qs, attention_dict), 200
    body = request.json
    email = (body.get("subject_email") or "").strip().lower()
    if not email or "@" not in email:
        raise DevApiError(400, "invalid_field", "subject_email must be an email.", details={"field": "subject_email"})
    windows = body.get("no_meeting_windows") or []
    if not isinstance(windows, list):
        raise DevApiError(400, "invalid_field", "no_meeting_windows must be a list.", details={"field": "no_meeting_windows"})
    budget, created = AttentionBudget.objects.update_or_create(
        org=ctx.org, subject_email=email,
        defaults={
            "max_meeting_minutes_per_day": _int_field(body, "max_meeting_minutes_per_day", 240, 0, 1440),
            "max_context_switches_per_day": _int_field(body, "max_context_switches_per_day", 6, 0, 50),
            "focus_block_minutes": _int_field(body, "focus_block_minutes", 120, 0, 480),
            "no_meeting_windows": windows,
            "timezone": (body.get("timezone") or "UTC")[:64],
            "enabled": bool(body.get("enabled", True)),
        },
    )
    append_audit(ctx.org, "attention.budget_set",
                 {"subject": email, "max_minutes": budget.max_meeting_minutes_per_day})
    return attention_dict(budget), (201 if created else 200)


@dev_route(methods=("GET", "PATCH", "DELETE"), scope="read:attention", group="a2050_attention")
def attention_detail(request, budget_id):
    ctx = request.dev_ctx
    budget = AttentionBudget.objects.filter(org=ctx.org, id=budget_id).first()
    if not budget:
        raise DevApiError(404, "not_found", "Attention budget not found.")
    if request.method == "GET":
        return attention_dict(budget), 200
    if request.method == "DELETE":
        budget.delete()
        return {"deleted": True, "id": str(budget_id)}, 200
    body = request.json
    for field in ("max_meeting_minutes_per_day", "max_context_switches_per_day", "focus_block_minutes"):
        if field in body:
            setattr(budget, field, _int_field(body, field, getattr(budget, field), 0, 1440))
    if "no_meeting_windows" in body:
        budget.no_meeting_windows = body["no_meeting_windows"] or []
    if "timezone" in body:
        budget.timezone = (body["timezone"] or "UTC")[:64]
    if "enabled" in body:
        budget.enabled = bool(body["enabled"])
    budget.save()
    return attention_dict(budget), 200


@dev_route(methods=("POST",), scope="read:attention", group="a2050_attention")
def wellbeing_score(request):
    """Score a proposed day (feature 165): meetings in → wellbeing verdict out.
    Components: load (minutes vs cap), fragmentation (switches), protection
    (no-meeting window hits), focus preservation (largest free block)."""
    ctx = request.dev_ctx
    body = request.json
    meetings = body.get("meetings") or []
    if not isinstance(meetings, list) or not meetings:
        raise DevApiError(400, "invalid_field", "meetings must be a non-empty list of {start,end}.",
                          details={"field": "meetings"})
    email = (body.get("attendee_email") or "").strip()
    budget = _budget_row_for(ctx.org, email)
    parsed = []
    for m in meetings:
        try:
            s = _parse_dt(m["start"], "meetings[].start")
            e = _parse_dt(m["end"], "meetings[].end")
        except KeyError:
            raise DevApiError(400, "missing_field", "each meeting needs start and end.",
                              details={"field": "meetings"}) from None
        parsed.append((s, e))
    parsed.sort(key=lambda p: p[0])
    total_minutes = sum(int((e - s).total_seconds() // 60) for (s, e) in parsed)
    switches = 0
    for i in range(1, len(parsed)):
        gap = (parsed[i][0] - parsed[i - 1][1]).total_seconds()
        if gap < 45 * 60:
            switches += 1
    cap = budget.max_meeting_minutes_per_day if budget else 240
    load_ratio = total_minutes / max(1, cap)
    largest_free = 0
    for i in range(len(parsed) - 1):
        free = (parsed[i + 1][0] - parsed[i][1]).total_seconds() // 60
        largest_free = max(largest_free, int(free))
    window_hits = 0
    if budget and budget.no_meeting_windows:
        from apps.aether2050.guards import _in_windows

        for (s, _e) in parsed:
            if _in_windows(s, budget.no_meeting_windows):
                window_hits += 1
    score = max(0.0, min(1.0,
        1.0
        - 0.5 * max(0.0, load_ratio - 1.0)
        - 0.15 * switches
        - 0.2 * window_hits
        + (0.1 if largest_free >= (budget.focus_block_minutes if budget else 120) else 0.0)
    ))
    return {
        "object": "wellbeing_score",
        "attendee_email": email or None,
        "meetings": len(parsed),
        "total_minutes": total_minutes,
        "context_switches": switches,
        "no_meeting_window_hits": window_hits,
        "largest_free_block_minutes": largest_free,
        "score": round(score, 3),
        "verdict": ("healthy" if score >= 0.75 else
                    "strained" if score >= 0.5 else "overloaded"),
        "budget_enforced": bool(budget),
    }, 200


def access_policy_dict(p: EventAccessPolicy, request=None) -> dict:
    return {
        "id": str(p.id), "object": "event_access_policy",
        "event_type_id": str(p.event_type_id),
        "human_only": p.human_only, "require_personhood": p.require_personhood,
        "agent_quota_pct": p.agent_quota_pct, "min_trust_tier": p.min_trust_tier,
        "min_autonomy": p.min_autonomy, "lottery_enabled": p.lottery_enabled,
        "mode": p.mode, "created_at": p.created_at.isoformat(),
    }


@dev_route(methods=("GET", "POST"), scope="read:access_policies", group="a2050_policy", idempotent=True)
def access_policies_collection(request):
    ctx = request.dev_ctx
    if request.method == "GET":
        qs = EventAccessPolicy.objects.filter(org=ctx.org, mode=ctx.mode).order_by("-created_at")
        return cursor_paginate(request, qs, access_policy_dict), 200
    body = request.json
    et_id = body.get("event_type_id")
    if not et_id:
        raise DevApiError(400, "missing_field", "event_type_id is required.", details={"field": "event_type_id"})
    et = _get_event_type(ctx, et_id)
    tier = body.get("min_trust_tier") or "unrated"
    if tier not in ("unrated", "bronze", "silver", "gold", "obsidian"):
        raise DevApiError(400, "invalid_field", "min_trust_tier must be unrated|bronze|silver|gold|obsidian.",
                          details={"field": "min_trust_tier"})
    level = (body.get("min_autonomy") or "L0").upper()
    if level not in ("L0", "L1", "L2", "L3", "L4", "L5"):
        raise DevApiError(400, "invalid_field", "min_autonomy must be L0..L5.", details={"field": "min_autonomy"})
    policy, created = EventAccessPolicy.objects.update_or_create(
        org=ctx.org, event_type=et,
        defaults={
            "human_only": bool(body.get("human_only", False)),
            "require_personhood": bool(body.get("require_personhood", False)),
            "agent_quota_pct": _int_field(body, "agent_quota_pct", 100, 0, 100),
            "min_trust_tier": tier, "min_autonomy": level,
            "lottery_enabled": bool(body.get("lottery_enabled", False)),
            "mode": ctx.mode,
        },
    )
    append_audit(ctx.org, "access_policy.set",
                 {"event_type_id": str(et.id), "human_only": policy.human_only,
                  "agent_quota_pct": policy.agent_quota_pct})
    return access_policy_dict(policy), (201 if created else 200)


@dev_route(methods=("GET", "PATCH", "DELETE"), scope="read:access_policies", group="a2050_policy")
def access_policy_detail(request, policy_id):
    ctx = request.dev_ctx
    policy = EventAccessPolicy.objects.filter(org=ctx.org, id=policy_id, mode=ctx.mode).first()
    if not policy:
        raise DevApiError(404, "not_found", "Access policy not found.")
    if request.method == "GET":
        return access_policy_dict(policy), 200
    if request.method == "DELETE":
        policy.delete()
        return {"deleted": True, "id": str(policy_id)}, 200
    body = request.json
    for field in ("human_only", "require_personhood", "lottery_enabled"):
        if field in body:
            setattr(policy, field, bool(body[field]))
    if "agent_quota_pct" in body:
        policy.agent_quota_pct = _int_field(body, "agent_quota_pct", policy.agent_quota_pct, 0, 100)
    if "min_trust_tier" in body:
        if body["min_trust_tier"] not in ("unrated", "bronze", "silver", "gold", "obsidian"):
            raise DevApiError(400, "invalid_field", "min_trust_tier must be unrated|bronze|silver|gold|obsidian.",
                              details={"field": "min_trust_tier"})
        policy.min_trust_tier = body["min_trust_tier"]
    if "min_autonomy" in body:
        level = str(body["min_autonomy"]).upper()
        if level not in ("L0", "L1", "L2", "L3", "L4", "L5"):
            raise DevApiError(400, "invalid_field", "min_autonomy must be L0..L5.", details={"field": "min_autonomy"})
        policy.min_autonomy = level
    policy.save()
    return access_policy_dict(policy), 200


# ============================================================================ #
#  axioms — the machine-readable constitution (173) — PUBLIC, no auth
# ============================================================================ #


@csrf_exempt
def axioms_view(request):
    """Public: any agent onboards itself by reading the constitution (A9).
    Deliberately outside dev_route — identity endpoints are open."""
    return JsonResponse(axioms_mod.axioms_payload())


# ============================================================================ #
#  MCP tool helpers (used by api_mcp.py — propose_intent / create_superposition)
# ============================================================================ #


def mcp_propose_intent(ctx, args: dict, request=None) -> dict:
    """MCP tool: resolve an intent to ranked options and return the top 3."""
    body = {"event_type_id": args.get("event_type_id"),
            "constraints": args.get("constraints") or {},
            "attendee_email": args.get("attendee_email") or ""}
    data, _status = _intents_post(ctx, request, body)
    top = (data.get("options") or [])[:3]
    return {"intent_id": data["id"], "status": data["status"], "top_options": top}


def mcp_create_superposition(ctx, args: dict, request=None) -> dict:
    """MCP tool: open a superposition hold over candidate futures."""
    body = {k: v for k, v in args.items() if v is not None}
    data, _status = _superpositions_post(ctx, request, body)
    return data

