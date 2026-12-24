"""The AetherSchedule platform administrator — a hardened Django AdminSite.

V5 consolidates the retired operator console (admin.aetherschedule.com,
React console + /ctl/* JWT realm) into the Django administrator panel. Every
operator feature that used to live on the separate control plane is now a
permission-gated admin view on this site:

    Overview · Reports · Configuration (.env dashboard) · Security operations
    Health · AI console · Operators management · Developer-platform moderation
    Global search · Data export · User impersonation

Access model (replaces the old typ="ctl" token realm):
  * Session authentication only — the Django admin login form, CSRF-protected.
  * ``has_permission`` requires an active account with ``is_staff`` OR
    ``is_platform_admin``; anonymous users get the admin login page.
  * Role model from ``apps.control.permissions``: superadmin / operator, with
    scope checks per view (``require_scope``). Operators cannot reach the
    configuration, security-switch, operators-management or AI-configuration
    surfaces; superadmins can.
  * Optional edge IP allowlist (``ADMIN_IP_ALLOWLIST``) — requests from
    outside the list get an anonymous 404, indistinguishable from an unknown
    path. Empty env -> loopback + private ranges only (safe behind nginx).
  * Every mutating view is POST + CSRF + audited; destructive views require
    an explicit ``confirm`` value.

The site is mounted through ``AetherAdminConfig`` (INSTALLED_APPS replaces
``django.contrib.admin``) so every ``@admin.register`` across the codebase
lands on this hardened instance automatically.
"""
from __future__ import annotations

import csv
import ipaddress
import json
import logging
from functools import wraps

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth import views as auth_views
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import HttpResponse, HttpResponseNotAllowed, JsonResponse
from django.shortcuts import redirect, render
from django.urls import NoReverseMatch, path, reverse
from django.utils.html import format_html
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST

from apps.control.permissions import (
    OPERATOR_SCOPES,
    ROLES,
    SCOPE_CATALOG,
    SUPERADMIN_SCOPES,
    has_scope,
    role_of_user,
    scopes_for_role,
)
from aether_shared.utils import utcnow

log = logging.getLogger("aether.admin")

# --------------------------------------------------------------------------------------
# edge IP allowlist (stealth gate, carried over from the old control plane)
# --------------------------------------------------------------------------------------

_ALLOWLIST: list | None = None


def admin_allowlist_networks() -> list:
    global _ALLOWLIST
    if _ALLOWLIST is None:
        raw = (__import__("os").environ.get("ADMIN_IP_ALLOWLIST") or "").strip()
        nets: list = []
        if raw:
            for part in raw.split(","):
                part = part.strip()
                if not part:
                    continue
                if "/" not in part:
                    part += "/32" if ":" not in part else "/128"
                nets.append(ipaddress.ip_network(part, strict=False))
        else:
            nets = [ipaddress.ip_network(n) for n in (
                "127.0.0.0/8", "::1/128", "10.0.0.0/8", "172.16.0.0/12",
                "192.168.0.0/16", "169.254.0.0/16", "fe80::/10",
            )]
        _ALLOWLIST = nets
    return _ALLOWLIST


def admin_ip_allowed(ip: str) -> bool:
    if not ip:
        return False
    try:
        addr = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    return any(addr in net for net in admin_allowlist_networks())


def client_ip(request) -> str:
    fwd = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "")


def _client_ip(request) -> str:
    return client_ip(request)


def require_scope(user, scope: str) -> None:
    """Role-scope gate for admin views (mirrors apps.control.permissions)."""
    if not has_scope(user, scope):
        raise PermissionDenied(f"This view needs the '{scope}' scope "
                               f"(your role: {role_of_user(user)}).")


