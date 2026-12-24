"""Platform-administration permission model — differentiated Admin / Operator
roles, shared by the Django administrator panel and any API surface.

The platform provides operational administration through two differentiated
roles that replace the old single is_platform_admin flag:

  superadmin ("Platform Admin")
    Full control. Everything an operator can do, plus the dangerous surfaces:
    .env dashboard + kill switches, system settings, feature flags, legal
    pages, CMS, AI configuration, operator management, impersonation and
    destructive org/user actions.

  operator ("Support Operator")
    Day-to-day support with NO access to money-adjacent or destructive
    surfaces: users, organizations, teams, bookings, audit, security events,
    reports, health and developer-platform moderation.

Enforcement is server-side first: every scope-gated view raises 403 for a
role that lacks the scope. UIs mirror the same map to hide nav items, but
hiding alone is never the security boundary.

V5: the operator console moved into the Django administrator panel
(apps.control.admin_site). The helpers below accept either a Django ``User``
(session-based admin access) or an ``HttpRequest`` with an authenticated
platform-staff user. The old ctl-token helpers remain for compatibility.

Usage:
    from apps.control.permissions import user_has_scope, require_scope

    user_has_scope(request.user, "env.manage")          # session admin
    require_scope(request, "settings.manage")           # inline guard
"""
from __future__ import annotations

from functools import wraps

ROLES = ("superadmin", "operator")

# --------------------------------------------------------------------------------------
# scope catalog — the single source of truth shared by backend + console
# --------------------------------------------------------------------------------------

SCOPE_CATALOG: dict[str, str] = {
    "users.view": "Browse user accounts",
    "users.manage": "Suspend / unsuspend users, revoke sessions, bulk actions",
    "users.impersonate": "Impersonate a user (support sessions)",
    "orgs.view": "Browse organizations",
    "orgs.manage": "Suspend / activate organizations",
    "orgs.delete": "Delete organizations (destructive)",
    "teams.view": "Browse teams",
    "bookings.view": "Browse bookings and event types",
    "bookings.manage": "Cancel / confirm bookings on behalf of support",
    "audit.view": "Read the audit log and security events",
    "reports.view": "Run and save BI reports, export data",
    "health.view": "Read system health",
    "devplatform.moderate": "Developer-platform moderation: app reviews, incidents, maintenance, changelog, anomalies",
    "ai.use": "Use the AI copilot and approve/reject proposed actions",
    "ai.configure": "Change AI mode and configuration",
    "settings.manage": "System settings, feature flags, legal pages, CMS",
    "env.manage": ".env dashboard: secrets, providers, kill switches, rotation",
    "operators.manage": "Create platform staff and change console roles",
}

# Role -> scope set. "superadmin" implicitly holds every scope; the explicit
# list is what the console shows on the role card.
OPERATOR_SCOPES: tuple[str, ...] = (
    "users.view", "users.manage",
    "orgs.view", "orgs.manage",
    "teams.view",
    "bookings.view", "bookings.manage",
    "audit.view",
    "reports.view",
    "health.view",
    "devplatform.moderate",
    "ai.use",
)

SUPERADMIN_SCOPES: tuple[str, ...] = tuple(SCOPE_CATALOG.keys())

ROLE_SCOPES: dict[str, set[str]] = {
    "superadmin": set(SUPERADMIN_SCOPES),
    "operator": set(OPERATOR_SCOPES),
}


def role_of_user(user) -> str:
    """Console role of a platform-staff user ('superadmin' fallback)."""
    role = getattr(user, "operator_role", "") or ""
    return role if role in ROLES else "superadmin" if getattr(user, "is_superuser", False) else "operator"


def request_role(request) -> str | None:
    """Platform role of the caller: session user (Django admin) or JWT auth."""
    user = getattr(request, "ctl_user", None)
    if user is None:
        user = getattr(request, "user", None)  # Django session (administrator panel)
        if user is not None and not getattr(user, "is_authenticated", False):
            user = None
        if user is None:
            auth = getattr(request, "auth", None)
            user_id = getattr(auth, "user_id", None) if auth is not None else None
            if not user_id:
                return None
            from apps.accounts.models import User

            user = User.objects.filter(id=user_id, is_platform_admin=True).first()
            if user is None:
                return None
    if not getattr(user, "is_platform_admin", False):
        return None
    return role_of_user(user)


def has_scope(request_or_user, scope: str) -> bool:
    """True when the caller's role grants ``scope``.

    Accepts a Django ``User`` (administrator-panel session) or an
    ``HttpRequest`` (JWT/session API surfaces)."""
    if hasattr(request_or_user, "operator_role") or not hasattr(request_or_user, "user"):
        user = request_or_user
        role = role_of_user(user) if getattr(user, "is_platform_admin", False) else None
    else:
        role = request_role(request_or_user)
    if role is None:
        return False
    return scope in ROLE_SCOPES.get(role, set())


def require_scope(request, scope: str) -> None:
    """Raise 403 unless the caller's role grants ``scope``."""
    from core.api import ApiError

    role = request_role(request)
    if role is None:
        raise ApiError(403, "forbidden", "Your role does not grant access to this surface.")
    if scope not in ROLE_SCOPES.get(role, set()):
        raise ApiError(
            403, "forbidden",
            "This surface requires the Platform Admin role.",
            details={"required_scope": scope, "role": role,
                     "role_scopes": sorted(ROLE_SCOPES.get(role, set()))},
        )


def scope_decorator(scope: str):
    """Generic decorator wrapper used by ctl_route / staff_route(scope=...)."""

    def deco(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            require_scope(request, scope)
            return view(request, *args, **kwargs)

        return wrapper

    return deco


def scopes_for_role(role: str) -> list[str]:
    return sorted(ROLE_SCOPES.get(role if role in ROLES else "operator", set()))
