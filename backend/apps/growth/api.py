"""Growth Engine — REST surface (/api/v1/growth/*).

Business-side endpoints are org-scoped and tier-gated; the click tracker is
public (it is the redirect target inside published posts).

  GET   settings / PATCH settings                  automation switches
  GET   topics?date= / POST topics/generate        Self-Driving Profile
  POST  topics/<id>/approve|skip|publish
  GET   audits / POST audits/run|<id>/apply|dismiss
  GET   radar / POST radar/watch / DELETE radar/watch/<id> / POST radar/digest
  GET   predictive/best-times
  GET   outcome/summary / POST outcome/links
  GET   dashboard                                  combined snapshot
"""
from __future__ import annotations

import functools
import logging

from django.http import JsonResponse
from django.utils import timezone

from core.api import ApiError, api_route

from apps.billing.tiers import UpgradeRequired
from apps.billing.usage import resolve_business_org
from apps.growth import audits, gating, outcome, predictive, radar, topics
from apps.growth.models import (CompetitorWatch, DailyTopic, OutcomeLink, ProfileAudit,
                                RadarDigest)

log = logging.getLogger("aether.growth.api")


def _user(request):
    from apps.accounts.models import User

    u = User.objects.filter(id=request.auth.user_id, is_active=True).first()
    if not u:
        raise ApiError(401, "account_unavailable", "Account is unavailable.")
    return u


def _org(request):
    org = resolve_business_org(_user(request))
    if org is None:
        raise ApiError(403, "business_account_required",
                       "Growth features require a business account (create or own an organization).")
    return org


def gated(view):
    """Convert UpgradeRequired into the 402 + upgrade-path payload."""
    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        try:
            return view(*args, **kwargs)
        except UpgradeRequired as exc:
            return gating.upgrade_response(exc)
    return wrapper


def _serialize_topic(t: DailyTopic) -> dict:
    return {
        "id": str(t.id), "for_date": t.for_date.isoformat(), "slot": t.slot,
        "title": t.title, "angle": t.angle, "hook": t.hook, "body": t.body_draft,
        "hashtags": t.hashtags, "platform": t.platform, "source": t.source,
        "rationale": t.rationale, "status": t.status,
        "scheduled_at": t.scheduled_at.isoformat() if t.scheduled_at else None,
        "published_at": t.published_at.isoformat() if t.published_at else None,
        "linkedin_urn": t.linkedin_urn,
    }


def _serialize_audit(a: ProfileAudit) -> dict:
    return {
        "id": str(a.id), "kind": a.kind, "score": a.score, "previous_score": a.previous_score,
        "strengths": a.strengths, "issues": a.issues, "recommendations": a.recommendations,
        "summary": a.summary, "status": a.status,
        "applied_at": a.applied_at.isoformat() if a.applied_at else None,
        "created_at": a.created_at.isoformat(),
    }


# --------------------------------------------------------------------------------------
# settings
# --------------------------------------------------------------------------------------

@api_route(methods=("GET",), auth="user", rate="120/60")
@gated
def settings_get(request):
    from apps.billing import tiers as tier_matrix

    org = _org(request)
    s = gating.settings_for_org(org)
    tier = gating.active_tier(org)
    return JsonResponse({
        "settings": {
            "auto_topics": s.auto_topics, "auto_publish": s.auto_publish,
            "auto_audits": s.auto_audits, "radar_enabled": s.radar_enabled,
            "predictive_enabled": s.predictive_enabled,
            "outcome_tracking": s.outcome_tracking,
            "topic_hour_utc": s.topic_hour_utc, "channels": s.channels,
        },
        "tier": tier,
        "features": tier_matrix.features_for(tier),
        "quota": {"audits_left_this_month": gating.quota_audits_left(org)},
    })


@api_route(methods=("PATCH",), auth="user", rate="60/60")
@gated
def settings_patch(request):
    org = _org(request)
    s = gating.settings_for_org(org)
    body = request.json or {}
    for field in ("auto_topics", "auto_publish", "auto_audits", "radar_enabled",
                  "predictive_enabled", "outcome_tracking"):
        if field in body:
            setattr(s, field, bool(body[field]))
    if "topic_hour_utc" in body:
        try:
            s.topic_hour_utc = max(0, min(23, int(body["topic_hour_utc"])))
        except (TypeError, ValueError):
            raise ApiError(400, "invalid_field", "topic_hour_utc must be 0-23.") from None
    if "channels" in body:
        allowed = {"mobile", "linkedin"}
        s.channels = [str(c)[:16] for c in (body["channels"] or []) if c in allowed][:6]
    s.save()
    return JsonResponse({"ok": True})


# --------------------------------------------------------------------------------------
# topics (Self-Driving Profile)
# --------------------------------------------------------------------------------------

@api_route(methods=("GET",), auth="user", rate="120/60")
@gated
def topics_list(request):
    org = _org(request)
    date = (request.GET.get("date") or timezone.localdate().isoformat())[:10]
    qs = DailyTopic.objects.filter(org=org, for_date=date).order_by("slot")
    return JsonResponse({"date": date, "cap": topics.topics_cap(org),
                         "topics": [_serialize_topic(t) for t in qs]})


