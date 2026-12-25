"""LinkedIn API client — the FIFTH external API in the lean stack.

Owner-approved expansion of the four-API rule: the operator supplies their
own LinkedIn application credentials (client id/secret + member tokens) and
the platform uses LinkedIn for exactly three things:

  1. Customer Close research     — prospect/company intel into CcVault
  2. Daily topic posting         — the house account posts AI-chosen topics
  3. Profile optimization        — periodic audits of the LinkedIn profile

Design rules (mirroring core.deepseek_client):
  * Credentials NEVER come from .env — they live in the encrypted Bootstrap
    Store (Admin Dashboard → Configuration → LinkedIn). Operators paste the
    OAuth authorization code once; this module exchanges + refreshes tokens
    and stores the result back in the Bootstrap Store.
  * Every call degrades gracefully: without credentials the caller gets
    ``ok=False`` and the product surface switches off — never a crash.
  * Scopes are minimal: openid, profile, email, w_member_social,
    r_organization_social, rw_organization_admin (only what posting +
    reading own/monitored entities requires).
  * All requests are logged (structured) and NEVER persist raw profile
    dumps — research digests land in CcVault, radar data in RadarDigest.
"""
from __future__ import annotations

import logging
import urllib.parse
import urllib.request

from django.conf import settings

log = logging.getLogger("aether.linkedin")

RUNTIME_NS = "linkedin"
API_BASE = "https://api.linkedin.com"
API_VERSION = "202506"  # LinkedIn-Version header (REST posts API)
AUTH_BASE = "https://www.linkedin.com/oauth/v2"

DEFAULT_SCOPES = [
    "openid", "profile", "email", "w_member_social",
    "r_organization_social", "rw_organization_admin",
]


# --------------------------------------------------------------------------------------
# configuration (Bootstrap Store / Admin Dashboard — never .env)
# --------------------------------------------------------------------------------------

def _runtime_get(key: str, default: str = "") -> str:
    try:
        from aether_shared import runtime_config

        val = runtime_config.get_config(f"{RUNTIME_NS}.{key}", None)
        if val in (None, ""):
            return default
        return str(val)
    except Exception:  # noqa: BLE001 — config store unavailable
        return default