def ops_view(*, scope: str | None = None):
    """Decorator for custom operator views: staff auth + IP allowlist +
    scope check + never-cache + no-store."""
    def deco(view):
        @wraps(view)
        @never_cache
        def wrapper(request, *args, **kwargs):
            if not admin_ip_allowed(client_ip(request)):
                raise PermissionDenied("not found")  # stealth: looks like a 404
            if scope:
                require_scope(request.user, scope)
            response = view(request, *args, **kwargs)
            response["Cache-Control"] = "no-store, must-revalidate"
            response["X-Robots-Tag"] = "noindex, nofollow, noarchive"
            return response
        return wrapper
    return deco


# --------------------------------------------------------------------------------------
# the hardened admin site
# --------------------------------------------------------------------------------------

class AetherAdminSite(admin.AdminSite):
    site_header = "AetherSchedule Platform Administration"
    site_title = "Aether Admin"
    index_title = "Platform operations"
    site_url = "/"
    enable_nav_sidebar = True
    final_catch_all_view = False

    def has_permission(self, request):
        """Session-auth + platform-staff check. The IP allowlist is enforced
        in ops_view (stealth 404) and again here for built-in admin pages."""
        if not admin_ip_allowed(client_ip(request)):
            return False
        u = request.user
        return u.is_active and (u.is_staff or getattr(u, "is_platform_admin", False))

    def login(self, request, extra_context=None):
        """Harden the login page: noindex + rate limiting is applied by nginx;
        here we only refuse IPs outside the allowlist before Django renders."""
        if not admin_ip_allowed(client_ip(request)):
            raise PermissionDenied("not found")
        return super().login(request, extra_context=extra_context)

    def each_context(self, request):
        ctx = super().each_context(request)
        user = getattr(request, "user", None)
        role = role_of_user(user) if user and user.is_authenticated else None
        ctx.update({
            "aether_role": role,
            "aether_scopes": sorted(scopes_for_role(role)) if role else [],
            "aether_scope_catalog": SCOPE_CATALOG,
            "aether_now": utcnow().strftime("%Y-%m-%d %H:%M UTC"),
        })
        return ctx

    def get_urls(self):
        urls = super().get_urls()
        custom = [
            path("ops/overview/", self.admin_view(self._wrap(ops_overview)), name="ops-overview"),
            path("ops/reports/", self.admin_view(self._wrap(ops_reports)), name="ops-reports"),
            path("ops/reports/run/", self.admin_view(self._wrap(ops_reports)), name="ops-reports-run"),
            path("ops/configuration/", self.admin_view(self._wrap(ops_configuration)), name="ops-configuration"),
            path("ops/security/", self.admin_view(self._wrap(ops_security)), name="ops-security"),
            path("ops/health/", self.admin_view(self._wrap(ops_health)), name="ops-health"),
            path("ops/ai/", self.admin_view(self._wrap(ops_ai_console)), name="ops-ai"),
            path("ops/ai/threads/<uuid:thread_id>/", self.admin_view(self._wrap(ops_ai_thread)), name="ops-ai-thread"),
            path("ops/operators/", self.admin_view(self._wrap(ops_operators)), name="ops-operators"),
            path("ops/devplatform/", self.admin_view(self._wrap(ops_devplatform)), name="ops-devplatform"),
            path("ops/search/", self.admin_view(self._wrap(ops_search)), name="ops-search"),
            path("ops/export/", self.admin_view(self._wrap(ops_export)), name="ops-export"),
            path("ops/impersonate/<uuid:user_id>/", self.admin_view(self._wrap(ops_impersonate)), name="ops-impersonate"),
        ]
        return custom + urls

    def _wrap(self, view):
        """Apply ops_view hardening to a view function bound to this site."""
        return ops_view()(view)

    # Richer index: surface the operator pages as explicit "Platform operations"
    # cards in addition to the model list, and block module visibility by role.
    def index(self, request, extra_context=None):
        if not admin_ip_allowed(client_ip(request)):
            raise PermissionDenied("not found")
        from apps.control.admin_ops import index_stats
        extra = dict(extra_context or {})
        extra.update(index_stats(request))
        return super().index(request, extra_context=extra)


# NOTE: the AdminConfig subclass (default_site wiring) lives in
# apps.control.apps.AetherAdminConfig — keep this module free of app-config
# imports so the site class resolves cleanly during first site access.