@api_route(methods=("POST",), auth="user", rate="12/3600")
@gated
def topics_generate(request):
    org = _org(request)
    force = bool((request.json or {}).get("force"))
    items = topics.generate_daily_topics(org, force=force)
    return JsonResponse({"topics": [_serialize_topic(t) for t in items]})


def _topic_or_404(org, topic_id) -> DailyTopic:
    t = DailyTopic.objects.filter(id=topic_id, org=org).first()
    if not t:
        raise ApiError(404, "not_found", "Topic not found.")
    return t


@api_route(methods=("POST",), auth="user", rate="60/60")
@gated
def topic_approve(request, topic_id):
    t = _topic_or_404(_org(request), topic_id)
    t.status = "approved"
    t.save(update_fields=["status", "updated_at"])
    predictive.schedule_topics(_org(request))
    return JsonResponse({"ok": True, "topic": _serialize_topic(t)})


@api_route(methods=("POST",), auth="user", rate="60/60")
@gated
def topic_skip(request, topic_id):
    t = _topic_or_404(_org(request), topic_id)
    t.status = "skipped"
    t.save(update_fields=["status", "updated_at"])
    return JsonResponse({"ok": True})


@api_route(methods=("POST",), auth="user", rate="20/3600")
@gated
def topic_publish(request, topic_id):
    org = _org(request)
    t = _topic_or_404(org, topic_id)
    channel = ((request.json or {}).get("channel") or "").strip()
    if channel not in ("linkedin", "mobile"):
        raise ApiError(400, "invalid_channel", "Choose channel: 'linkedin' or 'mobile'.")
    if channel == "linkedin":
        gating.require(org, "content_channels", 2)  # linkedin is a 2nd channel
        result = topics.publish_to_linkedin(org, t)
        return JsonResponse(result)
    raise ApiError(400, "mobile_channel_note",
                   "For the mobile feed attach a video: create the post with topic_id="
                   + str(t.id) + " and this topic is marked published automatically.")


# --------------------------------------------------------------------------------------
# audits
# --------------------------------------------------------------------------------------

@api_route(methods=("GET",), auth="user", rate="120/60")
@gated
def audits_list(request):
    org = _org(request)
    qs = ProfileAudit.objects.filter(org=org).order_by("-created_at")[:25]
    return JsonResponse({"audits": [_serialize_audit(a) for a in qs],
                         "quota_left": gating.quota_audits_left(org)})


@api_route(methods=("POST",), auth="user", rate="10/3600")
@gated
def audits_run(request):
    org = _org(request)
    kind = ((request.json or {}).get("kind") or "mobile").strip()
    if kind not in ("mobile", "linkedin"):
        raise ApiError(400, "invalid_kind", "kind must be 'mobile' or 'linkedin'.")
    if kind == "linkedin":
        gating.require(org, "content_channels", 2)
    try:
        audit = audits.run_profile_audit(org, kind)
    except ValueError as exc:
        if str(exc) == "linkedin_not_connected":
            raise ApiError(503, "linkedin_not_configured",
                           "LinkedIn is not connected. Connect it in the admin panel first.") from None
        if str(exc) == "no_mobile_profile":
            raise ApiError(404, "no_profile", "Create the mobile business profile first.") from None
        raise
    return JsonResponse({"audit": _serialize_audit(audit)})


@api_route(methods=("POST",), auth="user", rate="30/3600")
@gated
def audit_apply(request, audit_id):
    org = _org(request)
    a = ProfileAudit.objects.filter(id=audit_id, org=org).first()
    if not a:
        raise ApiError(404, "not_found", "Audit not found.")
    return JsonResponse(audits.apply_audit(a))


@api_route(methods=("POST",), auth="user", rate="30/3600")
@gated
def audit_dismiss(request, audit_id):
    org = _org(request)
    a = ProfileAudit.objects.filter(id=audit_id, org=org).first()
    if not a:
        raise ApiError(404, "not_found", "Audit not found.")
    a.status = "dismissed"
    a.save(update_fields=["status", "updated_at"])
    return JsonResponse({"ok": True})


# --------------------------------------------------------------------------------------
# competitor radar
# --------------------------------------------------------------------------------------

@api_route(methods=("GET",), auth="user", rate="60/60")
@gated
def radar_state(request):
    org = _org(request)
    digest = RadarDigest.objects.filter(org=org).order_by("-for_date").first()
    watches = CompetitorWatch.objects.filter(org=org).order_by("name")
    return JsonResponse({
        "watches": [{"id": str(w.id), "name": w.name, "platform": w.platform,
                     "vanity_name": w.vanity_name, "active": w.active} for w in watches],
        "watch_limit": gating.feature(org, "competitor_radar_rivals"),
        "latest_digest": None if digest is None else {
            "for_date": digest.for_date.isoformat(), "cadence": digest.cadence,
            "gaps": digest.gaps, "narrative": digest.narrative,
        },
    })


