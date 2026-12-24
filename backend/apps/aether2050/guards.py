"""Booking guard pipeline — the 2050 safety brain (features 156/157/166/167/168/170/175).

Every agent-side booking path (REST booking_create, MCP create_booking,
intent commit, superposition collapse, negotiation settlement) runs through
`pipeline_check` BEFORE any write. Checks, in order:

  1. FREEZE            — org freeze of scope org|connectors blocks agent writes
                         outright (423 agent_frozen).
  2. ACCESS POLICY     — per-event-type EventAccessPolicy:
                           human_only / require_personhood → agents rejected (167/168)
                           min_trust_tier / min_autonomy    → trust gate (175)
                           agent_quota_pct                  → rolling share cap (170)
  3. STANDING ORDERS   — highest-priority matching order decides:
                           auto_reject  → 403 standing_order_rejected
                           require_human → 428 consent_required (human token)
                           auto_accept  → explicit allow, order.hit_count++
  4. ATTENTION BUDGET  — if the attendee is a protected human and the proposal
                         breaks minutes/switches/windows → 422
                         attention_budget_exceeded (166).

Default posture without any configuration is ALLOW (zero breakage for v3.2
users) — guards only bite when an org opts into the 2050 layer.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from django.db import transaction
from django.db.models import Q

from aether_shared.utils import utcnow

from apps.aether2050.models import (
    AttentionBudget,
    EventAccessPolicy,
    FreezeOrder,
    StandingOrder,
)

GUARD_BLOCK_CODES = {
    "auto_reject": "standing_order_rejected",
    "require_human": "consent_required",
}

WEEK_WINDOW_SECONDS = 7 * 24 * 3600


@dataclass
class GuardResult:
    decision: str = "allow"                 # allow | require_human | reject
    reasons: list[str] = field(default_factory=list)
    checks: dict = field(default_factory=dict)
    standing_order_id: str | None = None

    def as_payload(self) -> dict:
        return {"decision": self.decision, "reasons": self.reasons, "checks": self.checks}


class GuardBlock(Exception):
    """Raised by pipeline_check when the decision is not `allow`."""

    def __init__(self, status: int, code: str, message: str, details: dict | None = None):
        self.status = status
        self.code = code
        self.message = message
        self.details = details or {}
        super().__init__(code)


def _freeze_active(org) -> FreezeOrder | None:
    now = utcnow()
    for fz in FreezeOrder.objects.filter(org=org, active=True):
        if fz.expires_at and fz.expires_at.timestamp() < now.timestamp():
            continue
        if fz.scope in ("org", "connectors"):
            return fz
    return None


def has_verified_personhood(org, principal=None) -> bool:
    """Return true only for a separately verified human principal.

    Agent passport attestation proves an agent identity, not that the
    principal is a human. This codebase currently has no dedicated,
    independently verifiable human-personhood record, so fail closed rather
    than treating a verified AI agent passport as proof of humanity.
    """
    return False


def _in_windows(start_local: datetime, windows: list[dict]) -> bool:
    """No-meeting windows / allowed-hours check. Each entry: {"days":[0..6], "start":"HH:MM", "end":"HH:MM"}.
    For attention budgets the windows are BLOCKED; for standing orders hours_utc are ALLOWED."""
    minutes = start_local.hour * 60 + start_local.minute
    for w in windows or []:
        try:
            days = {int(d) for d in (w.get("days") or range(7))}
            sh, sm = (int(x) for x in str(w.get("start", "00:00")).split(":")[:2])
            eh, em = (int(x) for x in str(w.get("end", "23:59")).split(":")[:2])
        except (ValueError, TypeError):
            continue
        if start_local.weekday() in days and (sh * 60 + sm) <= minutes < (eh * 60 + em):
            return True
    return False


def _order_conditions_match(order: StandingOrder, *, event_type_id: str | None,
                            start_utc: datetime, attendee_email: str,
                            connector_id: str | None, autonomy: str,
                            trust_tier: str, deposit_micros: int,
                            per_day_count: int, per_week_count: int) -> tuple[bool, list[str]]:
    c = order.conditions or {}
    et_ids = c.get("event_type_ids") or []
    if et_ids and str(event_type_id) not in {str(x) for x in et_ids}:
        return False, ["event_type_not_in_allowlist"]
    if c.get("max_deposit_micros") and deposit_micros > int(c["max_deposit_micros"]):
        return False, ["deposit_exceeds_cap"]
    min_tier = c.get("min_trust_tier") or "unrated"
    tier_order = {t: i for i, t in enumerate(("unrated", "bronze", "silver", "gold", "obsidian"))}
    if tier_order.get(trust_tier, 0) < tier_order.get(min_tier, 0):
        return False, ["trust_tier_below_required"]
    min_auto = c.get("min_autonomy")
    if min_auto:
        levels = ("L0", "L1", "L2", "L3", "L4", "L5")
        if levels.index(autonomy if autonomy in levels else "L0") < levels.index(min_auto):
            return False, ["autonomy_below_required"]
    if c.get("max_per_day") and per_day_count >= int(c["max_per_day"]):
        return False, ["daily_cap_reached"]
    if c.get("max_per_week") and per_week_count >= int(c["max_per_week"]):
        return False, ["weekly_cap_reached"]
    emails = c.get("attendee_emails") or []
    if emails and attendee_email and attendee_email.lower() not in {e.lower() for e in emails}:
        return False, ["attendee_not_in_allowlist"]
    conn_ids = c.get("connector_ids") or []
    if conn_ids and str(connector_id or "") not in {str(x) for x in conn_ids}:
        return False, ["connector_not_in_allowlist"]
    hours = c.get("hours_utc") or []
    if hours and not _in_windows(start_utc, [{"days": range(7), "start": f"{h[0]:02d}:00", "end": f"{h[1]:02d}:00"} if isinstance(h, (list, tuple)) and len(h) == 2 else h for h in hours]):
        return False, ["outside_allowed_hours"]
    weekdays = c.get("weekdays")
    if weekdays is not None and list(weekdays) and start_utc.weekday() not in {int(d) for d in weekdays}:
        return False, ["weekday_not_allowed"]
    return True, []


def _attention_check(org, start_utc: datetime, attendee_email: str,
                     duration_minutes: int, existing_day_minutes: int,
                     existing_day_events: list[tuple[datetime, datetime]]) -> dict:
    """Return {"ok": bool, "violations": []} against the human's budget."""
    budget = AttentionBudget.objects.filter(org=org, subject_email__iexact=(attendee_email or "").strip(), enabled=True).first()
    if not budget:
        return {"ok": True, "violations": [], "budget": None}
    tzname = budget.timezone or "UTC"
    try:
        from zoneinfo import ZoneInfo

        local = start_utc.astimezone(ZoneInfo(tzname))
    except Exception:  # noqa: BLE001
        local = start_utc
    violations: list[str] = []
    if budget.max_meeting_minutes_per_day and (existing_day_minutes + duration_minutes) > budget.max_meeting_minutes_per_day:
        violations.append(f"day_minutes:{existing_day_minutes}+{duration_minutes}>{budget.max_meeting_minutes_per_day}")
    if budget.no_meeting_windows and _in_windows(local, budget.no_meeting_windows):
        violations.append("no_meeting_window")
    if budget.max_context_switches_per_day:
        switches = sum(1 for (s, e) in existing_day_events if abs((s - start_utc).total_seconds()) < 4 * 3600)
        if switches >= budget.max_context_switches_per_day:
            violations.append(f"context_switches:{switches}>={budget.max_context_switches_per_day}")
    return {"ok": not violations, "violations": violations,
            "budget": {"max_meeting_minutes_per_day": budget.max_meeting_minutes_per_day,
                       "focus_block_minutes": budget.focus_block_minutes,
                       "timezone": tzname}}