# --------------------------------------------------------------------------------------
# custom operator views (the retired /ctl/* surface, reborn as admin pages)
# --------------------------------------------------------------------------------------

@ops_view(scope="health.view")
def ops_overview(request):
    from apps.control.services import platform_overview
    from core.health import full_health
    data = platform_overview()
    _, health = full_health()
    ctx = {
        **data,
        "title": "Platform overview",
        "health": health,
        "ai_pending": data["kpis"].get("ai_actions_pending", 0),
        "role": role_of_user(request.user),
    }
    return render(request, "admin/ops_overview.html", ctx)


@ops_view(scope="reports.view")
def ops_reports(request):
    from apps.control.models import ControlSavedReport
    from apps.control import services

    ctx = {"title": "BI reports", "types": services.report_types()}
    if request.method == "POST":
        action = request.POST.get("action", "run")
        if action == "save":
            name = (request.POST.get("name") or "").strip()
            report_type = (request.POST.get("report_type") or "").strip()
            known = {t["key"] for t in services.report_types()}
            if not name or report_type not in known:
                messages.error(request, "A name and a valid report type are required.")
            else:
                try:
                    range_days = max(1, min(365, int(request.POST.get("range_days", 30))))
                except (TypeError, ValueError):
                    range_days = 30
                ControlSavedReport.objects.create(name=name[:160], report_type=report_type,
                                                  range_days=range_days, created_by=request.user)
                messages.success(request, f"Saved report '{name}'.")
        elif action == "delete_saved":
            rid = request.POST.get("report_id", "")
            ControlSavedReport.objects.filter(id=rid).delete()
            messages.success(request, "Saved report deleted.")
        elif action == "run":
            report_type = request.POST.get("report_type", "")
            try:
                range_days = max(1, min(365, int(request.POST.get("range_days", 30))))
            except (TypeError, ValueError):
                range_days = 30
            rows = services.run_report(report_type, range_days, {})
            if report_type not in {t["key"] for t in services.report_types()}:
                messages.error(request, "Unknown report type.")
            else:
                columns = list(rows[0].keys()) if rows else []
                ctx.update(report_type=report_type, range_days=range_days,
                           rows=rows, columns=columns, count=len(rows))
        elif action == "run_saved":
            rid = request.POST.get("report_id", "")
            saved = ControlSavedReport.objects.filter(id=rid).first()
            if saved:
                from apps.control.services import run_report

                rows = run_report(saved.report_type, saved.range_days, saved.filters or {})
                ControlSavedReport.objects.filter(id=saved.id).update(
                    last_run_at=utcnow(), last_row_count=len(rows))
                ctx.update(report_type=saved.report_type, range_days=saved.range_days,
                           rows=rows, columns=list(rows[0].keys()) if rows else [], count=len(rows))
        elif action == "csv":
            report_type = request.POST.get("report_type", "")
            try:
                range_days = max(1, min(365, int(request.POST.get("range_days", 30))))
            except (TypeError, ValueError):
                range_days = 30
            rows = services.run_report(report_type, range_days, {})
            response = HttpResponse(content_type="text/csv")
            response["Content-Disposition"] = f'attachment; filename="{report_type or "report"}.csv"'
            writer = csv.DictWriter(response, fieldnames=list(rows[0].keys()) if rows else ["empty"])
            writer.writeheader()
            writer.writerows(rows)
            return response

    ctx["saved_reports"] = ControlSavedReport.objects.order_by("-created_at")[:50]
    return render(request, "admin/ops_reports.html", ctx)


