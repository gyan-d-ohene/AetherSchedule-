"""API key management v2 — developer dashboard surface (features 2-4, 21-24, 79).

Mounted under /api/v1/dev/management/* with user JWT auth + RBAC
(api_keys.manage). New capabilities over the legacy /api/v1/api-keys surface:
  * publishable (pk_) vs secret (sk_) keys, live vs test mode
  * scoped permissions validated against the effective access profile
  * rotation with successor linkage (old key resolves → new key)
  * IP allowlists, optional per-key request caps, rate-tier overrides
  * legacy trial-state fields retained for API and data compatibility
Secrets are shown exactly once and stored hashed (+ Fernet for the widget
config flow). Legacy aeth_* keys keep working through the same rows.
"""
from __future__ import annotations

import secrets

from django.http import HttpResponse
from django.utils import timezone as dj_tz

from aether_shared.utils import hash_token, sha256_hex, utcnow

from core.api import ApiError, paginate
from core.audit import audit

from apps.devplatform.models import DeveloperProfile
from apps.devplatform.plans import (get_plan, normalize_plan_slug, plan_rate_tiers,
                                         rate_tier_allowed, resolve_dev_plan_slug, upgrade_hint)
from apps.devplatform.scopes import SCOPE_FAMILIES, validate_scopes
from apps.platform.api import _actor, _check_object_permission, _fernet_encrypt, _no_content, platform_org_route

TRIAL_DAYS_DEFAULT = 14


def key_dict(k, *, include_rotation: bool = True) -> dict:
    return {
        "id": str(k.id),
        "name": k.name,
        "prefix": k.key_prefix,
        "kind": getattr(k, "kind", "secret") or "secret",
        "mode": getattr(k, "mode", "live") or "live",
        "version": getattr(k, "version", 1) or 1,
        "scopes": list(k.scopes or []),
        "ip_allowlist": list(getattr(k, "ip_allowlist", None) or []),
        "monthly_call_cap": getattr(k, "monthly_call_cap", 0) or 0,
        "rate_tier_override": getattr(k, "rate_tier_override", "") or "",
        "is_trial": bool(getattr(k, "is_trial", False)),
        "trial_until": k.trial_until.isoformat() if getattr(k, "trial_until", None) else None,
        "notes": getattr(k, "notes", "") or "",
        "dev_plan": normalize_plan_slug(getattr(k, "dev_plan", "") or "standard"),
        "last_used_at": k.last_used_at.isoformat() if k.last_used_at else None,
        "expires_at": k.expires_at.isoformat() if k.expires_at else None,
        "revoked_at": k.revoked_at.isoformat() if k.revoked_at else None,
        "rotated_to": str(k.rotated_to_id) if getattr(k, "rotated_to_id", None) and include_rotation else None,
        "created_at": k.created_at.isoformat(),
    }


def _validate_ip_allowlist(entries) -> list[str]:
    if not isinstance(entries, list):
        raise ApiError(400, "invalid_field", "ip_allowlist must be a list of IPs/CIDRs.", details={"field": "ip_allowlist"})
    import ipaddress

    out = []
    for e in entries[:100]:
        s = str(e).strip()
        if not s:
            continue
        try:
            ipaddress.ip_network(s, strict=False)
        except ValueError:
            raise ApiError(400, "invalid_field", f"Invalid IP or CIDR: {s}", details={"field": "ip_allowlist"}) from None
        out.append(s)
    return out


def _plan_key_count(org) -> int:
    plan = get_plan(resolve_dev_plan_slug(org))
    return int(plan.get("max_keys", 1))


def _validated_rate_tier(value, plan_slug: str, plan: dict) -> str:
    """Access-profile rate tier. Only named tiers of the effective profile are accepted
    (plans.py matrix: standard/high/burst). "unlimited" is rejected outright —
    no plan exposes an ``unlimited_rate_tier`` entitlement."""
    tier = (str(value or "")).strip().lower()[:16]
    if not tier:
        return ""
    allowed = sorted(plan_rate_tiers(plan_slug))
    if tier == "unlimited" or not rate_tier_allowed(plan_slug, tier):
        reason = ("'unlimited' is not a supported rate tier; use a named tier."
                  if tier == "unlimited" else
                  f"rate_tier '{tier}' is not available on the {plan['name']} plan.")
        raise ApiError(400, "invalid_field", reason,
                       details={"field": "rate_tier", "allowed": allowed, "access_profile": plan_slug})
    return tier


@platform_org_route(methods=("GET", "POST"), perm="api_keys.manage")
def keys_collection(request, org_slug=None):
    from apps.platform.models import ApiKey

    if request.method == "GET":
        qs = ApiKey.objects.filter(org=request.org).order_by("-created_at")
        return paginate(request, qs, lambda k, **kw: key_dict(k))
    return _key_create(request)


