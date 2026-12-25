"""Customer Close × LinkedIn — the house AI's own growth engine.

The operator's LinkedIn application credentials live in the Bootstrap Store
(core.linkedin). Three supervised internal surfaces:

  linkedin_research(query, lead)  prospect/company intel → reasoner digest →
                                  CcVault (kind=intel) + CrmLead.research_json
  daily_house_topic(auto_publish) one AI-chosen topic per day for the house
                                  LinkedIn account, grounded in the vault +
                                  the operator's own recent posts; optional
                                  auto-publish via the versioned Posts API
  house_profile_audit()           periodic optimization audit of the house
                                  profile (headline, about, cadence) →
                                  CcRun outcome + vault market_note

Everything here is STRICTLY INTERNAL (platform-admin API + worker queue).
Every run is recorded in CcRun for operator supervision.
"""
from __future__ import annotations

import json
import logging

from core import deepseek_client, linkedin
from core.deepseek_client import (build_grounded_messages, extract_json,
                                  reasoner_completion)

from apps.customer_close.models import CcRun, CcVault
from apps.customer_close.services import (CONTEXT_TOKEN_CAP, _reasoner_turn,
                                          vault_ingest, vault_retrieve)

log = logging.getLogger("aether.cc.linkedin")

RESEARCH_PROMPT = """You are the Customer Close agent with LinkedIn research access. Below is
public profile/company data fetched live from LinkedIn. Produce a prospect intel digest.
Return STRICT JSON: {"entity": str, "positioning": str, "hiring_or_growth_signals": [str],
"posting_themes": [str], "estimated_priorities": [str], "angle_for_us": str,
"confidence": "low|medium|high", "fit_score_0_100": int}
Ground EVERY claim in the LIVE DATA; write "unknown" when missing — never invent."""

TOPIC_PROMPT = """You are the Customer Close agent managing the house LinkedIn presence for
AetherSchedule (booking-platform SaaS; decisions prioritize leverage, safety, passive income).
Choose ONE topic for today's post. Return STRICT JSON:
{"title": str, "post_text": str (120-220 words, first line is the hook, no hashtags inside),
"hashtags": [str] (3-4), "rationale": str, "cta": str}
Ground it in the VAULT CONTEXT (market notes, objection scripts, past topics) and stay
concrete: scheduling pain, outcomes, numbers. Never fabricate statistics."""

AUDIT_PROMPT = """You are the Customer Close agent auditing the house LinkedIn profile.
Return STRICT JSON: {"score": 0-100, "headline_suggestion": str, "about_suggestion": str,
"cadence_advice": str, "top_three_fixes": [str], "summary": str}
Judge like a growth operator: positioning clarity, proof (outcomes, numbers), keywords,
posting cadence. Be direct."""


