"""Mobile deep-link infrastructure — the app handoff layer.

Every business can mint booking codes. A code travels as:
  * a universal/app link  https://<site>/b/<code>   (opens the app on
    Android/iOS via App Links / Universal Links, falls back to a web page)
  * a custom scheme       aether://book/<code>      (in-app shares)
  * plain text            any message containing the code can be pasted into
    the app's "Have a code?" box (POST /api/v1/mobile/link/resolve), which
    extracts the code from arbitrary pasted text — link, scheme or raw code.

The resolver returns the business booking context (org + service + deep
link + web fallback) so the app can jump straight into the booking sheet.
"""
from __future__ import annotations

import json
import os
import re

from django.conf import settings
from django.db.models import F
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from aether_shared.utils import utcnow

from core.api import ApiError, api_route

from apps.mobile import services

CODE_RE = re.compile(r"(?:aether://book/|/b/)?\b([A-HJ-NP-Z2-9]{8})\b")


def _site_url() -> str:
    return (getattr(settings, "SITE_URL", "") or "").rstrip("/")


def _scheme() -> str:
    return (os.environ.get("MOBILE_APP_SCHEME") or "aether").strip() or "aether"


def _deep_link_host() -> str:
    return (os.environ.get("MOBILE_DEEP_LINK_HOST") or "").strip()


def _android_package() -> str:
    return (os.environ.get("MOBILE_ANDROID_PACKAGE") or "com.aetherschedule.app").strip()


def _ios_team_and_bundle() -> tuple[str, str]:
    team = (os.environ.get("APPLE_OAUTH_TEAM_ID") or os.environ.get("MOBILE_IOS_TEAM_ID") or "").strip()
    bundle = (os.environ.get("MOBILE_IOS_BUNDLE_ID") or "com.aetherschedule.app").strip()
    return team, bundle


def _resolve_payload(code_row, *, count_scan: bool = True) -> dict:
    org = code_row.org
    profile = services.ensure_business_profile(org)
    if count_scan:
        from apps.mobile.models import BookingCode

        BookingCode.objects.filter(id=code_row.id).update(
            scans=F("scans") + 1, last_scan_at=utcnow())
    et = code_row.event_type
    services_list = []
    if et is None:
        from apps.scheduling.models import EventType

        services_list = list(EventType.objects.filter(
            org=org, visibility="public", status="active", deleted_at__isnull=True
        ).values("id", "name", "duration_minutes", "price_cents", "currency")[:20])
    return {
        "code": code_row.code,
        "label": code_row.label,
        "business": services.business_dict(org, full=True),
        "event_type": {"id": str(et.id), "name": et.name,
                       "duration_minutes": et.duration_minutes} if et else None,
        "services": services_list,
        "deep_link": f"{_scheme()}://book/{code_row.code}",
        "universal_link": f"{_site_url()}/b/{code_row.code}",
        "web_fallback": f"{_site_url()}/book/{org.slug}",
    }


# --------------------------------------------------------------------------------------
# public API resolver (paste-anything endpoint used by the app's "Have a code?" box)
# --------------------------------------------------------------------------------------

@csrf_exempt
@api_route(methods=("POST",), auth="public", rate="60/60")
def resolve_code(request):
    """POST {text|code} — resolves a booking code out of arbitrary pasted
    content: raw code, aether://book/CODE, https://site/b/CODE."""
    body = request.json or {}
    raw = str(body.get("code") or body.get("text") or "").strip()
    if not raw:
        raise ApiError(400, "missing_field", "Provide 'code' or 'text' containing the code.")
    match = CODE_RE.search(raw.upper())
    if not match:
        raise ApiError(404, "code_not_found", "No valid booking code found in the provided text.")
    row = services.resolve_booking_code(match.group(1))
    if not row:
        raise ApiError(404, "code_not_found", "This code is invalid or no longer active.")
    return _resolve_payload(row, count_scan=True)


# --------------------------------------------------------------------------------------
# universal links / app links assets (domain verification files)
# --------------------------------------------------------------------------------------