def _key_create(request):
    from apps.platform.models import ApiKey

    from apps.devplatform.auth import new_publishable_key_pair, new_secret_key_pair

    org = request.org
    body = request.json
    name = (body.get("name") or "").strip()
    if not name:
        raise ApiError(400, "missing_field", "Field 'name' is required.", details={"field": "name"})

    plan_slug = resolve_dev_plan_slug(org)
    plan = get_plan(plan_slug)
    existing = ApiKey.objects.filter(org=org, revoked_at__isnull=True)
    max_keys = _plan_key_count(org)
    if max_keys != -1 and existing.count() >= max_keys:
        raise ApiError(
            403, "entitlement_required",
            f"The configured access profile allows {max_keys} active API key(s).",
            details={"feature": "max_keys", "limit": max_keys},
        )

    kind = (body.get("kind") or "secret").strip().lower()
    if kind not in ("secret", "publishable"):
        raise ApiError(400, "invalid_field", "kind must be 'secret' or 'publishable'.", details={"field": "kind"})
    mode = (body.get("mode") or "live").strip().lower()
    if mode not in ("live", "test"):
        raise ApiError(400, "invalid_field", "mode must be 'live' or 'test'.", details={"field": "mode"})

    if kind == "publishable":
        requested_scopes = ["read:event_types", "read:availability"]
        rejected = []
    else:
        family = plan.get("scopes", "standard")
        requested_scopes, rejected = validate_scopes(body.get("scopes") or [], family)
        if not requested_scopes:
            requested_scopes = ["read:event_types", "read:bookings", "read:availability", "read:usage"]
    if rejected:
        raise ApiError(400, "invalid_scopes",
                       "Scopes not enabled for this access profile: " + ", ".join(rejected),
                       details={"rejected": rejected, "access_profile": plan_slug})

    if kind == "secret":
        prefix, raw, _hint = new_secret_key_pair("test" if mode == "test" else "live")
    else:
        prefix, raw = new_publishable_key_pair("test" if mode == "test" else "live")

    trial = bool(body.get("trial")) and plan_slug == "standard" and mode == "live"
    expires_at = None
    if body.get("expires_at"):
        from apps.platform.api import _parse_date

        expires_at = _parse_date(body.get("expires_at"))

    key = ApiKey.objects.create(
        org=org,
        name=name,
        key_prefix=prefix,
        key_hash=hash_token(raw),
        secret_enc=_fernet_encrypt(raw),
        scopes=requested_scopes,
        created_by=_actor(request),
        expires_at=expires_at,
        kind=kind,
        mode=mode,
        version=1,
        ip_allowlist=_validate_ip_allowlist(body.get("ip_allowlist") or []) if plan.get("ip_allowlists") else [],
        monthly_call_cap=int(body.get("monthly_call_cap") or 0) if plan.get("spend_caps") else 0,
        rate_tier_override=_validated_rate_tier(body.get("rate_tier"), plan_slug, plan),
        dev_plan=plan_slug,
        is_trial=trial,
        trial_until=utcnow() + dj_tz.timedelta(days=TRIAL_DAYS_DEFAULT) if trial else None,
        notes=(body.get("notes") or "")[:300],
    )
    audit("api_key.created", actor_id=request.auth.user_id, org_id=str(org.id),
          target_type="api_key", target_id=str(key.id),
          metadata={"name": name, "prefix": prefix, "kind": kind, "mode": mode, "trial": trial},
          request=request)
    payload = key_dict(key)
    payload["secret"] = raw  # shown exactly once
    return {"key": payload}, 201


def _next_plan_with_more_keys(plan_slug: str) -> str:
    from apps.devplatform.plans import DEV_PLANS, PLAN_ORDER

    current = DEV_PLANS.get(plan_slug, {}).get("max_keys", 1)
    for slug in PLAN_ORDER:
        v = DEV_PLANS[slug].get("max_keys", 0)
        if v > current or v == -1:
            return slug
    return "standard"


@platform_org_route(methods=("PATCH", "DELETE"), perm="api_keys.manage")
def key_detail(request, org_slug=None, key_id=None):
    from apps.platform.models import ApiKey

    key = ApiKey.objects.filter(id=key_id).first()
    if not key:
        raise ApiError(404, "not_found", "API key not found.")
    _check_object_permission(request, key.org, "api_keys.manage")
    if request.method == "DELETE":
        if not key.revoked_at:
            key.revoked_at = utcnow()
            key.save(update_fields=["revoked_at"])
        audit("api_key.revoked", actor_id=request.auth.user_id, org_id=str(key.org_id),
              target_type="api_key", target_id=str(key.id), metadata={"prefix": key.key_prefix}, request=request)
        return _no_content()
    return _key_update(request, key)