def _record(kind: str, outcome: dict, *, lead=None, tokens: int = 0,
            status: str = "ok", error: str = "") -> CcRun:
    from apps.customer_close.services import _record_run

    return _record_run(kind, lead=lead, data=outcome, duration_ms=0,
                       prompt_tokens=max(0, tokens // 2),
                       completion_tokens=max(0, tokens - tokens // 2),
                       status=status, error=error)


def linkedin_research(query: str, *, lead=None) -> dict:
    """Research a company/person by LinkedIn vanity name (best-effort) and
    distill it through the reasoner into the vault."""
    live: dict = {"fetched": False}
    vanity = (query or "").strip().lstrip("@")
    ok, org, _err = linkedin.organization_by_vanity(vanity)
    if ok and org:
        posts_ok, posts, _ = linkedin.organization_posts(
            f"urn:li:organization:{org.get('id')}" if org.get("id") else str(org.get("urn") or ""), count=12)
        live = {
            "fetched": True,
            "name": org.get("name") or vanity,
            "description": (org.get("description") or "")[:800],
            "website": org.get("websiteUrl") or "",
            "specialities": org.get("specialities") or [],
            "follower_count": org.get("followerCount"),
            "recent_posts": [str(p.get("commentary") or "")[:300] for p in (posts or [])][:12],
        }
    chunks = vault_retrieve(f"{vanity} research intel segment", lead=lead,
                            kinds=("intel", "market_note", "offer"))
    messages = build_grounded_messages(
        RESEARCH_PROMPT, [f"[{c.kind}] {c.title}: {c.content[:900]}" for c in chunks],
        user_message=f"LinkedIn query: {vanity}\nLIVE DATA: {json.dumps(live, default=str)[:2500]}",
        context_token_cap=CONTEXT_TOKEN_CAP)
    out, _run = _reasoner_turn(messages, kind="linkedin_research", lead=lead)
    digest = json.dumps(out, default=str)[:1500]
    vault_ingest(kind="intel", title=f"LinkedIn research — {vanity}",
                 content=digest, lead=lead, keywords=f"{vanity} linkedin research",
                 source="cc:linkedin")
    return {"research": out, "linkedin_live": live}


def _own_recent_topics(limit: int = 10) -> list[str]:
    texts = []
    ok, posts, _ = linkedin.member_posts(count=limit)
    if ok:
        texts = [str(p.get("commentary") or "")[:400] for p in (posts or [])]
    if not texts:
        texts = list(CcVault.objects.filter(kind="market_note")
                     .order_by("-updated_at").values_list("title", flat=True)[:limit])
    return texts


def daily_house_topic(*, auto_publish: bool = False) -> dict:
    """Pick + draft (and optionally publish) today's house LinkedIn topic."""
    chunks = vault_retrieve("market note trend objection script offer topic",
                            kinds=("market_note", "objection", "offer", "script"))
    own = _own_recent_topics()
    messages = build_grounded_messages(
        TOPIC_PROMPT,
        [f"[{c.kind}] {c.title}: {c.content[:700]}" for c in chunks]
        + ([f"OWN RECENT POSTS (do not repeat): {json.dumps(own)[:1200]}"] if own else []),
        user_message="Choose today's topic. Date: " + __import__("datetime").date.today().isoformat(),
        context_token_cap=CONTEXT_TOKEN_CAP)
    started_resp = reasoner_completion(messages, max_tokens=1000)
    usage = started_resp.get("usage") or {}
    parsed = extract_json((started_resp.get("choices") or [{}])[0].get("message", {}).get("content") or "") or {}
    if not isinstance(parsed, dict) or not parsed.get("post_text"):
        return {"ok": False, "error": "reasoner returned no usable topic"}

    result = {"ok": True, "topic": parsed, "published": False, "urn": ""}
    if auto_publish:
        if not linkedin.is_configured():
            result["publish_error"] = "linkedin_not_configured"
        else:
            text = str(parsed.get("post_text") or "")
            tags = parsed.get("hashtags") or []
            if tags:
                text += "\n\n" + " ".join(str(t) for t in tags[:4])
            pub = linkedin.create_post(text, as_org=False)
            result["published"] = bool(pub.get("ok"))
            result["urn"] = pub.get("urn") or ""
            if not pub.get("ok"):
                result["publish_error"] = pub.get("error")
    _record("linkedin_topic", {
        "title": parsed.get("title"), "rationale": parsed.get("rationale"),
        "published": result["published"], "urn": result["urn"],
        "publish_error": result.get("publish_error", ""),
    }, tokens=int(usage.get("total_tokens") or 0))
    return result


def house_profile_audit() -> dict:
    """Audit the house profile; suggestions go to the run outcome + vault."""
    fields = linkedin.profile_fields()
    if not fields:
        _record("profile_audit", {"ok": False, "error": "linkedin_not_configured"},
                status="failed", error="linkedin_not_configured")
        raise ValueError("linkedin_not_configured")
    ok, posts, _ = linkedin.member_posts(count=10)
    payload = {
        "profile": fields,
        "recent_posts": ([str(p.get("commentary") or "")[:300] for p in (posts or [])][:10] if ok else []),
    }
    messages = [{"role": "system", "content": AUDIT_PROMPT},
                {"role": "user", "content": deepseek_client.prune_context(
                    json.dumps(payload, default=str), 1400)}]
    resp = reasoner_completion(messages, max_tokens=900)
    usage = resp.get("usage") or {}
    out = extract_json((resp.get("choices") or [{}])[0].get("message", {}).get("content") or "") or {}
    _record("profile_audit", out if isinstance(out, dict) else {"text": str(out)[:1000]},
            tokens=int(usage.get("total_tokens") or 0))
    if isinstance(out, dict):
        vault_ingest(kind="market_note", title="House profile audit",
                     content=json.dumps(out, default=str)[:1500],
                     keywords="profile audit headline cadence", source="cc:linkedin")
    return out if isinstance(out, dict) else {"text": str(out)[:1000]}