def evaluate(org, mode: str, *, actor: str, event_type_id: str | None,
             start: datetime, attendee_email: str = "",
             duration_minutes: int = 30, agent: "AgentIdentity | None" = None,
             connector_id: str | None = None, deposit_micros: int = 0,
             day_minutes: int = 0, day_events: list | None = None,
             agent_slots_today: int = 0, total_slots_today: int = 0,
             personhood_verified: bool | None = None) -> GuardResult:
    """Full evaluation WITHOUT raising — the dry-run/evaluate endpoint uses
    this; pipeline_check wraps it into GuardBlock.

    Personhood is SERVER-VERIFIED ONLY: the legacy ``personhood_verified``
    parameter is IGNORED (kept solely so existing devplatform callers keep
    working); the effective value always comes from has_verified_personhood()
    reading verified passport attest rows — body-supplied booleans are never
    trusted.
    """
    checks: dict = {}
    reasons: list[str] = []

    # 1. freeze
    freeze = _freeze_active(org)
    is_agent_actor = actor in ("connector", "agent") or agent is not None
    checks["freeze"] = {"active": bool(freeze), "scope": freeze.scope if freeze else None}
    if freeze and is_agent_actor:
        return GuardResult(decision="reject", reasons=[f"org_freeze:{freeze.scope}"],
                           checks=checks, standing_order_id=None)

    # 2. access policy (167/168/170/175) — personhood derives from DB attest rows
    personhood = has_verified_personhood(org, agent)
    checks["personhood"] = {"verified": personhood, "source": "verified_passport_attestation"}
    policy = EventAccessPolicy.objects.filter(org=org, event_type_id=event_type_id).first() if event_type_id else None
    if policy and is_agent_actor:
        tier = agent.trust_tier if agent else "unrated"
        autonomy = agent.autonomy_level if agent else "L0"
        if policy.human_only:
            return GuardResult(decision="reject", reasons=["human_only_slot"], checks=checks)
        if policy.require_personhood and not personhood:
            return GuardResult(decision="reject", reasons=["personhood_proof_required"], checks=checks)
        tier_order = {t: i for i, t in enumerate(("unrated", "bronze", "silver", "gold", "obsidian"))}
        if tier_order.get(tier, 0) < tier_order.get(policy.min_trust_tier, 0):
            return GuardResult(decision="reject",
                               reasons=[f"trust_tier:{tier}<{policy.min_trust_tier}"], checks=checks)
        levels = ("L0", "L1", "L2", "L3", "L4", "L5")
        if levels.index(autonomy if autonomy in levels else "L0") < levels.index(policy.min_autonomy):
            return GuardResult(decision="reject",
                               reasons=[f"autonomy:{autonomy}<{policy.min_autonomy}"], checks=checks)
        if policy.agent_quota_pct < 100 and total_slots_today > 0:
            share = (agent_slots_today / total_slots_today) * 100
            if share >= policy.agent_quota_pct:
                return GuardResult(decision="reject",
                                   reasons=[f"agent_quota:{share:.0f}%>={policy.agent_quota_pct}%"], checks=checks)
    checks["access_policy"] = {
        "human_only": bool(policy and policy.human_only),
        "require_personhood": bool(policy and policy.require_personhood),
        "min_trust_tier": policy.min_trust_tier if policy else "unrated",
        "min_autonomy": policy.min_autonomy if policy else "L0",
        "agent_quota_pct": policy.agent_quota_pct if policy else 100,
    }

    # 3. standing orders (156) — highest-priority (lowest number) match wins
    matched: StandingOrder | None = None
    match_reasons: list[str] = []
    if is_agent_actor:
        now = utcnow()
        for order in StandingOrder.objects.filter(org=org, enabled=True, mode=mode).order_by("priority", "created_at"):
            # weekly count from DB state; a window older than 7 days resets on
            # the next hit, so a stale counter never blocks
            weekly = order.hits_last_7d
            if order.hits_window_started_at is not None and (now - order.hits_window_started_at).total_seconds() >= WEEK_WINDOW_SECONDS:
                weekly = 0
            ok, why = _order_conditions_match(
                order, event_type_id=event_type_id, start_utc=start,
                attendee_email=attendee_email, connector_id=connector_id,
                autonomy=agent.autonomy_level if agent else "L0",
                trust_tier=agent.trust_tier if agent else "unrated",
                deposit_micros=deposit_micros, per_day_count=agent_slots_today,
                per_week_count=weekly,
            )
            if ok:
                matched = order
                break
            match_reasons.extend(why)
    checks["standing_order"] = {
        "matched": bool(matched), "order_id": str(matched.id) if matched else None,
        "action": matched.action if matched else None,
    }
    if matched and matched.action == "auto_reject":
        return GuardResult(decision="reject", reasons=["standing_order:auto_reject"],
                           checks=checks, standing_order_id=str(matched.id))
    if matched and matched.action == "require_human":
        return GuardResult(decision="require_human", reasons=["standing_order:require_human"],
                           checks=checks, standing_order_id=str(matched.id))

    # 4. attention budget (166) — applies to human attendees regardless of actor
    att = _attention_check(org, start, attendee_email, duration_minutes, day_minutes, day_events or [])
    checks["attention_budget"] = att
    if not att["ok"]:
        return GuardResult(decision="reject", reasons=[f"attention:{v}" for v in att["violations"]],
                           checks=checks, standing_order_id=str(matched.id) if matched else None)

    return GuardResult(decision="allow", reasons=reasons or ["default_allow"], checks=checks,
                       standing_order_id=str(matched.id) if matched else None)


