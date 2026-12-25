"""Outcome AI — closed-loop revenue attribution.

The chain: tracked link (/g/<token>) → click → lead → booking → revenue.
Every Ad Post CTA and published topic can carry an OutcomeLink; bookings
created with the outcome token are recorded as leads/bookings; Paystack
charge.success webhooks with an outcome token land as revenue events. A
weekly rollup writes the AI narrative ("this post brought 3 leads and $1,200")
into OutcomeSnapshot — turning the scheduler into a measurable revenue engine.
"""
from __future__ import annotations

import secrets
import logging

from aether_shared.utils import utcnow

from core import deepseek_client

from apps.growth import gating
from apps.growth.models import OutcomeEvent, OutcomeLink, OutcomeSnapshot

log = logging.getLogger("aether.growth.outcome")

NARRATIVE_PROMPT = (
    "You are the growth analyst writing a SHORT weekly revenue report for a business on "
    "AetherSchedule. Given the tracked-link statistics JSON, write 3-5 sentences: the single "
    "best post and why, the funnel numbers (clicks → leads → revenue), one concrete next "
    "action. Plain prose, no headings, no numbers re-invention — only the facts given."
)


def _new_token() -> str:
    return secrets.token_urlsafe(9)[:12].replace("-", "a").replace("_", "b")


def ensure_link(org, target_url: str, *, label: str = "", post=None, topic=None) -> OutcomeLink:
    """Get-or-create the trackable link for (org, target, post/topic)."""
    target_url = (target_url or "").strip()[:500]
    if not target_url:
        raise ValueError("target_url required")
    qs = OutcomeLink.objects.filter(org=org, target_url=target_url)
    if post is not None:
        qs = qs.filter(post=post)
    elif topic is not None:
        qs = qs.filter(topic=topic)
    else:
        qs = qs.filter(post=None, topic=None)
    link = qs.first()
    if link:
        return link
    settings = gating.settings_for_org(org)
    if not settings.outcome_tracking:
        # tracking off → return a stub (still functional, just no /g/ wrapper)
        link = OutcomeLink(org=org, token=_new_token(), label=label, target_url=target_url)
        link.save()
        return link
    link = OutcomeLink(org=org, token=_new_token(), label=label[:120], target_url=target_url,
                       post=post, topic=topic)
    link.save()
    return link


def link_public_url(link: OutcomeLink, request=None) -> str:
    from django.conf import settings as dj_settings

    base = (getattr(dj_settings, "FRONTEND_URL", "") or "").rstrip("/")
    return f"{base}/g/{link.token}"


def track_click(token: str, *, meta: dict | None = None) -> OutcomeLink | None:
    """One click on /g/<token>. Idempotent per request by design (counts all)."""
    link = OutcomeLink.objects.filter(token=token).first()
    if not link:
        return None
    OutcomeLink.objects.filter(pk=link.pk).update(clicks=link.clicks + 1, last_click_at=utcnow())
    OutcomeEvent.objects.create(link=link, kind="click", meta=meta or {})
    return link


def record_lead(org, token: str, *, ref: str = "", meta: dict | None = None) -> bool:
    """A lead landed via the tracked link (booking created / contact form)."""
    link = OutcomeLink.objects.filter(token=token, org=org).first()
    if not link:
        return False
    OutcomeLink.objects.filter(pk=link.pk).update(leads=link.leads + 1)
    OutcomeEvent.objects.create(link=link, kind="lead", ref=ref[:120], meta=meta or {})
    return True


def record_booking(org, token: str, *, booking_ref: str, meta: dict | None = None) -> bool:
    link = OutcomeLink.objects.filter(token=token, org=org).first()
    if not link:
        return False
    OutcomeEvent.objects.create(link=link, kind="booking", ref=booking_ref[:120], meta=meta or {})
    return True


def record_revenue(org, *, amount_minor: int, ref: str = "", token: str = "",
                   meta: dict | None = None) -> bool:
    """Revenue attributed via Paystack metadata.outcome_token (full matrix
    levels only enforce at the dashboard level — recording never blocks)."""
    if amount_minor <= 0:
        return False
    link = OutcomeLink.objects.filter(token=token, org=org).first() if token else None
    if link is None:
        # fall back to the org's most recently clicked link (best-effort attribution)
        link = OutcomeLink.objects.filter(org=org).exclude(clicks=0).order_by("-last_click_at").first()
    if link is None:
        return False
    OutcomeLink.objects.filter(pk=link.pk).update(
        conversions=link.conversions + 1, revenue_minor=link.revenue_minor + int(amount_minor))
    OutcomeEvent.objects.create(link=link, kind="revenue", ref=ref[:120],
                                amount_minor=int(amount_minor), meta=meta or {})
    return True


