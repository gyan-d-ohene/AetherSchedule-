"""Customer Close agent services — the internal revenue engine.

Every prompt is grounded: the reasoner receives RAG context retrieved from
CcVault (+ AiKnowledge for platform facts) via
core.deepseek_client.build_grounded_messages / prune_context. The
deepseek-REASONER variant is used exclusively here — never on a user-facing
surface (flash-model priority, Directive 7).

  vault_retrieve()   two-stage retrieval: SQL keyword pre-filter → cosine
                     re-rank on the subset → 500-token prune.
  run_hunt()         candidate sourcing plan + scoring rubric (fit_score).
  run_research()     deep research digest for one lead → CcVault intel rows.
  run_negotiation()  objection-aware negotiation script + recommended moves.
  close_readiness()  go/no-go assessment for the next closing move.
  voice_script()     TTS-ready script for the registered voice profile.
"""
from __future__ import annotations

import json
import logging
import time

from aether_shared.utils import utcnow

from core.api import ApiError
from core.deepseek_client import (build_grounded_messages, cosine, embed,
                                  estimate_tokens, extract_json,
                                  reasoner_completion)

from apps.customer_close.models import CcDeal, CcRun, CcVault, CrmLead

log = logging.getLogger("aether.cc")

CONTEXT_TOKEN_CAP = 500  # Directive 7 — never send more than this of RAG context

RESEARCH_PROMPT = """You are the Customer Close agent — an internal revenue engine for
AetherSchedule, a booking-platform SaaS. Research the prospect below and return STRICT JSON:
{"positioning": str, "likely_pains": [str], "booking_fit": str,
 "recommended_offer": str, "recommended_price_usd": int,
 "opening_hook": str, "risks": [str], "fit_score_0_100": int}
Ground EVERY claim in the VAULT CONTEXT; when data is missing say "unknown" instead of guessing."""

NEGOTIATION_PROMPT = """You are the Customer Close agent. Produce a negotiation plan for
this deal. Return STRICT JSON: {"opening": str, "anchoring": str,
"objection_counters": [{"objection": str, "counter": str}],
"concessions_allowed": [str], "walk_away_point_usd": int,
"closing_question": str, "psychology_notes": [str]}
Use ONLY the VAULT CONTEXT (objection scripts, pricing psychology, prospect intel)."""

CLOSE_PROMPT = """You are the Customer Close agent. Assess close readiness. Return STRICT JSON:
{"ready": bool, "confidence_0_100": int, "missing": [str],
"recommended_next_move": str, "best_contact_channel": "email"|"whatsapp"|"voice"}
Ground the assessment in the VAULT CONTEXT only."""

HUNT_PROMPT = """You are the Customer Close agent. Given the seed criteria, produce the next
hunt plan. Return STRICT JSON: {"target_segments": [str], "search_queries": [str],
"qualification_rubric": [str], "estimated_value_band_usd": [int, int]}
Optimise for businesses whose revenue depends on appointments (salons, clinics,
tutors, studios) — high scheduling pain, fast close, low churn."""


# --------------------------------------------------------------------------------------
# vault retrieval (RAG)
# --------------------------------------------------------------------------------------

def vault_retrieve(query: str, *, lead=None, kinds: list[str] | None = None,
                   limit: int = 6) -> list[CcVault]:
    """Two-stage smart retrieval: SQL keyword pre-filter → vector re-rank →
    the caller prunes context before prompting (500-token cap)."""
    qs = CcVault.objects.all()
    if lead is not None:
        from django.db.models import Q

        qs = qs.filter(Q(lead=lead) | Q(lead__isnull=True))
    if kinds:
        qs = qs.filter(kind__in=kinds)
    tokens = [t for t in query.lower().split() if len(t) >= 3][:8]
    if tokens:
        from django.db.models import Q

        kw = Q()
        for t in tokens:
            kw |= Q(keywords__icontains=t) | Q(title__icontains=t) | Q(content__icontains=t)
        subset = list(qs.filter(kw)[:60])
    else:
        subset = list(qs[:60])
    if not subset:
        return []
    try:
        qvec = embed([query])[0]
        scored = sorted(subset, key=lambda r: -cosine(qvec, r.embedding or []))
        return scored[:limit]
    except Exception:  # noqa: BLE001 — embeddings are best-effort
        return subset[:limit]


def _vault_context(chunks: list[CcVault]) -> list[str]:
    return [f"[{c.kind}] {c.title}: {c.content[:1200]}" for c in chunks]


def _record_run(kind: str, *, lead=None, data: dict = None, duration_ms: int,
                prompt_tokens: int = 0, completion_tokens: int = 0,
                status: str = "ok", error: str = "") -> CcRun:
    from apps.billing.usage import record_usage

    record_usage(surface="cc_agent", model="deepseek-reasoner",
                 prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
                 latency_ms=duration_ms)
    return CcRun.objects.create(kind=kind, lead=lead, prompt_tokens=prompt_tokens,
                                completion_tokens=completion_tokens,
                                plan={"meta": "reasoner"}, outcome=data or {},
                                status=status, error=error[:500], duration_ms=duration_ms)