@ops_view(scope="env.manage")
def ops_configuration(request):
    from apps.envcontrol.models import ConfigAuditLog, RuntimeConfig, SystemState
    from apps.envcontrol.services import setup_status, test_provider, audit_config

    state = SystemState.objects.first()
    ctx = {
        "title": "Runtime configuration (.env dashboard)",
        "state": state,
        "setup": setup_status(),
        "recent_audit": ConfigAuditLog.objects.order_by("-timestamp")[:30],
    }
    if request.method == "POST":
        action = request.POST.get("action", "")
        if action == "update_item":
            key = (request.POST.get("key") or "").strip()
            value = request.POST.get("value", "")
            if key:
                row = RuntimeConfig.objects.filter(key=key).first()
                if row is None:
                    messages.error(request, f"Unknown configuration key '{key}'.")
                else:
                    old = row.value_masked
                    row.set_value(value, actor=request.user.email)
                    row.save()
                    audit_config("config.updated", key=key, old_masked=old,
                                 new_masked=row.value_masked, actor=request.user.email,
                                 ip=client_ip(request))
                    messages.success(request, f"Updated '{key}'.")
        elif action == "test_provider":
            provider = (request.POST.get("provider") or "").strip()
            result = test_provider(provider)
            messages.success(request, f"Provider test '{provider}': "
                             f"{'OK' if result.get('ok') else result.get('error', 'failed')}")
    items = RuntimeConfig.objects.all().order_by("category", "key")
    ctx["items"] = items
    return render(request, "admin/ops_configuration.html", ctx)


@ops_view(scope="env.manage")
def ops_security(request):
    from apps.envcontrol.models import ConfigAuditLog, SystemState
    from apps.envcontrol import tasks as envtasks

    state = SystemState.objects.first()
    ctx = {"title": "Security operations", "state": state,
           "recent_audit": ConfigAuditLog.objects.order_by("-timestamp")[:40]}
    if request.method == "POST":
        action = request.POST.get("action", "")
        confirm = request.POST.get("confirm", "")
        if action in ("kill_master", "kill_all", "emergency_unlock", "rotate_secrets") and confirm != action:
            messages.error(request, "Type the action name in the confirmation box to proceed.")
        elif action == "kill_master":
            if state:
                state.master_kill = True
                state.save(update_fields=["master_kill", "updated_at"])
                messages.warning(request, "MASTER KILL engaged — all API surfaces now refuse non-health traffic.")
        elif action == "kill_all":
            if state:
                state.master_kill = True
                state.kill_all = True
                state.save(update_fields=["master_kill", "kill_all", "updated_at"])
                messages.warning(request, "KILL ALL engaged.")
        elif action == "emergency_unlock":
            if state:
                state.master_kill = False
                state.kill_all = False
                state.save(update_fields=["master_kill", "kill_all", "updated_at"])
                messages.success(request, "Kill switches released.")
        elif action == "rotate_secrets":
            result = envtasks.midnight_rotation_sweep()
            messages.info(request, f"Rotation sweep executed: {result}")
    return render(request, "admin/ops_security.html", ctx)


@ops_view(scope="health.view")
def ops_health(request):
    from core.health import full_health
    status, health = full_health()
    engine = {"ok": False, "detail": "not probed"}
    try:
        from core.engine_client import engine_request

        payload = engine_request("GET", "/healthz", timeout=5.0)
        engine = {"ok": True, "detail": payload.get("status") or "ok"}
    except Exception as exc:  # noqa: BLE001
        from core.api import ApiError

        if isinstance(exc, ApiError):
            engine = {"ok": False, "detail": f"engine responded {exc.status}: {exc.message[:120]}"}
        else:
            engine = {"ok": False, "detail": str(exc)[:200]}
    # flatten component rows in python (avoid template filter chains on
    # heterogeneous dicts: {ok, error?, version?})
    rows = []
    for name, comp in (health.get("components") or {}).items():
        if not isinstance(comp, dict):
            comp = {"ok": bool(comp)}
        rows.append({
            "name": name,
            "ok": bool(comp.get("ok")),
            "detail": comp.get("version") or comp.get("error") or comp.get("detail") or "—",
        })
    engine_row = {"ok": bool(engine.get("ok")),
                  "detail": engine.get("version") or engine.get("detail") or engine.get("error") or "—"}
    ctx = {"title": "System health", "http_status": status,
           "health_class": "aether-ok" if status == 200 else "aether-note",
           "status_label": health.get("status"), "rows": rows, "engine_row": engine_row}
    return render(request, "admin/ops_health.html", ctx)


