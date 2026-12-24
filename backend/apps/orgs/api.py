"""orgs.api — organizations, memberships, invitations, teams, roles, audit,
export, ownership transfer and onboarding.

Org isolation: org-scoped routes go through ``org_route`` which resolves the
org from the ``<slug:org_slug>`` URL kwarg (so ``request.org`` resolves inside
core.api) and raises **404** (not 403) when the caller has no active membership
and is not a platform admin, so the existence of an organization is never
leaked. The RBAC permission itself is still enforced by core.api's perm
machinery (members without the permission get 403).
"""
from __future__ import annotations

import functools
import io
from datetime import date

from django.conf import settings
from django.http import HttpResponse
from django.db.models import Q

from core.api import ApiError, api_route, error_response, paginate
from core.auth import resolve_auth

from apps.orgs.services import (
    OrgError,
    accept_invitation,
    create_org,
    invite_member,
    org_export,
    set_member_role,
    transfer_ownership,
    unique_team_slug,
)

# --------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------


def _no_content() -> HttpResponse:
    return HttpResponse(status=204)


def _svc(fn, *args, **kwargs):
    """Call an apps.orgs.services function, mapping OrgError -> ApiError."""
    try:
        return fn(*args, **kwargs)
    except OrgError as exc:
        raise ApiError(exc.status, exc.code, exc.message) from exc


def _actor(request):
    from apps.accounts.models import User

    return User.objects.filter(id=request.auth.user_id).first()


def _resolve_org_from_kwargs(kwargs) -> "Organization | None":  # noqa: F821
    from apps.orgs.models import Organization

    slug = kwargs.get("org_slug")
    if not slug:
        return None
    return Organization.objects.filter(slug=slug, status__in=("active", "suspended")).first()


def _anti_enumeration(request, kwargs) -> None:
    """404 when the caller has no active membership in the target org.

    Runs before core.api's permission check so that non-members can never
    distinguish "org exists but you lack permission" from "org not found".
    Platform admins and correctly-scoped API keys pass through.
    """
    from apps.orgs.models import Membership

    org = _resolve_org_from_kwargs(kwargs)
    if org is None:
        raise ApiError(404, "not_found", "Organization not found.")
    ctx = resolve_auth(request)
    if ctx is None:
        return  # unauthenticated -> core.api returns 401
    if ctx.kind == "api_key":
        if ctx.org_id != str(org.id):
            raise ApiError(404, "not_found", "Organization not found.")
        return
    if ctx.is_platform_admin:
        return
    if not Membership.objects.filter(org_id=org.id, user_id=ctx.user_id, status="active").exists():
        raise ApiError(404, "not_found", "Organization not found.")


def org_route(methods=("GET",), *, perm: str, rate: str | None = None):
    """api_route wrapper for org-scoped endpoints: passes ``perm`` through to
    core.api (so request.org resolves) but 404s first for non-members."""

    def deco(view):
        protected = api_route(methods=methods, auth="user", perm=perm, rate=rate)(view)

        @functools.wraps(protected)
        def wrapper(request, *args, **kwargs):
            try:
                _anti_enumeration(request, kwargs)
            except ApiError as exc:
                return error_response(exc.status, exc.code, exc.message, exc.details)
            return protected(request, *args, **kwargs)

        return wrapper

    return deco


# --------------------------------------------------------------------------------------
# serializers
# --------------------------------------------------------------------------------------


def org_dict(o) -> dict:
    return {
        "id": str(o.id),
        "name": o.name,
        "slug": o.slug,
        "description": o.description,
        "logo": o.logo,
        "primary_color": o.primary_color,
        "secondary_color": o.secondary_color,
        "favicon": o.favicon,
        "custom_domain": o.custom_domain,
        "default_timezone": o.default_timezone,
        "default_locale": o.default_locale,
        "week_start": o.week_start,
        "currency": o.currency,
        "plan": "standard",
        "status": o.status,
        "owner_id": str(o.owner_id),
        "onboarding_completed": o.onboarding_completed,
        "created_at": o.created_at.isoformat(),
    }


def membership_dict(m) -> dict:
    u = m.user
    return {
        "id": str(m.id),
        "org_id": str(m.org_id),
        "user_id": str(u.id),
        "email": u.email,
        "full_name": u.full_name,
        "display_name": u.display_name,
        "avatar": u.avatar,
        "role": m.role,
        "status": m.status,
        "joined_at": m.joined_at.isoformat(),
    }


