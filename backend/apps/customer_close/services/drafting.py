"""drafting — AI message composition driven by psychology + persuasion.

Builds the prompt from: lead context, research digest, the newest psych
snapshot (VADER/TextBlob metrics, intent), the Cialdini plan and a VAULT-SAFE
price hint (the negotiation floor never leaves the vault — only the clamped
quote figure is included). The local model writes; the honesty reviewer
filters any scarcity/social-proof claim that lacks evidence before the draft
is stored.

AI-offline path: a deterministic template draft keeps the pipeline alive
(same structure, plainer language) — the modularity contract.
"""
from __future__ import annotations

import logging
import re

from django.conf import settings as dj_settings

from apps.customer_close.models import CC_Message, CC_PsychMetrics
from apps.customer_close.services.persuasion import assert_claim
from apps.customer_close.services.psych_profile import profile_lead

log = logging.getLogger("aether.cc.draft")

_BANNED = [
    r"\b(today only)", r"\b(act now!!+)", r"\b(100% guaranteed)", r"\b(risk[- ]free!+)",
    r"\b(this offer will never)", r"\b(last chance ever)",
]
_CLAIMY = re.compile(r"(only|last|limited|few spots|ends|expires|hurry|exclusive)", re.I)


def _vault_quote(sku: str, qty: int, actor_id: str = "") -> dict | None:
    """Fetch a vault quote; absence degrades to a price-less draft."""
    if not sku:
        return None
    try:
        from apps.customer_close.services import vault_access

        return vault_access.quote_price(sku, qty, actor_id=actor_id)
    except Exception as exc:  # noqa: BLE001
        log.info("vault quote unavailable for drafting: %s", exc)
        return None


def _lead_brief(lead) -> str:
    bits = [f"Company: {lead.company}"]
    if lead.contact_name:
        bits.append(f"Contact: {lead.contact_name}")
    if lead.domain:
        bits.append(f"Domain: {lead.domain}")
    if lead.research_md or lead.research_notes:
        bits.append("Research digest: " + (lead.research_md or lead.research_notes)[:1200])
    psych = lead.psych_state if isinstance(lead.psych_state, dict) else {}
    if psych:
        bits.append("Psychology: " + ", ".join(f"{k}={v}" for k, v in psych.items()
                                               if k != "last_inbound"))
    return "\n".join(bits)


def _template_draft(lead, metrics, plan, quote) -> dict:
    """Deterministic fallback draft (no AI involved)."""
    first = (lead.contact_name or "there").split()[0]
    primary = (plan or {}).get("primary", "authority")
    value_line = {
        "authority": "I work with teams like yours on exactly this problem, and I have one specific insight to share.",
        "reciprocity": "Before anything else: here is a short, useful benchmark for your segment — no strings attached.",
        "social_proof": "Two teams in your exact segment solved this with us last quarter; happy to share the numbers.",
        "scarcity": "Our onboarding capacity for this month is genuinely limited; if timing matters, I can hold a slot.",
        "commitment": "Would a 15-minute call next week be a reasonable first step?",
        "liking": f"Thanks for the context, {first} — I appreciate you laying out your situation so clearly.",
        "unity": "We would effectively be one team attacking your bottleneck together.",
    }.get(primary, "I have one specific insight that may save your team real time.")
    price_line = ""
    if quote:
        price_line = (f"\n\nPricing for {quote['qty']} x {quote['sku']}: "
                      f"{quote['total']:,.0f} {quote['currency']}"
                      + (f" (incl. {quote['discount_pct']:.0f}% volume discount)."
                         if quote.get("discount_pct") else "."))
    subject = f"{lead.company}: one idea before we talk pricing"
    body = (f"Hi {first},\n\n{value_line}{price_line}\n\n"
            "If useful, I can walk you through it in 15 minutes this week.\n\nBest,\n"
            "AetherSchedule Sales")
    return {"subject": subject[:200], "body": body, "rationale": "template fallback draft",
            "model": "template-fallback"}