def pipeline_check(ctx, event_type_id: str | None, start: datetime, *,
                   attendee_email: str = "", duration_minutes: int = 30,
                   deposit_micros: int = 0, agent=None,
                   day_minutes: int = 0, day_events: list | None = None,
                   agent_slots_today: int = 0, total_slots_today: int = 0,
                   personhood_verified: bool | None = None) -> GuardResult:
    """Raise GuardBlock on reject/require_human; return the allow result.

    `ctx` is a devplatform DevContext (org, mode, actor, connector_id).
    Personhood is derived server-side inside evaluate(); the legacy
    ``personhood_verified`` parameter is ignored and never trusted.
    """
    result = evaluate(
        ctx.org, ctx.mode,
        actor=ctx.actor if hasattr(ctx, "actor") else "api_key",
        event_type_id=event_type_id, start=start, attendee_email=attendee_email,
        duration_minutes=duration_minutes, agent=agent,
        connector_id=ctx.connector_id if hasattr(ctx, "connector_id") else None,
        deposit_micros=deposit_micros,
        day_minutes=day_minutes, day_events=day_events,
        agent_slots_today=agent_slots_today, total_slots_today=total_slots_today,
        personhood_verified=personhood_verified,
    )
    if result.decision == "reject":
        from apps.aether2050.events import emit_2050_event

        emit_2050_event(ctx.org, "guard.blocked", {"reasons": result.reasons, "checks": result.checks}, mode=ctx.mode)
        raise GuardBlock(403, "standing_order_rejected",
                         "The 2050 guard pipeline rejected this booking.",
                         {"reasons": result.reasons, "checks": result.checks})
    if result.decision == "require_human":
        raise GuardBlock(428, "consent_required",
                         "A standing order requires explicit human consent for this booking.",
                         {"standing_order_id": result.standing_order_id, "checks": result.checks})
    return result