def invitation_dict(inv) -> dict:
    from aether_shared.utils import utcnow

    if inv.accepted_at:
        status = "accepted"
    elif inv.declined_at:
        status = "declined"
    elif inv.expires_at < utcnow():
        status = "expired"
    else:
        status = "pending"
    return {
        "id": str(inv.id),
        "org_id": str(inv.org_id),
        "email": inv.email,
        "role": inv.role,
        "status": status,
        "invited_by": str(inv.invited_by_id),
        "expires_at": inv.expires_at.isoformat(),
        "accepted_at": inv.accepted_at.isoformat() if inv.accepted_at else None,
        "declined_at": inv.declined_at.isoformat() if inv.declined_at else None,
        "created_at": inv.created_at.isoformat(),
        # NOTE: the raw token is never part of API responses.
    }


def team_dict(t) -> dict:
    members = [
        {"user_id": str(tm.user_id), "email": tm.user.email, "role": tm.role}
        for tm in t.memberships.select_related("user").order_by("created_at")
    ]
    return {
        "id": str(t.id),
        "org_id": str(t.org_id),
        "name": t.name,
        "slug": t.slug,
        "description": t.description,
        "color": t.color,
        "manager_id": str(t.manager_id) if t.manager_id else None,
        "round_robin_config": t.round_robin_config or {},
        "status": t.status,
        "member_count": len(members),
        "members": members,
        "created_at": t.created_at.isoformat(),
    }


def role_dict(r) -> dict:
    return {
        "key": r.key,
        "name": r.name,
        "permissions": list(r.permissions or []),
        "is_system": r.is_system,
        "created_at": r.created_at.isoformat() if getattr(r, "created_at", None) else None,
    }


def audit_dict(a) -> dict:
    return {
        "id": a.id,
        "action": a.action,
        "actor_user_id": str(a.actor_user_id) if a.actor_user_id else None,
        "actor_email": a.actor_user.email if a.actor_user else None,
        "target_type": a.target_type,
        "target_id": a.target_id,
        "metadata": a.metadata,
        "ip": a.ip,
        "created_at": a.created_at.isoformat(),
    }


# --------------------------------------------------------------------------------------
# organizations
# --------------------------------------------------------------------------------------


@api_route(methods=("GET", "POST"), auth="user")
def orgs_collection(request):
    from apps.orgs.models import Membership

    if request.method == "GET":
        ms = (
            Membership.objects.filter(user_id=request.auth.user_id, status="active")
            .select_related("org")
            .order_by("org__name")
        )
        items = [{**org_dict(m.org), "role": m.role} for m in ms]
        return {"items": items, "total": len(items)}

    # POST — create org (a personal workspace is auto-created at registration)
    name = (request.json.get("name") or "").strip()
    if not name:
        raise ApiError(400, "missing_field", "Field 'name' is required.")
    extra = {}
    if request.json.get("description") is not None:
        extra["description"] = str(request.json["description"])
    org = create_org(owner=_actor(request), name=name, **extra)
    return org_dict(org), 201


@org_route(methods=("GET",), perm="org.view")
def org_detail(request, org_slug):
    return org_dict(request.org)


@org_route(methods=("PATCH",), perm="org.edit")
def org_update(request, org_slug):
    org = request.org
    allowed = (
        "name", "description", "logo", "primary_color", "secondary_color", "favicon",
        "custom_domain", "default_timezone", "default_locale", "week_start", "currency",
    )
    changed = []
    for field in allowed:
        if field not in request.json:
            continue
        value = request.json[field]
        if field == "custom_domain":
            value = value or None
            if value:
                from apps.orgs.models import Organization

                from core.entitlements import enforce_feature

                enforce_feature(org, "custom_domain", "Custom domains")
                if Organization.objects.filter(custom_domain=value).exclude(id=org.id).exists():
                    raise ApiError(409, "custom_domain_taken", "This custom domain is already in use.")
        setattr(org, field, value)
        changed.append(field)
    if not changed:
        raise ApiError(400, "nothing_to_update", "No updatable fields supplied.")
    org.save()
    from core.audit import audit

    audit("org.updated", actor_id=request.auth.user_id, org_id=str(org.id),
          target_type="org", target_id=str(org.id), metadata={"fields": changed}, request=request)
    return org_dict(org)


@org_route(methods=("DELETE",), perm="org.delete")
def org_delete(request, org_slug):
    """Soft delete (owner-only via RBAC): status=deleted + deleted_at."""
    from aether_shared.utils import utcnow

    from core.audit import audit

    org = request.org
    org.status = "deleted"
    org.deleted_at = utcnow()
    org.save(update_fields=["status", "deleted_at"])
    audit("org.deleted", actor_id=request.auth.user_id, org_id=str(org.id),
          target_type="org", target_id=str(org.id), metadata={"slug": org.slug}, request=request)
    return _no_content()


def org_detail_route(request, org_slug):
    """Method dispatcher: GET->org.view, PATCH->org.edit, DELETE->org.delete."""
    handler = {"GET": org_detail, "PATCH": org_update, "DELETE": org_delete}.get(request.method)
    if not handler:
        return error_response(405, "method_not_allowed", f"{request.method} not allowed here")
    return handler(request, org_slug=org_slug)