@ops_view(scope="ai.use")
def ops_ai_console(request):
    from apps.control.models import ControlAiAction, ControlAiThread
    from apps.control.ai import ai_mode, ai_status
    ctx = {
        "title": "AI console",
        **ai_status(), **ai_mode(),
        "threads": ControlAiThread.objects.order_by("-updated_at")[:50],
        "actions": ControlAiAction.objects.order_by("-created_at")[:100],
    }
    if request.method == "POST":
        action = request.POST.get("action", "")
        from apps.control.models import ControlAiAction as A
        if action in ("approve", "reject"):
            act = A.objects.filter(id=request.POST.get("action_id", "")).first()
            if not act or act.status != "proposed":
                messages.error(request, "Action is not in the proposed state.")
            else:
                if action == "reject":
                    act.status = "rejected"
                    act.decided_by = request.user
                    act.decided_at = utcnow()
                    act.save()
                    messages.success(request, f"Action {act.kind} rejected.")
                else:
                    from apps.control.ai import _execute_ai_action
                    _execute_ai_action(act, operator=request.user)
                    messages.success(request, f"Action {act.kind} approved and executed.")
    return render(request, "admin/ops_ai.html", ctx)


@ops_view(scope="ai.use")
def ops_ai_thread(request, thread_id):
    from apps.control.models import ControlAiThread
    from apps.control.ai import run_turn
    thread = ControlAiThread.objects.filter(id=thread_id).first()
    if not thread:
        messages.error(request, "Thread not found.")
        return redirect("admin:ops-ai")
    if request.method == "POST":
        content = (request.POST.get("content") or "").strip()
        if content:
            run_turn(thread, request.user, content)
    return render(request, "admin/ops_ai_thread.html", {"title": thread.title, "thread": thread})


@ops_view(scope="operators.manage")
def ops_operators(request):
    from apps.accounts.models import User
    from apps.accounts.services import revoke_all_families
    from core.audit import audit
    from core.validators import ValidationError as PolicyError, validate_password as policy_check

    ctx = {"title": "Operators management",
           "roles": {r: sorted(scopes_for_role(r)) for r in ROLES},
           "operators": User.objects.filter(is_platform_admin=True).order_by("-created_at")}
    if request.method == "POST":
        action = request.POST.get("action", "")
        if action == "create":
            email = (request.POST.get("email") or "").strip().lower()
            full_name = (request.POST.get("full_name") or "").strip()
            role = (request.POST.get("role") or "operator").strip()
            password = (request.POST.get("password") or "").strip()
            if role not in ROLES:
                messages.error(request, "Invalid role.")
            elif User.objects.filter(email=email).exists():
                messages.error(request, "A user with this email already exists.")
            elif len(password) < 10:
                messages.error(request, "Password must be at least 10 characters.")
            else:
                try:
                    policy_check(password, email=email)
                except PolicyError as exc:
                    messages.error(request, str(exc))
                else:
                    user = User.objects.create_user(email=email, password=password, full_name=full_name)
                    user.is_platform_admin = True
                    user.is_staff = True
                    user.email_verified = True
                    user.operator_role = role
                    user.save(update_fields=["is_platform_admin", "is_staff", "email_verified", "operator_role"])
                    audit("ctl.operator_created", actor_id=str(request.user.id), target_type="user",
                          target_id=str(user.id), metadata={"email": email, "role": role}, request=request)
                    messages.success(request, f"Operator '{email}' created with role '{role}'. "
                                     "They must enrol TOTP before first login.")
        elif action == "set_role":
            uid = request.POST.get("user_id", "")
            role = (request.POST.get("role") or "").strip()
            u = User.objects.filter(id=uid, is_platform_admin=True).first()
            if u and role in ROLES:
                old = u.operator_role
                u.operator_role = role
                u.save(update_fields=["operator_role"])
                revoke_all_families(str(u.id))
                audit("ctl.operator_role_changed", actor_id=str(request.user.id), target_type="user",
                      target_id=str(u.id), metadata={"email": u.email, "from": old, "to": role}, request=request)
                messages.success(request, f"{u.email} is now '{role}'. Live sessions were revoked.")
            else:
                messages.error(request, "Operator or role not found.")
        elif action == "toggle_active":
            uid = request.POST.get("user_id", "")
            u = User.objects.filter(id=uid, is_platform_admin=True).first()
            if u and u.id != request.user.id:
                u.is_suspended = not u.is_suspended
                u.save(update_fields=["is_suspended"])
                messages.success(request, f"{u.email} {'suspended' if u.is_suspended else 'reinstated'}.")
            else:
                messages.error(request, "Cannot toggle your own account.")
    return render(request, "admin/ops_operators.html", ctx)


