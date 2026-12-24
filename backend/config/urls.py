"""Root URL configuration.

API v1 routes are grouped per owning app. FastAPI owns /api/v1/sched/* which
nginx routes to the engine container — it never passes through Django.
core.public_urls is mounted at the SITE ROOT (avatar serving and the calendar
feed are NOT versioned API routes; the /api/v1/public/* surface is provided by
apps.platform.urls which re-export the same patterns).

V5: the operator control plane (separate host, /ctl/*, JWT realm) is retired;
ALL platform administration — including the .env dashboard, security ops,
BI, AI console and developer-platform moderation — lives in the hardened
Django administrator panel (apps.control.admin_site) mounted here.
"""
import os

from django.contrib import admin
from django.http import HttpResponse, JsonResponse
from django.urls import include, path
from django.views.decorators.cache import never_cache

from apps.envcontrol import public_api as _envpublic  # noqa: F401 (used below)
from apps.mobile import deep_links as _deeplinks  # noqa: F401 (used below)

# The platform administrator panel. The path is configurable so operators
# can move it off the well-known /django-admin/ prefix in production
# (DJANGO_ADMIN_URL, no slashes, e.g. "django-admin" -> "/django-admin/").
DJANGO_ADMIN_URL = (os.environ.get("DJANGO_ADMIN_URL") or "django-admin").strip("/") + "/"

urlpatterns = [
    # Hardened Django administrator panel — ALL platform administration.
    # Session-auth only, staff/platform-admin gated, noindex, robots-blocked.
    path(DJANGO_ADMIN_URL, admin.site.urls),
    # django-allauth OAuth handshake endpoints (provider login/callback +
    # account views). The SPA keeps its JWT contract via /api/v1/auth/social/*.
    path("accounts/", include("allauth.urls")),
    path("api/v1/", include("apps.accounts.urls")),
    path("api/v1/", include("apps.orgs.urls")),
    path("api/v1/", include("apps.scheduling.urls")),
    path("api/v1/", include("apps.staff.urls")),
    path("api/v1/", include("apps.platform.urls")),
    # --- v3.2 developer platform: /api/v1/dev/** (keys, resources, oauth, mcp) ---
    path("api/v1/dev/", include("apps.devplatform.urls")),
    # --- v5 mobile app API: /api/v1/mobile/** (auth, feed, chat, booking, codes) ---
    path("api/v1/mobile/", include("apps.mobile.urls")),
    # --- Aether AI: the platform's own local-model assistant (app + web) ---
    path("api/v1/ai/", include("apps.aetherai.urls")),
    # --- Runtime configuration public endpoints ---
    path("api/v1/config/bootstrap-status", _envpublic.config_bootstrap_status),
    path("api/v1/config/stream", _envpublic.config_stream),
    path("api/v1/auth/silent-refresh", _envpublic.auth_silent_refresh),
    path("api/v1/auth/rotation-notice", _envpublic.auth_rotation_notice),
    path("api/v1/ui/snapshot", _envpublic.ui_snapshot_save),
    path("api/v1/ui/snapshot/restore", _envpublic.ui_snapshot_restore),
    path("", include("core.public_urls")),
]


def healthz(request):
    from core.health import full_health

    status, payload = full_health()
    return JsonResponse(payload, status=status)


@never_cache
def robots_txt(request):
    """Crawlers: the public site only. Every staff/operator surface is off
    limits and marked noindex at the header level as well."""
    body = "\n".join([
        "User-agent: *",
        "Allow: /",
        "Disallow: /dashboard",
        "Disallow: /org/",
        "Disallow: /book/",
        "Disallow: /booking/",
        "Disallow: /accounts/",
        f"Disallow: /{DJANGO_ADMIN_URL}",
        "Disallow: /api/",
        "Disallow: /healthz",
    ]) + "\n"
    return HttpResponse(body, content_type="text/plain")


urlpatterns += [
    path("healthz", healthz),
    path("api/v1/healthz", healthz),
    path("robots.txt", robots_txt),
    # --- mobile app deep-linking infrastructure -----------------------------
    # Universal/App links: https://<host>/b/<code> resolves a booking code and
    # returns the app handoff page; the app also pulls the code out of any
    # shared text. The app-store asset files let Android/iOS verify the domain.
    path(".well-known/assetlinks.json", _deeplinks.assetlinks),
    path(".well-known/apple-app-site-association", _deeplinks.aasa),
    path("b/<str:code>", _deeplinks.booking_code_landing),
    path("api/v1/mobile/link/resolve", _deeplinks.resolve_code),
]