def _key_update(request, key) -> dict:
    body = request.json
    changed = []
    if "name" in body:
        name = (body.get("name") or "").strip()
        if name:
            key.name = name
            changed.append("name")
    if "scopes" in body:
        plan = get_plan(getattr(key, "dev_plan", "") or resolve_dev_plan_slug(key.org))
        accepted, rejected = validate_scopes(body.get("scopes") or [], plan.get("scopes", "standard"))
        if rejected:
            raise ApiError(400, "invalid_scopes", "Scopes not enabled for this access profile: " + ", ".join(rejected),
                           details={"rejected": rejected})
        if not accepted:
            raise ApiError(400, "invalid_scopes", "At least one scope is required.")
        key.scopes = accepted
        changed.append("scopes")
    if "ip_allowlist" in body:
        key.ip_allowlist = _validate_ip_allowlist(body.get("ip_allowlist") or [])
        changed.append("ip_allowlist")
    if "monthly_call_cap" in body:
        plan = get_plan(getattr(key, "dev_plan", "") or resolve_dev_plan_slug(key.org))
        if not plan.get("spend_caps"):
            raise ApiError(403, "entitlement_required", "Per-key monthly call caps are not enabled for this access profile.",
                           details={"upgrade": upgrade_hint(getattr(key, "dev_plan", "") or resolve_dev_plan_slug(key.org), "spend_caps")})
        try:
            cap = max(0, int(body.get("monthly_call_cap") or 0))
        except (TypeError, ValueError):
            raise ApiError(400, "invalid_field", "monthly_call_cap must be a non-negative integer.",
                           details={"field": "monthly_call_cap"}) from None
        key.monthly_call_cap = cap
        changed.append("monthly_call_cap")
    if "rate_tier" in body:
        plan = get_plan(getattr(key, "dev_plan", "") or resolve_dev_plan_slug(key.org))
        key.rate_tier_override = _validated_rate_tier(body.get("rate_tier"),
                                                       getattr(key, "dev_plan", "") or resolve_dev_plan_slug(key.org),
                                                       plan)
        changed.append("rate_tier")
    if "notes" in body:
        key.notes = (body.get("notes") or "")[:300]
        changed.append("notes")
    if not changed:
        raise ApiError(400, "nothing_to_update", "No updatable fields supplied.")
    key.save()
    audit("api_key.updated", actor_id=request.auth.user_id, org_id=str(key.org_id),
          target_type="api_key", target_id=str(key.id), metadata={"fields": changed}, request=request)
    return key_dict(key)


@platform_org_route(methods=("POST",), perm="api_keys.manage")
def key_rotate(request, org_slug=None, key_id=None):
    """Rotate (feature 2): create successor with same scopes, link the old key
    to it, revoke the old key. The new secret is returned exactly once."""
    from apps.platform.models import ApiKey

    from apps.devplatform.auth import new_secret_key_pair

    key = ApiKey.objects.filter(id=key_id).first()
    if not key or key.org_id != request.org.id:
        raise ApiError(404, "not_found", "API key not found.")
    _check_object_permission(request, key.org, "api_keys.manage")
    mode = getattr(key, "mode", "live") or "live"
    prefix, raw, _hint = new_secret_key_pair(mode)
    successor = ApiKey.objects.create(
        org=key.org, name=key.name, key_prefix=prefix, key_hash=hash_token(raw),
        secret_enc=_fernet_encrypt(raw), scopes=key.scopes, created_by=_actor(request),
        expires_at=key.expires_at, kind=getattr(key, "kind", "secret") or "secret",
        mode=mode, version=(getattr(key, "version", 1) or 1) + 1,
        ip_allowlist=getattr(key, "ip_allowlist", None) or [],
        monthly_call_cap=getattr(key, "monthly_call_cap", 0) or 0,
        rate_tier_override=getattr(key, "rate_tier_override", "") or "",
        dev_plan=getattr(key, "dev_plan", "") or "",
        notes=getattr(key, "notes", "") or "",
    )
    key.rotated_to = successor
    key.rotated_at = utcnow()
    key.revoked_at = utcnow()
    key.save(update_fields=["rotated_to", "rotated_at", "revoked_at"])
    audit("api_key.rotated", actor_id=request.auth.user_id, org_id=str(key.org_id),
          target_type="api_key", target_id=str(key.id),
          metadata={"successor": str(successor.id)}, request=request)
    payload = key_dict(successor)
    payload["secret"] = raw  # shown exactly once
    return {"key": payload, "rotated_from": str(key.id)}, 201


@platform_org_route(methods=("GET",), perm="api_keys.manage")
def key_usage(request, org_slug=None, key_id=None):
    """Per-key usage + spend cap status (feature 24)."""
    from django.db.models import Sum

    from apps.platform.models import ApiKey
    from apps.devplatform.models import UsageHour

    key = ApiKey.objects.filter(id=key_id).first()
    if not key or key.org_id != request.org.id:
        raise ApiError(404, "not_found", "API key not found.")
    _check_object_permission(request, key.org, "api_keys.manage")
    month_start = utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    agg = UsageHour.objects.filter(api_key=key, hour__gte=month_start).aggregate(calls=Sum("calls"), errors=Sum("errors"))
    cap = getattr(key, "monthly_call_cap", 0) or 0
    used = int(agg["calls"] or 0)
    return {
        "key": key_dict(key),
        "month": {"calls": used, "errors": int(agg["errors"] or 0)},
        "cap": {"monthly_call_cap": cap, "percent_used": min(100, round(100 * used / cap)) if cap else None,
                "exceeded": bool(cap and used >= cap)},
    }