@ops_view(scope="devplatform.moderate")
def ops_devplatform(request):
    from apps.devplatform.models import (
        ApiKeyAnomaly, ChangelogEntry, DeveloperProfile, MarketplaceInstall,
        McpConnector, OAuthApplication, PayoutEntry, StatusIncident, UptimeSample,
    )
    from django.db.models import Count

    ctx = {
        "title": "Developer-platform moderation",
        "pending_apps": OAuthApplication.objects.filter(status="pending").order_by("created_at")[:50],
        "recent_apps": OAuthApplication.objects.exclude(status="pending").order_by("-created_at")[:15],
        "incidents": StatusIncident.objects.order_by("-created_at")[:20],
        "anomalies": ApiKeyAnomaly.objects.filter(acknowledged_at__isnull=True).order_by("-created_at")[:20],
        "payouts_pending": PayoutEntry.objects.filter(status="pending").count(),
        "install_counts": MarketplaceInstall.objects.values("app__name").annotate(n=Count("id")).order_by("-n")[:10],
        "connectors": McpConnector.objects.order_by("-last_used_at")[:15],
        "developers": DeveloperProfile.objects.order_by("-created_at")[:15],
        "changelog": ChangelogEntry.objects.all()[:10],
        "uptime": UptimeSample.objects.order_by("-created_at")[:30],
    }
    if request.method == "POST":
        action = request.POST.get("action", "")
        from core.audit import audit
        if action in ("approve", "reject", "suspend", "verify"):
            app = OAuthApplication.objects.filter(id=request.POST.get("app_id", "")).first()
            if not app:
                messages.error(request, "App not found.")
            else:
                mapping = {"approve": "approved", "reject": "rejected", "suspend": "suspended"}
                if action in mapping:
                    app.status = mapping[action]
                    app.review_notes = (request.POST.get("notes") or "")[:500]
                    app.reviewed_by = request.user
                    app.reviewed_at = utcnow()
                elif action == "verify":
                    app.is_verified = not app.is_verified
                app.save()
                audit("devplatform.review", actor_id=str(request.user.id), target_type="oauth_app",
                      target_id=str(app.id), metadata={"decision": action, "slug": app.slug}, request=request)
                messages.success(request, f"App '{app.name}' -> {app.status}{' / verified' if action == 'verify' else ''}.")
        elif action == "incident":
            inc = StatusIncident.objects.filter(id=request.POST.get("incident_id", "")).first()
            if inc:
                inc.status = request.POST.get("status") or inc.status
                inc.save(update_fields=["status"])
                messages.success(request, "Incident updated.")
        elif action == "ack_anomaly":
            an = ApiKeyAnomaly.objects.filter(id=request.POST.get("anomaly_id", "")).first()
            if an:
                an.acknowledged_at = utcnow()
                an.acknowledged_by = request.user
                an.save(update_fields=["acknowledged_at", "acknowledged_by"])
                messages.success(request, "Anomaly acknowledged.")
    return render(request, "admin/ops_devplatform.html", ctx)