# --------------------------------------------------------------------------------------
# org security policy
# --------------------------------------------------------------------------------------

AUDIT_EXPORT_MAX_ROWS = 50000


def _is_cidr(value: str) -> bool:
    import ipaddress

    try:
        ipaddress.ip_network(value.strip(), strict=False)
        return True
    except ValueError:
        return False


def _bounded_int(value, lo: int, hi: int, field: str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_field", f"Field '{field}' must be an integer.") from None
    if number < lo or number > hi:
        raise ApiError(400, "invalid_field", f"Field '{field}' must be between {lo} and {hi}.")
    return number


def _org_security_dict(o) -> dict:
    return {
        "require_2fa": bool(o.require_2fa),
        "ip_allowlist": list(o.ip_allowlist or []),
        "session_max_days": int(o.session_max_days),
        "audit_retention_days": int(o.audit_retention_days),
        "data_retention_days": int(o.data_retention_days),
    }


@org_route(methods=("GET", "PATCH"), perm="org.edit")
def org_security(request, org_slug):
    """GET/PATCH /api/v1/orgs/<slug>/security — the org security policy.

    perm "org.edit" (the strongest org-settings permission in the RBAC matrix:
    owner + org_admin only). require_2fa is additionally restricted to the
    owner/org_admin role so custom roles carrying org.edit cannot toggle it.
    ip_allowlist entries must be valid CIDR strings (empty list = allow all);
    retention/day bounds keep operator input sane."""
    from apps.orgs.models import Membership
    from core.audit import audit

    org = request.org
    if request.method == "PATCH":
        membership = Membership.objects.filter(
            org=org, user_id=request.auth.user_id, status="active"
        ).first()
        is_admin = bool(membership and membership.role in ("owner", "org_admin")) or request.auth.is_platform_admin
        changed = []
        if "require_2fa" in request.json:
            if not is_admin:
                raise ApiError(403, "forbidden", "Only the org owner or an org admin may toggle require_2fa.")
            org.require_2fa = bool(request.json["require_2fa"])
            changed.append("require_2fa")
        if "ip_allowlist" in request.json:
            value = request.json["ip_allowlist"]
            if not isinstance(value, list) or any(not isinstance(c, str) for c in value):
                raise ApiError(400, "invalid_allowlist", "Field 'ip_allowlist' must be a list of CIDR strings.")
            invalid = [c.strip() for c in value if not _is_cidr(c)]
            if invalid:
                raise ApiError(400, "invalid_cidr", f"Invalid CIDR entries: {', '.join(invalid)}")
            org.ip_allowlist = [c.strip() for c in value]
            changed.append("ip_allowlist")
        if "session_max_days" in request.json:
            org.session_max_days = _bounded_int(request.json["session_max_days"], 1, 365, "session_max_days")
            changed.append("session_max_days")
        if "audit_retention_days" in request.json:
            org.audit_retention_days = _bounded_int(request.json["audit_retention_days"], 1, 3650, "audit_retention_days")
            changed.append("audit_retention_days")
        if "data_retention_days" in request.json:
            org.data_retention_days = _bounded_int(request.json["data_retention_days"], 0, 3650, "data_retention_days")
            changed.append("data_retention_days")
        if not changed:
            raise ApiError(400, "nothing_to_update", "No security-policy fields supplied.")
        org.save(update_fields=changed)
        audit("org.security_updated", actor_id=request.auth.user_id, org_id=str(org.id),
              target_type="org", target_id=str(org.id), metadata={"fields": changed}, request=request)
    return _org_security_dict(org)


# --------------------------------------------------------------------------------------
# members
# --------------------------------------------------------------------------------------


@org_route(methods=("GET",), perm="org.view")
def members_list(request, org_slug):
    from apps.orgs.models import Membership

    qs = Membership.objects.filter(org=request.org, status="active").select_related("user").order_by("joined_at")
    return paginate(request, qs, membership_dict)


@org_route(methods=("PATCH", "DELETE"), perm="org.members.remove")
def member_detail(request, org_slug, membership_id):
    from apps.orgs.models import Membership

    m = Membership.objects.filter(org=request.org, id=membership_id).select_related("user").first()
    if not m:
        raise ApiError(404, "member_not_found", "Member not found in this organization.")

    if request.method == "PATCH":
        role = (request.json.get("role") or "").strip()
        if not role:
            raise ApiError(400, "missing_field", "Field 'role' is required.")
        if role == "owner":
            raise ApiError(400, "owner_immutable", "Transfer ownership instead of editing the owner role.")
        if role.startswith("custom:"):
            from apps.orgs.models import Role

            if not Role.objects.filter(org=request.org, key=role).exists():
                raise ApiError(400, "invalid_role", "Unknown role.")
        _svc(set_member_role, request.org, m, role, _actor(request))
        return membership_dict(m)

    # DELETE — remove member (owner cannot be removed)
    return _remove_member(request, m)


@org_route(methods=("POST",), perm="org.members.remove")
def member_remove(request, org_slug, membership_id):
    from apps.orgs.models import Membership

    m = Membership.objects.filter(org=request.org, id=membership_id).select_related("user").first()
    if not m:
        raise ApiError(404, "member_not_found", "Member not found in this organization.")
    return _remove_member(request, m)


def _remove_member(request, m) -> HttpResponse:
    from core.audit import audit

    if m.role == "owner":
        raise ApiError(400, "owner_immutable", "The owner cannot be removed. Transfer ownership first.")
    m.status = "removed"
    m.save(update_fields=["status"])
    audit("member.removed", actor_id=request.auth.user_id, org_id=str(request.org.id),
          target_type="membership", target_id=str(m.id),
          metadata={"removed_user_id": str(m.user_id)}, request=request)
    return _no_content()


# --------------------------------------------------------------------------------------
# invitations
# --------------------------------------------------------------------------------------


def _queue_invitation_email(org, inv, inviter) -> None:
    from core.mail import queue_email

    queue_email(
        key="org_invitation",
        to_email=inv.email,
        context={
            "invite_url": f"{settings.SITE_URL}/invite/accept?t={inv.raw_token}",
            "org_name": org.name,
            "inviter_name": inviter.name_for_display,
            "role": inv.role,
        },
        locale=org.default_locale,
    )


@org_route(methods=("GET",), perm="org.view")
def invitations_list(request, org_slug):
    from apps.orgs.models import OrganizationInvitation

    qs = OrganizationInvitation.objects.filter(
        org=request.org, accepted_at__isnull=True, declined_at__isnull=True
    ).order_by("-created_at")
    return paginate(request, qs, invitation_dict)


@org_route(methods=("POST",), perm="org.members.invite")
def invitations_create(request, org_slug):
    email = (request.json.get("email") or "").strip().lower()
    role = request.json.get("role") or "member"
    if not email:
        raise ApiError(400, "missing_field", "Field 'email' is required.")
    from apps.orgs.models import Membership
    from core.entitlements import enforce_limit

    enforce_limit(request.org, "max_members", Membership.objects.filter(org=request.org, status="active").count(), "team members")
    inv = _svc(invite_member, org=request.org, email=email, role=role, invited_by=_actor(request))
    _queue_invitation_email(request.org, inv, _actor(request))
    return invitation_dict(inv), 201


def invitations_route(request, org_slug):
    """Method dispatcher: GET->org.view, POST->org.members.invite."""
    handler = {"GET": invitations_list, "POST": invitations_create}.get(request.method)
    if not handler:
        return error_response(405, "method_not_allowed", f"{request.method} not allowed here")
    return handler(request, org_slug=org_slug)


@org_route(methods=("POST",), perm="org.members.invite", rate="10/3600")
def invitation_resend(request, org_slug, invitation_id):
    from datetime import timedelta

    from aether_shared.utils import hash_token, new_token, utcnow

    from apps.orgs.models import OrganizationInvitation
    from core.audit import audit

    inv = OrganizationInvitation.objects.filter(org=request.org, id=invitation_id).first()
    if not inv:
        raise ApiError(404, "invitation_not_found", "Invitation not found.")
    if inv.accepted_at or inv.declined_at:
        raise ApiError(409, "invitation_used", "This invitation was already used.")

    raw = new_token(24)
    inv.token_hash = hash_token(raw)
    inv.expires_at = utcnow() + timedelta(days=7)
    inv.save(update_fields=["token_hash", "expires_at"])
    inv.raw_token = raw
    _queue_invitation_email(request.org, inv, _actor(request))
    audit("member.invite_resent", actor_id=request.auth.user_id, org_id=str(request.org.id),
          target_type="invitation", target_id=str(inv.id), metadata={"email": inv.email}, request=request)
    return invitation_dict(inv)


@org_route(methods=("POST",), perm="org.members.invite")
def invitation_revoke(request, org_slug, invitation_id):
    from apps.orgs.models import OrganizationInvitation
    from core.audit import audit

    inv = OrganizationInvitation.objects.filter(org=request.org, id=invitation_id).first()
    if not inv:
        raise ApiError(404, "invitation_not_found", "Invitation not found.")
    audit("member.invite_revoked", actor_id=request.auth.user_id, org_id=str(request.org.id),
          target_type="invitation", target_id=str(inv.id), metadata={"email": inv.email}, request=request)
    inv.delete()
    return _no_content()


@api_route(methods=("POST",), auth="user", rate="20/3600")
def invitation_accept(request):
    token = (request.json.get("token") or "").strip()
    if not token:
        raise ApiError(400, "missing_field", "Field 'token' is required.")
    membership = _svc(accept_invitation, token, _actor(request))
    return {"membership": membership_dict(membership), "org": org_dict(membership.org)}


@api_route(methods=("POST",), auth="user", rate="20/3600")
def invitation_decline(request):
    from aether_shared.utils import hash_token, utcnow

    from apps.orgs.models import OrganizationInvitation
    from core.audit import audit

    token = (request.json.get("token") or "").strip()
    if not token:
        raise ApiError(400, "missing_field", "Field 'token' is required.")
    inv = OrganizationInvitation.objects.filter(token_hash=hash_token(token)).select_related("org").first()
    if not inv:
        raise ApiError(404, "invalid_invitation", "Invitation not found.")
    if inv.accepted_at:
        raise ApiError(409, "invitation_used", "This invitation was already used.")
    if not inv.declined_at:
        inv.declined_at = utcnow()
        inv.save(update_fields=["declined_at"])
        audit("member.invitation_declined", actor_id=request.auth.user_id, org_id=str(inv.org_id),
              target_type="invitation", target_id=str(inv.id), metadata={"email": inv.email}, request=request)
    return {"declined": True, "org": org_dict(inv.org), "membership": None}


# --------------------------------------------------------------------------------------
# teams
# --------------------------------------------------------------------------------------


def _get_team(request, team_slug):
    from apps.orgs.models import Team

    team = Team.objects.filter(org=request.org, slug=team_slug, deleted_at__isnull=True).first()
    if not team:
        raise ApiError(404, "team_not_found", "Team not found in this organization.")
    return team


@org_route(methods=("GET",), perm="teams.view")
def teams_list(request, org_slug):
    from apps.orgs.models import Team

    qs = Team.objects.filter(org=request.org, deleted_at__isnull=True).order_by("name")
    return paginate(request, qs, team_dict)


@org_route(methods=("POST",), perm="teams.manage")
def teams_create(request, org_slug):
    from apps.accounts.models import User
    from apps.orgs.models import Team
    from core.audit import audit

    name = (request.json.get("name") or "").strip()
    if not name:
        raise ApiError(400, "missing_field", "Field 'name' is required.")
    from apps.orgs.models import Team as _Team
    from core.entitlements import enforce_limit

    enforce_limit(request.org, "max_teams", _Team.objects.filter(org=request.org, deleted_at__isnull=True).count(), "teams")
    manager = None
    if request.json.get("manager_id"):
        manager = User.objects.filter(id=request.json["manager_id"]).first()
        if not manager:
            raise ApiError(400, "invalid_manager", "Manager user not found.")
        # 4.1: a team manager must belong to this org — an arbitrary user id
        # used to be accepted, pairing foreign users with org teams.
        from apps.orgs.models import Membership

        if not Membership.objects.filter(org=request.org, user=manager, status="active").exists():
            raise ApiError(400, "invalid_manager", "Manager must be an active member of this organization.")
    team = Team.objects.create(
        org=request.org,
        name=name,
        slug=unique_team_slug(request.org, name),
        description=request.json.get("description") or "",
        color=request.json.get("color") or "#0EA5E9",
        manager=manager,
    )
    audit("team.created", actor_id=request.auth.user_id, org_id=str(request.org.id),
          target_type="team", target_id=str(team.id), metadata={"name": team.name}, request=request)
    return team_dict(team), 201


def teams_route(request, org_slug):
    """Method dispatcher: GET->teams.view, POST->teams.manage."""
    handler = {"GET": teams_list, "POST": teams_create}.get(request.method)
    if not handler:
        return error_response(405, "method_not_allowed", f"{request.method} not allowed here")
    return handler(request, org_slug=org_slug)


@org_route(methods=("PATCH", "DELETE"), perm="teams.manage")
def team_detail(request, org_slug, team_slug):
    from core.audit import audit

    team = _get_team(request, team_slug)

    if request.method == "DELETE":
        from aether_shared.utils import utcnow

        team.deleted_at = utcnow()
        team.status = "archived"
        team.save(update_fields=["deleted_at", "status"])
        audit("team.deleted", actor_id=request.auth.user_id, org_id=str(request.org.id),
              target_type="team", target_id=str(team.id), metadata={"slug": team.slug}, request=request)
        return _no_content()

    allowed = ("name", "description", "color", "manager_id", "round_robin_config")
    changed = []
    for field in allowed:
        if field not in request.json:
            continue
        value = request.json[field]
        if field == "manager_id":
            from apps.accounts.models import User
            from apps.orgs.models import Membership

            manager = User.objects.filter(id=value).first() if value else None
            if value and not manager:
                raise ApiError(400, "invalid_manager", "Manager user not found.")
            if value and not Membership.objects.filter(org=request.org, user=manager, status="active").exists():
                raise ApiError(400, "invalid_manager", "Manager must be an active member of this organization.")
            team.manager = manager
        elif field == "round_robin_config":
            if not isinstance(value, dict):
                raise ApiError(400, "invalid_round_robin", "round_robin_config must be an object.")
            team.round_robin_config = value  # stored as given
        else:
            setattr(team, field, value)
        changed.append(field)
    if not changed:
        raise ApiError(400, "nothing_to_update", "No updatable fields supplied.")
    team.save()
    audit("team.updated", actor_id=request.auth.user_id, org_id=str(request.org.id),
          target_type="team", target_id=str(team.id), metadata={"fields": changed}, request=request)
    return team_dict(team)


@org_route(methods=("POST",), perm="teams.manage")
def team_members(request, org_slug, team_slug):
    from apps.accounts.models import User
    from apps.orgs.models import Membership, TeamMembership
    from core.audit import audit

    team = _get_team(request, team_slug)
    user_id = request.json.get("user_id")
    role = request.json.get("role") or "member"
    if not user_id:
        raise ApiError(400, "missing_field", "Field 'user_id' is required.")
    if role not in ("manager", "member"):
        raise ApiError(400, "invalid_role", "Team role must be manager or member.")
    user = User.objects.filter(id=user_id).first()
    if not user:
        raise ApiError(404, "user_not_found", "User not found.")
    if not Membership.objects.filter(org=request.org, user=user, status="active").exists():
        raise ApiError(400, "not_a_member", "User must be an organization member first.")
    tm, created = TeamMembership.objects.get_or_create(
        team=team, user=user, defaults={"role": role}
    )
    if not created:
        tm.role = role
        tm.save(update_fields=["role"])
    audit("team.member_added", actor_id=request.auth.user_id, org_id=str(request.org.id),
          target_type="team_membership", target_id=str(tm.id),
          metadata={"team_slug": team.slug, "user_id": str(user.id), "role": role}, request=request)
    return team_dict(team), 201


@org_route(methods=("DELETE",), perm="teams.manage")
def team_member_detail(request, org_slug, team_slug, user_id):
    from apps.orgs.models import TeamMembership
    from core.audit import audit

    team = _get_team(request, team_slug)
    tm = TeamMembership.objects.filter(team=team, user_id=user_id).first()
    if not tm:
        raise ApiError(404, "team_member_not_found", "User is not a member of this team.")
    audit("team.member_removed", actor_id=request.auth.user_id, org_id=str(request.org.id),
          target_type="team_membership", target_id=str(tm.id),
          metadata={"team_slug": team.slug, "user_id": str(tm.user_id)}, request=request)
    tm.delete()
    return _no_content()


# --------------------------------------------------------------------------------------
# roles
# --------------------------------------------------------------------------------------


@org_route(methods=("GET",), perm="org.view")
def roles_list(request, org_slug):
    from aether_shared.constants import ROLE_PERMISSIONS

    from apps.orgs.models import Role

    items: list[dict] = []
    seen: set[str] = set()
    # system templates persisted as rows (org=NULL)
    for r in Role.objects.filter(org__isnull=True, is_system=True).order_by("key"):
        items.append(role_dict(r))
        seen.add(r.key)
    # fallback: system templates from the shared permission matrix
    for key, perms in ROLE_PERMISSIONS.items():
        if key not in seen:
            items.append({"key": key, "name": key.replace("_", " ").title(),
                          "permissions": list(perms), "is_system": True, "created_at": None})
    # org custom roles
    for r in Role.objects.filter(org=request.org).order_by("key"):
        items.append(role_dict(r))
    return {"items": items, "total": len(items)}


@org_route(methods=("POST",), perm="org.roles.edit")
def roles_create(request, org_slug):
    from aether_shared.constants import PERMISSIONS
    from aether_shared.utils import slugify

    from apps.orgs.models import Role
    from core.audit import audit

    name = (request.json.get("name") or "").strip()
    if not name:
        raise ApiError(400, "missing_field", "Field 'name' is required.")
    perms = request.json.get("permissions")
    if not isinstance(perms, list):
        raise ApiError(400, "invalid_permissions", "Field 'permissions' must be a list.")
    invalid = [p for p in perms if p not in PERMISSIONS]
    if invalid:
        raise ApiError(400, "invalid_permission", f"Unknown permissions: {', '.join(invalid)}")
    key = f"custom:{slugify(name)}"
    if Role.objects.filter(org=request.org, key=key).exists():
        raise ApiError(409, "role_exists", "A role with this name already exists.")
    role = Role.objects.create(org=request.org, key=key, name=name, permissions=perms)
    audit("role.created", actor_id=request.auth.user_id, org_id=str(request.org.id),
          target_type="role", target_id=key, metadata={"permissions": perms}, request=request)
    return role_dict(role), 201


def roles_route(request, org_slug):
    """Method dispatcher: GET->org.view, POST->org.roles.edit."""
    handler = {"GET": roles_list, "POST": roles_create}.get(request.method)
    if not handler:
        return error_response(405, "method_not_allowed", f"{request.method} not allowed here")
    return handler(request, org_slug=org_slug)


def _get_custom_role(request, key):
    from apps.orgs.models import Role

    role = Role.objects.filter(org=request.org, key=key).first()
    if not role:
        raise ApiError(404, "role_not_found", "Role not found in this organization.")
    if role.is_system or not role.key.startswith("custom:"):
        raise ApiError(400, "system_role_immutable", "System role templates cannot be modified.")
    return role


@org_route(methods=("PATCH", "DELETE"), perm="org.roles.edit")
def role_detail(request, org_slug, key):
    from aether_shared.constants import PERMISSIONS

    from apps.orgs.models import Membership
    from core.audit import audit
    from core.permissions import invalidate_role_cache

    role = _get_custom_role(request, key)

    if request.method == "DELETE":
        if Membership.objects.filter(org=request.org, role=role.key, status="active").exists():
            raise ApiError(409, "role_in_use", "This role is assigned to members and cannot be deleted.")
        audit("role.deleted", actor_id=request.auth.user_id, org_id=str(request.org.id),
              target_type="role", target_id=role.key, request=request)
        role.delete()
        invalidate_role_cache(str(request.org.id))
        return _no_content()

    changed = []
    if "name" in request.json:
        name = (request.json["name"] or "").strip()
        if not name:
            raise ApiError(400, "missing_field", "Field 'name' cannot be empty.")
        role.name = name
        changed.append("name")
    if "permissions" in request.json:
        perms = request.json["permissions"]
        if not isinstance(perms, list):
            raise ApiError(400, "invalid_permissions", "Field 'permissions' must be a list.")
        invalid = [p for p in perms if p not in PERMISSIONS]
        if invalid:
            raise ApiError(400, "invalid_permission", f"Unknown permissions: {', '.join(invalid)}")
        role.permissions = perms
        changed.append("permissions")
    if not changed:
        raise ApiError(400, "nothing_to_update", "No updatable fields supplied.")
    role.save()
    invalidate_role_cache(str(request.org.id))
    audit("role.updated", actor_id=request.auth.user_id, org_id=str(request.org.id),
          target_type="role", target_id=role.key, metadata={"fields": changed}, request=request)
    return role_dict(role)


# --------------------------------------------------------------------------------------
# audit trail
# --------------------------------------------------------------------------------------


@org_route(methods=("GET",), perm="org.audit.view")
def audit_list(request, org_slug):
    from apps.platform.models import AuditLog

    qs = AuditLog.objects.filter(org=request.org).select_related("actor_user").order_by("-created_at")

    action = request.GET.get("action")
    if action:
        qs = qs.filter(action=action)
    actor = request.GET.get("actor_user_id")
    if actor:
        qs = qs.filter(actor_user_id=actor)
    date_from = request.GET.get("date_from")
    if date_from:
        try:
            qs = qs.filter(created_at__date__gte=date.fromisoformat(date_from))
        except ValueError:
            raise ApiError(400, "invalid_filter", "date_from must be YYYY-MM-DD.") from None
    date_to = request.GET.get("date_to")
    if date_to:
        try:
            qs = qs.filter(created_at__date__lte=date.fromisoformat(date_to))
        except ValueError:
            raise ApiError(400, "invalid_filter", "date_to must be YYYY-MM-DD.") from None
    q = request.GET.get("q")
    if q:
        # JSONB search: cast metadata to text + action substring match
        qs = qs.filter(Q(metadata__icontains=q) | Q(action__icontains=q))
    return paginate(request, qs, audit_dict)


_AUDIT_EXPORT_FIELDS = ["id", "action", "actor_user_id", "actor_email", "target_type",
                        "target_id", "metadata", "ip", "created_at"]


def _audit_export_row(a) -> dict:
    return {
        "id": a.id,
        "action": a.action,
        "actor_user_id": str(a.actor_user_id) if a.actor_user_id else None,
        "actor_email": a.actor_user.email if a.actor_user else None,
        "target_type": a.target_type,
        "target_id": a.target_id,
        "metadata": a.metadata,
        "ip": a.ip,
        "created_at": a.created_at.isoformat(),
    }


@org_route(methods=("GET",), perm="org.audit.view")
def audit_export(request, org_slug):
    """GET /api/v1/orgs/<slug>/audit/export?format=json|csv — streaming
    download of the org audit trail, capped at 50000 rows per export."""
    import csv
    import json as _json

    from apps.platform.models import AuditLog
    from django.http import StreamingHttpResponse

    fmt = (request.GET.get("format") or "json").lower()
    if fmt not in ("json", "csv"):
        raise ApiError(400, "invalid_format", "Query 'format' must be json or csv.")
    qs = (
        AuditLog.objects.filter(org=request.org)
        .select_related("actor_user")
        .order_by("created_at")[:AUDIT_EXPORT_MAX_ROWS]
    )

    if fmt == "csv":
        def csv_stream():
            buf = io.StringIO()
            writer = csv.DictWriter(buf, fieldnames=_AUDIT_EXPORT_FIELDS)
            writer.writeheader()
            yield buf.getvalue()
            buf.seek(0)
            buf.truncate(0)
            for row in qs.iterator(chunk_size=500):
                writer.writerow(_audit_export_row(row))
                yield buf.getvalue()
                buf.seek(0)
                buf.truncate(0)

        resp = StreamingHttpResponse(csv_stream(), content_type="text/csv")
        resp["Content-Disposition"] = f'attachment; filename="org-{request.org.slug}-audit.csv"'
    else:
        def json_stream():
            first = True
            yield "["
            for row in qs.iterator(chunk_size=500):
                yield ("" if first else ",") + _json.dumps(_audit_export_row(row), default=str)
                first = False
            yield "]"

        resp = StreamingHttpResponse(json_stream(), content_type="application/json")
        resp["Content-Disposition"] = f'attachment; filename="org-{request.org.slug}-audit.json"'
    return resp


# --------------------------------------------------------------------------------------
# export
# --------------------------------------------------------------------------------------


@org_route(methods=("GET",), perm="org.export")
def org_export_view(request, org_slug):
    from apps.platform.models import GeneratedReport
    from core.audit import audit

    data = org_export(request.org)
    row_count = sum(len(v) for v in data.values() if isinstance(v, list))
    GeneratedReport.objects.create(
        org=request.org,
        user=_actor(request),
        report_type="org_export",
        format="json",
        filters={},
        output_path="-",  # inline response, not a file
        row_count=row_count,
    )
    audit("org.exported", actor_id=request.auth.user_id, org_id=str(request.org.id),
          target_type="report", target_id="-", metadata={"row_count": row_count}, request=request)
    return data


# --------------------------------------------------------------------------------------
# ownership transfer
# --------------------------------------------------------------------------------------


@org_route(methods=("POST",), perm="org.owner_transfer")
def transfer_ownership_view(request, org_slug):
    from apps.accounts.models import User
    from apps.orgs.models import Membership

    user_id = request.json.get("user_id")
    if not user_id:
        raise ApiError(400, "missing_field", "Field 'user_id' is required.")
    new_owner = User.objects.filter(id=user_id, is_active=True).first()
    if not new_owner:
        raise ApiError(404, "user_not_found", "User not found.")
    if not Membership.objects.filter(org=request.org, user=new_owner, status="active").exists():
        raise ApiError(400, "not_a_member", "The new owner must be an active member of the organization.")
    _svc(transfer_ownership, request.org, new_owner, _actor(request))
    request.org.refresh_from_db()
    return org_dict(request.org)


# --------------------------------------------------------------------------------------
# onboarding
# --------------------------------------------------------------------------------------


def _onboarding_checklist(org) -> dict:
    from apps.orgs.models import Membership, OrganizationInvitation, Team
    from apps.scheduling.models import EventType

    return {
        "org_details_done": bool(org.description),
        "team_created": Team.objects.filter(org=org, deleted_at__isnull=True).exists(),
        "event_type_created": EventType.objects.filter(org=org, deleted_at__isnull=True).exists(),
        "member_invited": (
            OrganizationInvitation.objects.filter(org=org).exists()
            or Membership.objects.filter(org=org, status="active").count() > 1
        ),
    }


@org_route(methods=("GET",), perm="org.view")
def onboarding_detail(request, org_slug):
    return {"onboarding_completed": request.org.onboarding_completed,
            "checklist": _onboarding_checklist(request.org)}


@org_route(methods=("POST",), perm="org.edit")
def onboarding_complete(request, org_slug):
    from core.audit import audit

    org = request.org
    if not org.onboarding_completed:
        org.onboarding_completed = True
        org.save(update_fields=["onboarding_completed"])
        audit("org.onboarding_completed", actor_id=request.auth.user_id, org_id=str(org.id),
              target_type="org", target_id=str(org.id), request=request)
    return {"onboarding_completed": org.onboarding_completed, "checklist": _onboarding_checklist(org)}