def _secret(key: str) -> str:
    try:
        from aether_shared import runtime_config

        return (runtime_config.get_secret(key, "") or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def client_id() -> str:
    return _secret("LINKEDIN_CLIENT_ID") or _runtime_get("client_id")


def client_secret() -> str:
    return _secret("LINKEDIN_CLIENT_SECRET")


def access_token() -> str:
    return _secret("LINKEDIN_ACCESS_TOKEN")


def refresh_token() -> str:
    return _secret("LINKEDIN_REFRESH_TOKEN")


def member_urn() -> str:
    """House member URN (urn:li:person:{sub}) — set after first connect()."""
    return _runtime_get("member_urn")


def org_urn() -> str:
    """House company page URN (urn:li:organization:{id}), optional."""
    return _runtime_get("org_urn")


def redirect_uri() -> str:
    return _runtime_get("redirect_uri", (getattr(settings, "FRONTEND_URL", "") or "").rstrip("/")
                         + "/linkedin/callback")


def is_configured() -> bool:
    return bool(client_id() and client_secret() and access_token())


def authorization_url(state: str = "aether") -> str:
    """Step 1 of the OAuth dance — the operator opens this in a browser."""
    params = urllib.parse.urlencode({
        "response_type": "code",
        "client_id": client_id(),
        "redirect_uri": redirect_uri(),
        "state": state,
        "scope": " ".join(DEFAULT_SCOPES),
    })
    return f"{AUTH_BASE}/authorization?{params}"


def exchange_code(code: str) -> dict:
    """Step 2 — exchange an OAuth authorization code for tokens. The tokens
    are written back into the Bootstrap Store; plaintext never returns."""
    ok, data, err = _form_post(f"{AUTH_BASE}/accessToken", {
        "grant_type": "authorization_code",
        "code": code,
        "client_id": client_id(),
        "client_secret": client_secret(),
        "redirect_uri": redirect_uri(),
    })
    if ok:
        _persist_tokens(data)
    return {"ok": ok, "error": err}


def refresh_access_token() -> dict:
    """Refresh the stored token (LinkedIn access tokens last 60 days)."""
    rt = refresh_token()
    if not rt:
        return {"ok": False, "error": "no_refresh_token"}
    ok, data, err = _form_post(f"{AUTH_BASE}/accessToken", {
        "grant_type": "refresh_token",
        "refresh_token": rt,
        "client_id": client_id(),
        "client_secret": client_secret(),
    })
    if ok:
        _persist_tokens(data)
    return {"ok": ok, "error": err}


def _persist_tokens(data: dict) -> None:
    try:
        from aether_shared import runtime_config

        if data.get("access_token"):
            runtime_config.put_config("LINKEDIN_ACCESS_TOKEN", data["access_token"],
                                      is_secret=True, category="linkedin",
                                      description="LinkedIn OAuth access token", updated_by="linkedin-oauth")
        if data.get("refresh_token"):
            runtime_config.put_config("LINKEDIN_REFRESH_TOKEN", data["refresh_token"],
                                      is_secret=True, category="linkedin",
                                      description="LinkedIn OAuth refresh token", updated_by="linkedin-oauth")
    except Exception:  # noqa: BLE001
        log.exception("could not persist LinkedIn tokens to the Bootstrap Store")


def health() -> dict:
    """Admin-panel probe (Configuration → LinkedIn)."""
    token = access_token()
    connected = False
    profile: dict = {}
    if token:
        ok, data, _ = _request("GET", "/v2/userinfo")
        if ok:
            connected = True
            profile = {"name": data.get("name"), "sub": data.get("sub")}
    return {
        "provider": "linkedin",
        "client_configured": bool(client_id() and client_secret()),
        "token_present": bool(token),
        "connected": connected,
        "member_urn": member_urn(),
        "org_urn": org_urn(),
        "profile": profile,
    }


# --------------------------------------------------------------------------------------
# low-level HTTP (urllib — no extra dependency in the lean stack)
# --------------------------------------------------------------------------------------

def _request(method: str, path: str, body: dict | None = None,
             query: dict | None = None) -> tuple[bool, dict | list, str]:
    token = access_token()
    if not token:
        return False, {}, "linkedin_not_configured"
    url = API_BASE + path
    if query:
        url += "?" + urllib.parse.urlencode(query)
    payload = None
    headers = {
        "Authorization": f"Bearer {token}",
        "LinkedIn-Version": API_VERSION,
        "X-Restli-Protocol-Version": "2.0.0",
        "Content-Type": "application/json",
    }
    if body is not None:
        import json as _json

        payload = _json.dumps(body).encode()
    try:
        req = urllib.request.Request(url, data=payload, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=20) as resp:
            import json as _json

            raw = resp.read().decode() or "{}"
            return True, (_json.loads(raw) if raw.strip() else {}), ""
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode()[:400]
        except Exception:  # noqa: BLE001
            pass
        log.warning("linkedin %s %s -> %s %s", method, path, exc.code, detail)
        return False, {}, f"http_{exc.code}: {detail}"
    except Exception as exc:  # noqa: BLE001
        log.warning("linkedin %s %s failed: %s", method, path, exc)
        return False, {}, str(exc)


def _form_post(url: str, fields: dict) -> tuple[bool, dict, str]:
    data = urllib.parse.urlencode(fields).encode()
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    try:
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=20) as resp:
            import json as _json

            return True, _json.loads(resp.read().decode() or "{}"), ""
    except urllib.error.HTTPError as exc:
        try:
            detail = exc.read().decode()[:400]
        except Exception:  # noqa: BLE001
            detail = ""
        return False, {}, f"http_{exc.code}: {detail}"
    except Exception as exc:  # noqa: BLE001
        return False, {}, str(exc)