def assetlinks(request):
    """Android App Links verification: /.well-known/assetlinks.json"""
    package = _android_package()
    sha256 = (os.environ.get("MOBILE_ANDROID_CERT_SHA256") or "").strip()
    statements = [{
        "relation": ["delegate_permission/common.handle_all_urls"],
        "target": {
            "namespace": "android_app",
            "package_name": package,
            "sha256_cert_fingerprints": [sha256] if sha256 else [],
        },
    }]
    if not sha256:
        # no fingerprint configured: ship an empty list so the file shape is
        # still correct; app links fall back to custom scheme until provisioned
        statements[0]["target"]["sha256_cert_fingerprints"] = []
    resp = JsonResponse(statements, safe=False)
    resp["Content-Type"] = "application/json"
    resp["Access-Control-Allow-Origin"] = "*"
    return resp


def aasa(request):
    """Apple Universal Links verification: /.well-known/apple-app-site-association"""
    team, bundle = _ios_team_and_bundle()
    host = _deep_link_host() or "link.aetherschedule.com"
    payload = {
        "applinks": {
            "details": [
                {
                    "appIDs": [f"{team}.{bundle}"] if team else [],
                    "components": [
                        {"path": "/b/*", "comment": "Booking code handoff"},
                        {"path": "/business/*", "comment": "Business profile"},
                    ],
                }
            ]
        },
        "webcredentials": {"apps": [f"{team}.{bundle}"] if team else []},
    }
    resp = HttpResponse(json.dumps(payload), content_type="application/json")
    resp["Access-Control-Allow-Origin"] = "*"
    return resp


# --------------------------------------------------------------------------------------
# landing page — https://<site>/b/<code>
# --------------------------------------------------------------------------------------

_LANDING_TMPL = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>{org_name} — book on Aether</title>
<style>
  :root {{ color-scheme: dark; }}
  body {{ margin:0; min-height:100vh; display:flex; align-items:center; justify-content:center;
         background:#0B0F1A; color:#F8FAFC; font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }}
  .card {{ max-width: 420px; margin: 24px; padding: 40px 32px; border-radius: 24px;
           background: linear-gradient(160deg, #131A2B 0%, #0B0F1A 100%);
           border: 1px solid #1E293B; text-align:center; }}
  .logo {{ width:72px; height:72px; border-radius:18px; background:#4F46E5; display:flex; align-items:center;
           justify-content:center; font-size:30px; font-weight:800; margin:0 auto 20px; color:#fff; }}
  h1 {{ font-size: 22px; margin: 0 0 8px; }}
  p {{ color:#94A3B8; font-size:14px; line-height:1.6; margin:0 0 28px; }}
  .btn {{ display:block; width:100%; box-sizing:border-box; padding:14px 0; border-radius:14px;
          background:#4F46E5; color:#fff; font-weight:600; text-decoration:none; font-size:16px; }}
  .btn.ghost {{ background:#1E293B; margin-top:12px; font-weight:500; }}
  .code {{ display:inline-block; margin-top:24px; padding:6px 14px; border-radius:8px; background:#0F172A;
           border:1px solid #1E293B; color:#64748B; font-family:ui-monospace,monospace; font-size:13px; letter-spacing:2px; }}
</style>
</head>
<body>
<div class="card">
  <div class="logo">{initial}</div>
  <h1>{org_name}</h1>
  <p>{tagline}. Open the Aether app to see their profile, chat with the team and book in seconds.</p>
  <a class="btn" href="{deep_link}">Open in Aether app</a>
  <a class="btn ghost" href="{web_fallback}">Continue on the web</a>
  <div class="code">CODE {code}</div>
  <script>
    // Auto-handoff: try the custom scheme, then fall back to the web page
    // if the app is not installed (best effort, silent).
    setTimeout(function () {{ window.location = "{deep_link}"; }}, 600);
  </script>
</div>
</body>
</html>
"""


def booking_code_landing(request, code: str):
    row = services.resolve_booking_code(code)
    if not row:
        return HttpResponse(
            "<!doctype html><html><body style='background:#0B0F1A;color:#F8FAFC;"
            "font-family:system-ui;display:flex;align-items:center;justify-content:center;min-height:100vh'>"
            "<p>This booking code is invalid or expired.</p></body></html>", status=404)
    org = row.org
    payload = _resolve_payload(row, count_scan=False)
    html = _LANDING_TMPL.format(
        org_name=org.name,
        initial=(org.name[:1] or "A").upper(),
        tagline=services.ensure_business_profile(org).tagline or "Book with one tap",
        deep_link=payload["deep_link"],
        web_fallback=payload["web_fallback"],
        code=row.code,
    )
    return HttpResponse(html)