def _reasoner_turn(messages: list[dict], *, kind: str, lead=None) -> tuple[dict, dict]:
    """One grounded reasoner turn + run ledger row. Raises ApiError on
    provider failure but ALWAYS records the failed run."""
    started = time.monotonic()
    try:
        resp = reasoner_completion(messages, max_tokens=1400)
    except ApiError as exc:
        _record_run(kind, lead=lead, data={}, duration_ms=int((time.monotonic() - started) * 1000),
                    status="failed", error=exc.message)
        raise
    usage = resp.get("usage") or {}
    text = (resp.get("choices") or [{}])[0].get("message", {}).get("content") or ""
    parsed = extract_json(text)
    duration_ms = int((time.monotonic() - started) * 1000)
    run = _record_run(kind, lead=lead, data=parsed if isinstance(parsed, dict) else {"text": text[:2000]},
                      duration_ms=duration_ms,
                      prompt_tokens=int(usage.get("prompt_tokens") or 0),
                      completion_tokens=int(usage.get("completion_tokens") or 0))
    return (parsed if isinstance(parsed, dict) else {"text": text[:2000]}), run


# --------------------------------------------------------------------------------------
# agent surfaces
# --------------------------------------------------------------------------------------

def run_research(lead: CrmLead) -> dict:
    """Deep-research one lead: vault-grounded digest → intel rows back into
    the vault. This is how the corpus compounds."""
    chunks = vault_retrieve(f"{lead.business_name} {lead.segment} {lead.region} research",
                            lead=lead, kinds=("intel", "market_note", "offer"))
    messages = build_grounded_messages(
        RESEARCH_PROMPT, _vault_context(chunks),
        user_message=(f"Prospect: {lead.business_name} | domain: {lead.domain or 'unknown'} "
                      f"| segment: {lead.segment or 'unknown'} | region: {lead.region or 'unknown'} "
                      f"| pains noted: {json.dumps(lead.pain_points)}"),
        context_token_cap=CONTEXT_TOKEN_CAP)
    out, _run = _reasoner_turn(messages, kind="research", lead=lead)
    lead.research_json = out
    try:
        lead.fit_score = min(100, max(0, int(out.get("fit_score_0_100") or lead.fit_score)))
    except (TypeError, ValueError):
        pass
    if lead.status == "new":
        lead.status = "researching"
    lead.save(update_fields=["research_json", "fit_score", "status", "updated_at"])
    digest = json.dumps(out, default=str)[:1500]
    CcVault.objects.create(kind="intel", title=f"Research digest — {lead.business_name}",
                           content=digest, keywords=f"{lead.business_name} {lead.segment} research",
                           lead=lead, source="cc:reasoner")
    return out


def run_negotiation(lead: CrmLead, deal: CcDeal, latest_objection: str = "") -> dict:
    chunks = vault_retrieve(f"{latest_objection} pricing psychology objections "
                            f"{lead.segment}", lead=lead,
                            kinds=("objection", "pricing_psychology", "script"))
    messages = build_grounded_messages(
        NEGOTIATION_PROMPT, _vault_context(chunks),
        user_message=(f"Deal: {lead.business_name} | stage: {deal.stage} | "
                      f"value ${deal.value_monthly}/mo | lead fit {lead.fit_score}/100 | "
                      f"latest objection: {latest_objection or 'none yet'}"),
        context_token_cap=CONTEXT_TOKEN_CAP)
    out, _run = _reasoner_turn(messages, kind="negotiate", lead=lead)
    deal.notes.append({"at": utcnow().isoformat(), "kind": "negotiation_plan", "plan": out})
    deal.save(update_fields=["notes", "updated_at"])
    return out


def close_readiness(lead: CrmLead, deal: CcDeal) -> dict:
    chunks = vault_retrieve(f"{lead.business_name} close readiness objections "
                            f"{deal.stage}", lead=lead, kinds=("objection", "script", "intel"))
    messages = build_grounded_messages(
        CLOSE_PROMPT, _vault_context(chunks),
        user_message=(f"Lead: {lead.business_name} | deal stage: {deal.stage} | "
                      f"value ${deal.value_monthly}/mo | notes count {len(deal.notes)}"),
        context_token_cap=CONTEXT_TOKEN_CAP)
    out, _run = _reasoner_turn(messages, kind="close_check", lead=lead)
    return out


def run_hunt(seed: dict) -> dict:
    """Plan the next autonomous hunt batch. Execution of outbound research
    stays operator-supervised: runs produce plans + lead rows, never
    unsupervised outbound messages."""
    chunks = vault_retrieve("hunt segments qualification rubric market notes")
    messages = build_grounded_messages(
        HUNT_PROMPT, _vault_context(chunks),
        user_message=json.dumps(seed or {}, default=str)[:1000],
        context_token_cap=CONTEXT_TOKEN_CAP)
    out, _run = _reasoner_turn(messages, kind="hunt")
    return out


def voice_script(lead: CrmLead, goal: str) -> dict:
    """TTS-ready negotiation script for the registered voice profile."""
    chunks = vault_retrieve(f"{goal} script {lead.segment}", lead=lead, kinds=("script", "objection"))
    messages = build_grounded_messages(
        "You draft SHORT spoken closing scripts (<=180 words) for a human-sounding "
        "voice agent. Return STRICT JSON: {\"script\": str, \"tone\": str}.",
        _vault_context(chunks),
        user_message=f"Business: {lead.business_name}. Goal: {goal}",
        context_token_cap=CONTEXT_TOKEN_CAP)
    out, _run = _reasoner_turn(messages, kind="voice_draft", lead=lead)
    return out


def vault_ingest(*, kind: str, title: str, content: str, lead=None,
                 keywords: str = "", source: str = "operator") -> CcVault:
    row = CcVault.objects.create(kind=kind, title=title[:200], content=content,
                                 keywords=keywords[:400], lead=lead, source=source[:120])
    try:
        row.embedding = embed([f"{title}\n{content}"])[0]
        row.save(update_fields=["embedding", "updated_at"])
    except Exception:  # noqa: BLE001
        pass
    return row