# --------------------------------------------------------------------------------------
# domain operations — research, posting, profile
# --------------------------------------------------------------------------------------

def me() -> tuple[bool, dict, str]:
    ok, data, err = _request("GET", "/v2/userinfo")
    if ok and data.get("sub"):
        urn = f"urn:li:person:{data['sub']}"
        if urn != member_urn():
            try:
                from aether_shared import runtime_config

                runtime_config.put_config(f"{RUNTIME_NS}.member_urn", urn,
                                           category="linkedin",
                                           description="House member URN", updated_by="linkedin-oauth")
            except Exception:  # noqa: BLE001
                pass
    return ok, data, err


def organization_by_vanity(vanity: str) -> tuple[bool, dict, str]:
    ok, data, err = _request("GET", "/rest/organizations", query={"vanityName": vanity})
    elements = data.get("elements", []) if isinstance(data, dict) else []
    if ok and elements:
        return True, elements[0], ""
    return ok, {}, err or "not_found"


def organization_posts(org_urn_str: str, count: int = 10) -> tuple[bool, list, str]:
    """Recent posts authored by an organization (radar cadence tracking)."""
    ok, data, err = _request("GET", "/rest/posts", query={
        "q": "author", "author": org_urn_str, "sortBy": "LAST_MODIFIED",
        "count": max(1, min(int(count), 50)),
    })
    if not ok:
        return False, [], err
    return True, (data.get("elements") or [] if isinstance(data, dict) else []), ""


def member_posts(count: int = 10) -> tuple[bool, list, str]:
    urn = member_urn()
    if not urn:
        ok, me_data, err = me()
        if not ok:
            return False, [], err or "no_member_urn"
        urn = member_urn() or ""
        if not urn:
            return False, [], "no_member_urn"
    ok, data, err = _request("GET", "/rest/posts", query={
        "q": "author", "author": urn, "sortBy": "LAST_MODIFIED",
        "count": max(1, min(int(count), 50)),
    })
    if not ok:
        return False, [], err
    return True, (data.get("elements") or [] if isinstance(data, dict) else []), ""


def create_post(text: str, *, as_org: bool = False, link_url: str = "",
                link_title: str = "") -> dict:
    """Publish a post as the house member (or org page). Returns
    {ok, urn, error}. Commentary-only or commentary+content(link)."""
    if not is_configured():
        return {"ok": False, "urn": "", "error": "linkedin_not_configured"}
    author = (org_urn() if as_org and org_urn() else member_urn())
    if not author:
        return {"ok": False, "urn": "", "error": "no_author_urn"}
    body: dict = {
        "author": author,
        "commentary": text[:3000],
        "visibility": "PUBLIC",
        "distribution": {"feedDistribution": "MAIN_FEED", "targetEntities": [],
                         "thirdPartyDistributionChannels": []},
        "lifecycleState": "PUBLISHED",
        "isReshareDisabledByAuthor": False,
    }
    if link_url:
        body["content"] = {"article": {"source": link_url[:500],
                                       "title": (link_title or link_url)[:200]}}
    ok, data, err = _request("POST", "/rest/posts", body=body)
    urn = ""
    if ok:
        urn = ""
        if isinstance(data, dict):
            urn = (data.get("value") or data.get("id") or "")
        # REST returns the URN in the x-restli id header; best effort:
        if not urn:
            urn = f"urn:li:share:{data}" if isinstance(data, str) else ""
    return {"ok": ok, "urn": urn, "error": err}


def profile_fields() -> dict:
    """Own profile snapshot used by the periodic profile audit."""
    ok, data, _ = me()
    if not ok:
        return {}
    return {
        "name": data.get("name"),
        "headline": data.get("headline", ""),
        "vanity": data.get("vanityName", ""),
        "email": data.get("email", ""),
        "locale": data.get("locale", {}),
    }