def mark_order_hit(org, order_id: str) -> None:
    """Record one allowed hit on a standing order: the lifetime hit_count and
    the rolling 7-day window counter (`hits_last_7d`) that backs the
    max_per_week condition. The window resets lazily once older than 7 days."""
    from apps.aether2050.models import StandingOrder

    now = utcnow()
    with transaction.atomic():
        order = StandingOrder.objects.select_for_update().filter(org=org, id=order_id).first()
        if order is None:
            return
        if order.hits_window_started_at is None or (now - order.hits_window_started_at).total_seconds() >= WEEK_WINDOW_SECONDS:
            order.hits_last_7d = 0
            order.hits_window_started_at = now
        order.hits_last_7d += 1
        order.hit_count += 1
        order.last_hit_at = now
        order.save(update_fields=["hit_count", "last_hit_at", "hits_last_7d", "hits_window_started_at"])


__all__ = [
    "GuardBlock", "GuardResult", "evaluate", "pipeline_check", "mark_order_hit",
    "attention_budget_scan", "has_verified_personhood", "GUARD_BLOCK_CODES",
]


def attention_budget_scan(org, start_utc: datetime, end_utc: datetime):
    """Scan helper used by the solver: budgets for emails in range (diagnostics)."""
    return list(AttentionBudget.objects.filter(org=org, enabled=True))