@api_route(methods=("POST",), auth="user", rate="30/3600")
@gated
def radar_watch_add(request):
    org = _org(request)
    body = request.json or {}
    name = str(body.get("name") or "").strip()
    if not name:
        raise ApiError(400, "missing_field", "Field 'name' is required.")
    platform = str(body.get("platform") or "linkedin")
    if platform not in ("linkedin", "mobile"):
        raise ApiError(400, "invalid_platform", "platform must be 'linkedin' or 'mobile'.")
    gating.require_radar_slot(org)
    watch = CompetitorWatch(org=org, name=name[:200], platform=platform,
                            vanity_name=str(body.get("vanity_name") or "")[:120])
    if body.get("mobile_org_slug"):
        from apps.orgs.models import Organization

        watch.mobile_org = Organization.objects.filter(
            slug=str(body["mobile_org_slug"])[:80]).first()
    watch.save()
    return JsonResponse({"ok": True, "id": str(watch.id)})


@api_route(methods=("DELETE",), auth="user", rate="30/3600")
@gated
def radar_watch_remove(request, watch_id):
    org = _org(request)
    deleted, _ = CompetitorWatch.objects.filter(id=watch_id, org=org).delete()
    if not deleted:
        raise ApiError(404, "not_found", "Watch entry not found.")
    return JsonResponse({"ok": True})


@api_route(methods=("POST",), auth="user", rate="6/3600")
@gated
def radar_digest_run(request):
    org = _org(request)
    gating.require(org, "competitor_radar_rivals", 1)
    payload = radar.radar_digest(org)
    return JsonResponse(payload)


# --------------------------------------------------------------------------------------
# predictive + outcome + dashboard
# --------------------------------------------------------------------------------------

@api_route(methods=("GET",), auth="user", rate="120/60")
@gated
def predictive_best_times(request):
    org = _org(request)
    ctype = (request.GET.get("content_type") or "video").strip()
    if ctype not in ("video", "ad", "story", "linkedin"):
        raise ApiError(400, "invalid_type", "Unknown content_type.")
    return JsonResponse({"content_type": ctype, "slots": predictive.best_times(org, ctype)})


@api_route(methods=("GET",), auth="user", rate="120/60")
@gated
def outcome_summary(request):
    org = _org(request)
    try:
        days = max(7, min(365, int(request.GET.get("days") or 30)))
    except (TypeError, ValueError):
        days = 30
    return JsonResponse(outcome.summary(org, days=days))


@api_route(methods=("POST",), auth="user", rate="30/3600")
@gated
def outcome_link_create(request):
    org = _org(request)
    body = request.json or {}
    target = str(body.get("target_url") or "").strip()
    if not target:
        raise ApiError(400, "missing_field", "Field 'target_url' is required.")
    gating.require(org, "outcome_attribution", 1)
    link = outcome.ensure_link(org, target, label=str(body.get("label") or "")[:120])
    return JsonResponse({"ok": True, "token": link.token, "url": outcome.link_public_url(link)})


@api_route(methods=("GET",), auth="user", rate="120/60")
@gated
def dashboard(request):
    """One combined snapshot for the mobile Growth tab."""
    org = _org(request)
    tier = gating.active_tier(org)
    best = predictive.best_times(org, "video", limit=3)
    digest = RadarDigest.objects.filter(org=org).order_by("-for_date").first()
    snap = outcome.summary(org, days=30)
    return JsonResponse({
        "tier": tier,
        "features": {
            "topics_per_day": gating.feature(org, "topics_per_day"),
            "audits_left": gating.quota_audits_left(org),
            "radar_limit": gating.feature(org, "competitor_radar_rivals"),
            "predictive": bool(gating.feature(org, "predictive_scheduling")),
            "outcome_level": gating.feature(org, "outcome_attribution"),
        },
        "topics_today": [_serialize_topic(t) for t in DailyTopic.objects.filter(
            org=org, for_date=timezone.localdate()).order_by("slot")],
        "best_times": best,
        "radar": {"narrative": digest.narrative if digest else "",
                  "gaps": digest.gaps[:3] if digest else []},
        "outcome": {"totals": snap["totals"], "level": snap["level"]},
        "latest_audit": (lambda a: None if a is None else _serialize_audit(a))(
            ProfileAudit.objects.filter(org=org).order_by("-created_at").first()),
    })


# --------------------------------------------------------------------------------------
# public click tracker (mounted at site root /g/<token>)
# --------------------------------------------------------------------------------------

def outcome_click(request, token: str):
    """Public redirect: /g/<token> → target URL, recording the click."""
    from django.conf import settings as dj_settings

    link = outcome.track_click(token, meta={"ip_hash": _ip_hash(request)})
    if link is None:
        return JsonResponse({"error": {"code": "not_found", "message": "Unknown link."}}, status=404)
    from django.shortcuts import redirect

    target = link.target_url or (dj_settings.FRONTEND_URL or "/")
    resp = redirect(target)
    resp["Cache-Control"] = "no-store"
    return resp


def _ip_hash(request) -> str:
    import hashlib

    ip = request.META.get("REMOTE_ADDR", "") or ""
    return hashlib.sha256(ip.encode()).hexdigest()[:12]