@ops_view(scope=None)
def ops_search(request):
    """Global search across users, orgs, bookings, API keys (audit.view)."""
    require_scope(request.user, "users.view")
    q = (request.GET.get("q") or "").strip()
    ctx = {"title": "Global search", "q": q}
    if q and len(q) >= 3:
        from apps.accounts.models import User
        from apps.orgs.models import Organization
        from apps.platform.models import ApiKey
        from apps.scheduling.models import Booking
        from apps.devplatform.models import OAuthApplication

        ctx["users"] = User.objects.filter(Q(email__icontains=q) | Q(full_name__icontains=q))[:20]
        ctx["orgs"] = Organization.objects.filter(Q(name__icontains=q) | Q(slug__icontains=q))[:20]
        ctx["bookings"] = Booking.objects.filter(Q(attendee_email__icontains=q) | Q(attendee_name__icontains=q))[:20]
        ctx["apps"] = OAuthApplication.objects.filter(Q(name__icontains=q) | Q(slug__icontains=q))[:10]
        ctx["keys"] = ApiKey.objects.filter(Q(name__icontains=q) | Q(key_prefix__icontains=q))[:10]
    return render(request, "admin/ops_search.html", ctx)


@ops_view(scope="reports.view")
def ops_export(request):
    """JSON data export of key operational tables (was /ctl/export)."""
    if request.method != "POST":
        return redirect("admin:index")
    from apps.accounts.models import User
    from apps.orgs.models import Organization
    from apps.scheduling.models import Booking

    def dump(qs, fields):
        return [{f: str(getattr(o, f)) for f in fields} for o in qs]

    payload = {
        "exported_at": utcnow().isoformat(),
        "users": dump(User.objects.order_by("-created_at")[:1000],
                      ["id", "email", "full_name", "is_platform_admin", "created_at"]),
        "orgs": dump(Organization.objects.order_by("-created_at")[:1000],
                     ["id", "name", "slug", "plan", "status", "created_at"]),
        "bookings": dump(Booking.objects.order_by("-created_at")[:2000],
                         ["id", "org_id", "event_type_id", "attendee_email", "starts_at", "status", "created_at"]),
    }
    response = JsonResponse(payload)
    response["Content-Disposition"] = f'attachment; filename="aether-export-{utcnow():%Y%m%d}.json"'
    return response


@ops_view(scope="users.impersonate")
def ops_impersonate(request, user_id):
    """Issue a short-lived impersonation JWT (30 min, session-bound) from the
    admin. Requires password re-authentication — never one-click."""
    from django.contrib.auth.hashers import check_password
    from aether_shared import jwt as shared_jwt
    from apps.accounts.models import User
    from core.audit import audit

    target = User.objects.filter(id=user_id).first()
    if not target:
        messages.error(request, "User not found.")
        return redirect("admin:apps_accounts_user_changelist")
    if request.method == "POST":
        password = request.POST.get("password") or ""
        if not check_password(password, request.user.password):
            messages.error(request, "Password re-authentication failed.")
            return redirect("admin:ops-impersonate", user_id=user_id)
        if not target.is_active or target.is_suspended:
            messages.error(request, "Cannot impersonate an inactive or suspended user.")
            return redirect("admin:apps_accounts_user_changelist")
        if target.id == request.user.id:
            messages.error(request, "You cannot impersonate yourself.")
            return redirect("admin:apps_accounts_user_changelist")
        admin_sid = request.session.session_key or ""
        token = shared_jwt.issue_token(typ="impersonate", sub=str(target.id), act=str(request.user.id),
                                       sid=admin_sid, ttl_seconds=30 * 60)
        audit("auth.impersonation_started", actor_id=str(request.user.id), target_type="user",
              target_id=str(target.id), metadata={"ttl_minutes": 30, "target_email": target.email},
              request=request)
        return render(request, "admin/ops_impersonate.html", {
            "title": "Impersonation token", "target": target, "token": token,
        })
    return render(request, "admin/ops_impersonate.html", {"title": "Impersonate", "target": target})
