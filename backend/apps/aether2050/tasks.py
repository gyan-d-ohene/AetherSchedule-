"""2050 background sweeps — task naming follows the app.task convention."""
from __future__ import annotations

import logging

from celery import shared_task

from aether_shared.utils import utcnow

log = logging.getLogger("aether.a2050")


@shared_task(name="aether2050.superposition_sweep")
def superposition_sweep() -> dict:
    """Every 60s: superpositions past observe_before resolve by policy —
    auto_best collapses (solver picks), release/empty ones expire and
    release every remaining engine hold (live mode)."""
    from apps.aether2050.api_2050 import _release_engine_holds
    from apps.aether2050.models import SuperpositionHold
    from apps.aether2050.solver import solve as solver_solve

    now = utcnow()
    expired = SuperpositionHold.objects.filter(status="open", observe_before__lt=now)
    summary = {"collapsed": 0, "expired": 0}
    for sup in expired[:200]:
        if sup.collapse_policy == "auto_best" and sup.candidates:
            try:
                starts = [_parse_iso(c["start"]) for c in sup.candidates if c.get("start")]
                if starts:
                    scored = solver_solve(
                        window_start=min(starts),
                        window_end=max(starts),
                        slots=list(sup.candidates), duration_minutes=30,
                        respect_attention_budget=False)
                    best_iso = scored[0]["start"] if scored else sup.candidates[0]["start"]
                    sup.status = "collapsed"
                    sup.collapsed_start = _parse_iso(best_iso)  # advisory pick; booking is the caller's move
                    sup.save(update_fields=["status", "collapsed_start"])
                    summary["collapsed"] += 1
                    log.info("superposition %s auto-collapsed to %s", sup.id, best_iso)
                    continue
            except Exception:  # noqa: BLE001
                pass
        released = _release_engine_holds(None, None, list(sup.candidates), mode=sup.mode)
        sup.status = "expired"
        sup.save(update_fields=["status"])
        summary["expired"] += 1
        log.info("superposition %s expired (%d holds released)", sup.id, released)
    return summary


def _parse_iso(value: str):
    from datetime import datetime as _dt

    dt = _dt.fromisoformat(str(value).replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=__import__("datetime").timezone.utc)


@shared_task(name="aether2050.intent_sweep")
def intent_sweep() -> dict:
    """Every 5 min: expire intents past their TTL."""
    from apps.aether2050.models import BookingIntent

    n = BookingIntent.objects.filter(status="open", expires_at__lt=utcnow()).update(status="expired")
    return {"expired": n}


@shared_task(name="aether2050.negotiation_sweep")
def negotiation_sweep() -> dict:
    """Every 5 min: expire negotiations past TTL; release their escrow deposits."""
    from apps.aether2050 import wallet as wallet_mod
    from apps.aether2050.models import Negotiation

    now = utcnow()
    released = 0
    for neg in Negotiation.objects.filter(status__in=("open", "countered"), expires_at__lt=now)[:200]:
        neg.status = "expired"
        neg.save(update_fields=["status"])
        price = int((neg.current_offer or {}).get("price_micros") or 0)
        if neg.escrow_txn_id and price > 0:
            try:
                wallet_mod.escrow_refund(neg.org, price,
                                         {"negotiation_id": str(neg.id), "reason": "negotiation_expired"})
                released += 1
            except Exception:  # noqa: BLE001
                log.warning("escrow refund failed for negotiation %s", neg.id)
    return {"expired": Negotiation.objects.filter(status="expired", expires_at__lt=now).count(),
            "escrows_released": released}


@shared_task(name="aether2050.lottery_draw_sweep")
def lottery_draw_sweep() -> dict:
    """Every 60s: draw rounds whose draw_at has passed."""
    from apps.aether2050.lottery import draw_round
    from apps.aether2050.models import LotteryRound

    drawn = 0
    for rnd in LotteryRound.objects.filter(status="collecting", draw_at__lte=utcnow())[:100]:
        result = draw_round(rnd)
        if result.get("drawn"):
            drawn += 1
    return {"drawn": drawn}


@shared_task(name="aether2050.trust_rescore")
def trust_rescore() -> dict:
    """Hourly: recompute every org's agent trust scores from the ledger."""
    from apps.aether2050.trust import rescore_org
    from apps.orgs.models import Organization

    total = 0
    for org in Organization.objects.all().only("id"):
        try:
            total += rescore_org(org)
        except Exception:  # noqa: BLE001
            continue
    return {"rescored": total}


@shared_task(name="aether2050.freeze_expiry_sweep")
def freeze_expiry_sweep() -> dict:
    """Every 60s: deactivate freezes past their expires_at and emit the lift."""
    from apps.aether2050.audit import append_audit
    from apps.aether2050.events import emit_2050_event
    from apps.aether2050.models import FreezeOrder

    lifted = 0
    for fz in FreezeOrder.objects.filter(active=True, expires_at__lt=utcnow())[:100]:
        fz.active = False
        fz.lifted_at = utcnow()
        fz.save(update_fields=["active", "lifted_at"])
        append_audit(fz.org, "freeze.lifted", {"id": str(fz.id), "scope": fz.scope, "auto": True})
        emit_2050_event(fz.org, "freeze.lifted", {"freeze_id": str(fz.id), "scope": fz.scope}, mode="live")
        lifted += 1
    return {"lifted": lifted}