def extract_outcome_token(request) -> str:
    """Pull the outcome token from header/param the mobile/web client carries."""
    tok = (request.headers.get("X-Aether-Outcome") or
           (request.GET.get("otk") if getattr(request, "GET", None) else "") or
           ((request.json or {}).get("otk") if getattr(request, "json", None) else "") or "")
    return str(tok)[:16]


def summary(org, days: int = 30) -> dict:
    """Dashboard payload: totals, funnel, per-link table, latest narrative."""
    since = utcnow() - __import__("datetime").timedelta(days=days)
    links = OutcomeLink.objects.filter(org=org)
    totals = {
        "clicks": sum(l.clicks for l in links),
        "leads": sum(l.leads for l in links),
        "conversions": sum(l.conversions for l in links),
        "revenue_minor": sum(l.revenue_minor for l in links),
        "tracked_links": links.count(),
    }
    events = OutcomeEvent.objects.filter(link__org=org, occurred_at__gte=since).count()
    latest_snapshot = OutcomeSnapshot.objects.filter(org=org).order_by("-period_start").first()
    level = gating.feature(org, "outcome_attribution") or 0
    return {
        "level": level,
        "level_label": ("none", "clicks + leads", "clicks + leads + revenue")[min(level, 2)],
        "days": days,
        "totals": totals,
        "events_in_window": events,
        "links": [{
            "token": l.token, "label": l.label, "url": link_public_url(l),
            "clicks": l.clicks, "leads": l.leads, "conversions": l.conversions,
            "revenue": round(l.revenue_minor / 100, 2),
        } for l in links.order_by("-clicks", "-revenue_minor")[:20]],
        "latest_narrative": latest_snapshot.narrative if latest_snapshot else "",
    }


def weekly_rollup(org) -> OutcomeSnapshot:
    """Aggregate last week's funnel + write the AI narrative. Runs in beat."""
    import datetime as dt

    today = utcnow().date()
    period_end = today - dt.timedelta(days=today.weekday())  # last Sunday
    period_start = period_end - dt.timedelta(days=6)
    links = OutcomeLink.objects.filter(org=org, created_at__date__lte=today)
    clicks = sum(l.clicks for l in links)
    leads = sum(l.leads for l in links)
    conversions = sum(l.conversions for l in links)
    revenue = sum(l.revenue_minor for l in links)
    best = max(links, key=lambda l: (l.revenue_minor, l.clicks), default=None)
    stats = {
        "period": [str(period_start), str(period_end)],
        "clicks": clicks, "leads": leads, "conversions": conversions,
        "revenue_usd": round(revenue / 100, 2),
        "best_link": {"label": getattr(best, "label", ""), "clicks": getattr(best, "clicks", 0),
                      "revenue_usd": round(getattr(best, "revenue_minor", 0) / 100, 2)},
        "links": [{"label": l.label, "clicks": l.clicks, "leads": l.leads,
                   "revenue_usd": round(l.revenue_minor / 100, 2)}
                  for l in links.order_by("-revenue_minor")[:8]],
    }
    narrative = ""
    model = ""
    try:
        messages = [{"role": "system", "content": NARRATIVE_PROMPT},
                    {"role": "user", "content": deepseek_client.prune_context(_json_dumps(stats), 400)}]
        model = deepseek_client.CHAT_MODEL_DEFAULT
        narrative = deepseek_client.chat_text(messages, max_tokens=300)
    except Exception:  # noqa: BLE001
        log.exception("outcome narrative failed")
    snapshot, _ = OutcomeSnapshot.objects.update_or_create(
        org=org, period_start=period_start,
        defaults={
            "period_end": period_end, "posts_tracked": links.count(),
            "clicks": clicks, "leads": leads, "conversions": conversions,
            "revenue_minor": revenue, "best_link": best,
            "narrative": (narrative or "")[:4000], "model": model,
        })
    return snapshot


def _json_dumps(obj) -> str:
    import json

    return json.dumps(obj, ensure_ascii=False, default=str)