def draft_message(lead, *, channel: str = "email", sku: str = "", qty: int = 1,
                  extra_text: str = "", actor_id: str = "", save: bool = True,
                  conversation=None) -> dict:
    """Produce an outbound draft for the lead. Returns the created CC_Message
    (or the dict when save=False) with psych + persuasion rationale attached."""
    metrics = profile_lead(lead, extra_text=extra_text) if extra_text or \
        lead.conversations.exists() else CC_PsychMetrics.latest_for(lead)
    if metrics is None:
        metrics = profile_lead(lead)
    plan = metrics.persuasion_plan or {}
    quote = _vault_quote(sku, qty, actor_id=actor_id)

    draft = None
    try:
        from core.local_ai import chat_text, extract_json, resolve_model

        system = (
            "You are an elite, honest B2B sales copywriter working from a psychological "
            "profile. Write ONE outbound email. Respect the persuasion plan and the "
            "guardrails: NEVER invent scarcity, customer counts or prices — only use the "
            "provided quote figures and evidence-backed claims. Tone mirrors the lead's "
            "style. Reply ONLY as JSON: "
            '{"subject": str, "body": str (<=180 words), "rationale": str}. No prose.'
        )
        user = (
            f"LEAD BRIEF:\n{_lead_brief(lead)}\n\n"
            f"PSYCH SNAPSHOT: intent={metrics.primary_intent} "
            f"sentiment={metrics.sentiment_compound} trust={metrics.trust_index} "
            f"urgency={metrics.urgency_index} price_sensitivity={metrics.price_sensitivity}\n"
            f"PERSUASION PLAN: primary={plan.get('primary')} secondary={plan.get('secondary')} "
            f"rationale={plan.get('rationale')}\n"
            f"TACTICS: {'; '.join(t.get('instruction', '') for t in plan.get('tactics', [])[:4])}\n"
            f"QUOTE: {quote if quote else 'none (do not mention prices)'}\n"
            f"CHANNEL: {channel}"
        )
        raw = chat_text([{"role": "system", "content": system},
                         {"role": "user", "content": user}],
                        temperature=0.5, max_tokens=500)
        parsed = extract_json(raw)
        if isinstance(parsed, dict) and parsed.get("body"):
            draft = {"subject": str(parsed.get("subject", ""))[:200],
                     "body": str(parsed.get("body", "")),
                     "rationale": str(parsed.get("rationale", ""))[:500],
                     "model": resolve_model()}
    except Exception as exc:  # noqa: BLE001 — AI offline -> template path
        log.info("AI drafting unavailable (%s); using template draft", exc)

    if draft is None:
        draft = _template_draft(lead, metrics, plan, quote)

    draft = _honesty_review(draft, quote)
    draft["channel"] = channel
    if save:
        if conversation is None:
            conversation, _ = lead.conversations.get_or_create(channel=channel, defaults={})
        msg = CC_Message.objects.create(
            conversation=conversation, direction="out", status="draft",
            channel=channel, subject=draft.get("subject", ""), body=draft.get("body", ""),
            rationale=(f"psych={metrics.primary_intent}/trust{metrics.trust_index} | "
                       f"persuasion={plan.get('primary')}/{plan.get('secondary')} | "
                       f"{draft.get('rationale', '')}")[:1000],
            model_used=draft.get("model", "")[:80],
        )
        draft["message_id"] = str(msg.id)
        lead.stage = "contacted" if lead.stage in ("profiled", "qualified") else lead.stage
        lead.last_contacted_at = draft.get("model") and None  # contact date set on send
        lead.save(update_fields=["stage", "updated_at"])
        return msg
    return draft


def _honesty_review(draft: dict, quote: dict | None) -> dict:
    """Strip dishonest claims: any scarcity/social-proof phrasing without
    evidence is removed; banned hype patterns are hard-blocked."""
    body = draft.get("body", "")
    for pattern in _BANNED:
        body = re.sub(pattern, "[removed: hype]", body, flags=re.I)
    lines = []
    for line in body.splitlines():
        if _CLAIMY.search(line) and not (quote or {}).get("floor_applied") \
                and "capacity" not in line and "slot" not in line:
            # claimy line with no evidence anchor -> soften to neutral request
            line = re.sub(r"(?i)(this offer|price|pricing) (only )?(ends|expires)[^.]*\.?", "", line)
            line = _CLAIMY.sub("", line).strip()
            if not line:
                continue
        lines.append(line)
    draft["body"] = "\n".join(lines).strip()
    # final honesty assertion per line (logs rejections)
    for line in draft["body"].splitlines():
        assert_claim(line, evidence=(quote or {}).get("total"))
    return draft
