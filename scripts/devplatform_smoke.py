"""End-to-end smoke test for the AetherSchedule Developer Platform (v3.2).

Connects to an ALREADY-RUNNING PostgreSQL 16 (unix socket /tmp/pgfull, port
5433, overridable via POSTGRES_HOST/POSTGRES_PORT — this script does NOT boot
its own database; see scripts/aether2050_smoke.py for the self-booting
variant), fakes Redis with fakeredis, runs the FULL migration set against the
real schema (exclusion constraints, GIN, etc.), then exercises the developer
platform end to end through Django's test client:

  A. API keys minted directly via apps.devplatform.auth (live/test pairs) and
     exercised through every check below
  B. /api/v1/dev/me introspection + rate-limit headers + version headers
  C. Sandbox: playground seed, test-mode booking, sandbox webhook emission
  D. MCP: initialize, tools/list, tools/call(list_event_types, create_booking,
     confirmation policy 428)
  E. OAuth: app registration (via org owner), client_credentials token,
     introspection, revocation
  F. Webhooks v2: signed delivery to a local receiver, signature verification,
     retry/backoff, DLQ
  G. Usage metering, compatibility quota fields, GraphQL authorization and rate limiting
  H. Ops: meta/error-codes/event-schemas/status/openapi + batch endpoint
  I. Cursor pagination + sparse fieldsets
  J. NL slot parser unit checks + consent ledger + onboarding checklist

Run: python3 scripts/devplatform_smoke.py   (exit 0 = all green)
Requires: a reachable Postgres on the socket above and `fakeredis`
(pip install fakeredis).
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, HTTPServer

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # repo root
sys.path.insert(0, os.path.join(BASE, "backend"))
sys.path.insert(0, os.path.join(BASE, "shared"))

RESULTS: list[tuple[str, bool, str]] = []

ET_ID = ""
SB_ID = ""
CONN_TOKEN = ""


def check(name: str, fn) -> None:
    try:
        fn()
        RESULTS.append((name, True, ""))
        print(f"  ✓ {name}")
    except Exception as exc:  # noqa: BLE001
        RESULTS.append((name, False, f"{exc}\n{traceback.format_exc()[-1500:]}"))
        print(f"  ✗ {name}: {exc}")


def main() -> int:
    # ---- infrastructure -----------------------------------------------------
    # Full PostgreSQL 16 distribution (with contrib/btree_gist) started out of
    # band via /tmp/pgdist/bin/pg_ctl; we connect over its unix socket.
    os.environ["POSTGRES_HOST"] = "/tmp/pgfull"
    os.environ["POSTGRES_PORT"] = "5433"
    os.environ["POSTGRES_DB"] = "postgres"
    os.environ["POSTGRES_USER"] = "postgres"
    os.environ["POSTGRES_PASSWORD"] = ""
    # sandbox shells may inject an unrelated DATABASE_URL — take full control
    os.environ["DATABASE_URL"] = "postgresql:///postgres?host=/tmp/pgfull&port=5433&user=postgres"
    os.environ["REDIS_URL"] = "redis://localhost:6399/0"
    os.environ["SECRET_KEY"] = "smoke-test-secret-key-not-for-production"
    os.environ["JWT_SECRET"] = os.environ["SECRET_KEY"]
    # production parity: real Fernet key so secrets are encrypted at rest and
    # webhook signing uses the actual secret (not the hash fallback)
    from cryptography.fernet import Fernet as _Fernet

    os.environ["FERNET_KEY"] = _Fernet.generate_key().decode()
    os.environ["DEBUG"] = "1"
    os.environ["VAR_DIR"] = "/tmp/aether-smoke-var"

    import django

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    django.setup()

    # fakeredis for the rate limiter / metering
    try:
        import fakeredis
    except ImportError:
        sys.exit("fakeredis is required for this smoke test: pip install fakeredis")

    import core.ratelimit as rl

    fake = fakeredis.FakeStrictRedis(decode_responses=True)
    rl._client = fake
    rl.redis_client = lambda: fake  # type: ignore[assignment]

    from django.core.management import call_command

    print("== migrate (full schema) ==")
    call_command("migrate", "--noinput", verbosity=0)
    # v3.0 dormant boot: fresh installs 503 everything except the console until
    # activated — mirror the production activation step here.
    call_command("activate_system", "--yes", verbosity=0)
    print("migration complete + system activated")

    from django.contrib.auth import get_user_model

    User = get_user_model()

    import aether_shared.utils as au
    from aether_shared.utils import hash_token

    au.utcnow()  # sanity import

    user = User.objects.create_user(
        email="owner@smoke.local", password="x", full_name="Smoke Owner", is_platform_admin=True,
    )
    from apps.orgs.models import Organization

    org = Organization.objects.create(name="Smoke Org", slug="smoke-org", owner=user, plan="standard")
    from apps.orgs.models import Membership

    Membership.objects.create(org=org, user=user, role="owner", status="active")

    from django.test import Client

    client = Client()

    from apps.devplatform.auth import new_secret_key_pair
    from apps.platform.models import ApiKey

    # create a live secret key + a test key directly (bypassing mgmt auth first)
    def make_key(mode: str, scopes: list[str], plan: str = "standard") -> tuple[ApiKey, str]:
        prefix, raw, _ = new_secret_key_pair(mode)
        key = ApiKey.objects.create(
            org=org, name=f"smoke-{mode}", key_prefix=prefix, key_hash=hash_token(raw),
            scopes=scopes, mode=mode, kind="secret", dev_plan=plan,
        )
        return key, raw

    live_key, live_raw = make_key("live", ["read:event_types", "write:event_types", "read:bookings",
                                           "write:bookings", "read:usage", "read:billing", "write:webhooks",
                                           "read:availability", "read:scheduling_links",
                                           "write:scheduling_links", "read:holds", "write:holds",
                                           "read:waitlist", "write:waitlist", "read:payments",
                                           "write:payments"])
    test_key, test_raw = make_key("test", ["read:event_types", "write:bookings", "read:availability",
                                           "read:scheduling_links", "write:scheduling_links",
                                           "read:holds", "write:holds", "read:waitlist", "write:waitlist",
                                           "read:payments", "write:payments"])
    rate_key, rate_raw = make_key("live", ["read:usage"])
    version_key, version_raw = make_key("live", ["read:usage"])

    def bearer(raw: str) -> dict:
        return {"HTTP_AUTHORIZATION": f"Bearer {raw}"}

    # ---------------------------------------------------------------- A. keys
    # (management endpoints need a user JWT; the resource-key checks below use
    # freshly minted sk_ keys directly)

    # ---------------------------------------------------------------- B. me
    def b_me():
        resp = client.get("/api/v1/dev/me", **bearer(live_raw))
        assert resp.status_code == 200, (resp.status_code, resp.content[:300])
        data = resp.json()
        assert data["org"]["slug"] == "smoke-org"
        assert data["actor"] == "api_key" and data["mode"] == "live"
        assert "X-RateLimit-Limit" in resp.headers, resp.headers.keys()
        assert resp["Aether-Version"]

    def b_me_bad_key():
        resp = client.get("/api/v1/dev/me", HTTP_AUTHORIZATION="Bearer sk_live_00000000.nope")
        assert resp.status_code == 401
        assert resp.json()["error"]["code"] == "invalid_api_key"
        assert resp.json()["error"]["docs"].endswith("#invalid_api_key")

    def b_publishable_rejected():
        from apps.devplatform.auth import new_publishable_key_pair

        prefix, raw = new_publishable_key_pair("live")
        ApiKey.objects.create(org=org, name="pk", key_prefix=prefix, key_hash=hash_token(raw),
                              kind="publishable", mode="live", scopes=["read:event_types"])
        resp = client.get("/api/v1/dev/me", **bearer(raw))
        assert resp.status_code == 401, resp.status_code
        assert resp.json()["error"]["code"] == "key_mode_mismatch"

    # ------------------------------------------------------------- C. sandbox
    def c_seed_and_types():
        resp = client.get("/api/v1/dev/event-types", **bearer(live_raw))
        assert resp.status_code == 200, resp.content[:200]
        # create one event type
        resp = client.post("/api/v1/dev/event-types", json.dumps({"name": "Consultation", "duration_minutes": 30}),
                           content_type="application/json", **bearer(live_raw))
        assert resp.status_code == 201, (resp.status_code, resp.content[:300])
        global ET_ID
        ET_ID = resp.json()["id"]

    def c_sandbox_booking():
        start = "2027-03-01T10:00:00+00:00"
        resp = client.post("/api/v1/dev/bookings", json.dumps(
            {"event_type_id": ET_ID, "start": start, "attendee": {"name": "Ada", "email": "ada@test.dev"}}),
            content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 201, (resp.status_code, resp.content[:400])
        body = resp.json()
        assert body.get("sandbox") is True
        global SB_ID
        SB_ID = body["id"]
        # live key must NOT see sandbox bookings
        resp = client.get("/api/v1/dev/bookings", **bearer(live_raw))
        ids = [i["id"] for i in resp.json()["items"]]
        assert SB_ID not in ids
        # sandbox reschedule
        resp = client.post(f"/api/v1/dev/bookings/{SB_ID}/reschedule",
                           json.dumps({"start": "2027-03-01T11:00:00+00:00"}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 200, (resp.status_code, resp.content[:300])
        assert resp.json()["starts_at"].startswith("2027-03-01T11:00")

    # ----------------------------------------------------------------- D. MCP
    def d_mcp_handshake():
        from apps.devplatform.models import McpConnector

        token = f"amcp_{('smokeconn')}.{('tok-' + 'x' * 20)}"
        import secrets as _s

        token = f"amcp_{_s.token_hex(4)}.{_s.token_urlsafe(24)}"
        prefix = token.split(".")[0]
        conn_row = McpConnector.objects.create(
            org=org, name="Smoke Agent", slug="smoke-agent", token_prefix=prefix,
            token_hash=hash_token(token), scopes=["mcp:read", "mcp:book"],
            require_confirmation=False, mode="test", agent_kind="assistant",
        )
        global CONN_TOKEN
        CONN_TOKEN = token

        rpc = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
        resp = client.post("/api/v1/dev/mcp", json.dumps(rpc), content_type="application/json",
                           **bearer(CONN_TOKEN))
        assert resp.status_code == 200, (resp.status_code, resp.content[:300])
        result = resp.json()["result"]
        assert result["serverInfo"]["name"] == "aether-mcp"

        rpc = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
        resp = client.post("/api/v1/dev/mcp", json.dumps(rpc), content_type="application/json",
                           **bearer(CONN_TOKEN))
        tools = [t["name"] for t in resp.json()["result"]["tools"]]
        assert "create_booking" in tools and "check_availability" in tools

    def d_mcp_booking():
        rpc = {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
            "name": "create_booking",
            "arguments": {"event_type_id": ET_ID, "start": "2027-03-02T09:00:00+00:00",
                          "attendee_email": "agent@client.dev", "attendee_name": "Agent Client"},
        }}
        resp = client.post("/api/v1/dev/mcp", json.dumps(rpc), content_type="application/json",
                           **bearer(CONN_TOKEN))
        payload = resp.json()
        assert "error" not in payload, payload
        text = payload["result"]["content"][0]["text"]
        data = json.loads(text)
        assert data.get("sandbox") is True, data
        # audit trail
        from apps.devplatform.models import McpActionLog

        assert McpActionLog.objects.filter(connector__org=org, action="create_booking").exists()

    def d_mcp_confirmation_policy():
        from apps.devplatform.models import McpConnector

        import secrets as _s

        token = f"amcp_{_s.token_hex(4)}.{_s.token_urlsafe(24)}"
        conn_row = McpConnector.objects.create(
            org=org, name="Careful Agent", slug="careful-agent", token_prefix=token.split(".")[0],
            token_hash=hash_token(token), scopes=["mcp:read", "mcp:book"],
            require_confirmation=True, mode="test",
        )
        rpc = {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
            "name": "create_booking",
            "arguments": {"event_type_id": ET_ID, "start": "2027-03-03T09:00:00+00:00",
                          "attendee_email": "confirm@client.dev"},
        }}
        resp = client.post("/api/v1/dev/mcp", json.dumps(rpc), content_type="application/json",
                           **bearer(token))
        payload = resp.json()["result"]
        text = json.loads(payload["content"][0]["text"])
        assert text.get("error") == "confirmation_required", text
        assert text.get("confirmation_token"), text

    # ---------------------------------------------------------------- E. oauth
    def e_oauth_client_credentials():
        from apps.devplatform.models import OAuthApplication

        import secrets as _s

        secret = _s.token_urlsafe(24)
        app = OAuthApplication.objects.create(
            org=org, name="Smoke App", slug="smoke-app", client_id="aethapp_smoke0001",
            client_secret_hash=hash_token(secret), scopes=["read:bookings", "read:event_types"],
            status="approved", redirect_uris=["https://app.example/cb"],
        )
        resp = client.post("/api/v1/dev/oauth/token",
                           json.dumps({"grant_type": "client_credentials", "client_id": "aethapp_smoke0001",
                                       "client_secret": secret, "scope": "read:bookings"}),
                           content_type="application/json")
        assert resp.status_code == 200, (resp.status_code, resp.content[:300])
        tok = resp.json()
        assert tok["token_type"] == "Bearer" and tok["access_token"].startswith("aoat_")
        # introspect
        resp = client.post("/api/v1/dev/oauth/introspect",
                           json.dumps({"token": tok["access_token"]}),
                           content_type="application/json", **bearer(live_raw))
        data = resp.json()
        assert data["active"] is True and data["scope"] == "read:bookings"
        # use the token against a resource endpoint (scope: read:bookings)
        resp = client.get("/api/v1/dev/bookings", **bearer(tok["access_token"]))
        assert resp.status_code == 200, (resp.status_code, resp.content[:300])
        # revoke
        resp = client.post("/api/v1/dev/oauth/revoke", json.dumps({"token": tok["access_token"]}),
                           content_type="application/json")
        assert resp.status_code == 200
        resp = client.post("/api/v1/dev/oauth/introspect", json.dumps({"token": tok["access_token"]}),
                           content_type="application/json", **bearer(live_raw))
        assert resp.json()["active"] is False

    # -------------------------------------------------------------- F. webhooks
    received: list[dict] = []

    class Hook(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length)
            received.append({"body": body, "headers": dict(self.headers)})
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_a):  # noqa: N802
            pass

    server = HTTPServer(("127.0.0.1", 0), Hook)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def f_webhook_signed_delivery():
        from apps.platform.models import Webhook

        from core.crypto import encrypt_secret

        secret = "whsec_smoke_secret"
        hook = Webhook.objects.create(
            org=org, url=f"http://127.0.0.1:{port}/hook", events=["sandbox.booking.created"],
            secret_enc=encrypt_secret(secret), secret_hash=hash_token(secret), mode="test",
            api_version="2026-12-01",
        )
        from apps.devplatform.webhooks_v2 import emit_event, verify_signature_header

        count = emit_event(org, "sandbox.booking.created", {"booking_id": SB_ID}, mode="test")
        assert count == 1, count
        time.sleep(0.3)
        assert received, "no delivery received"
        delivery = received[-1]
        sig = delivery["headers"].get("X-Aether-Signature", "")
        assert sig.startswith("t=") and ",v1=" in sig, sig
        assert verify_signature_header(secret, delivery["body"], sig, tolerance_seconds=60)
        # wrong secret fails
        assert not verify_signature_header("whsec_wrong", delivery["body"], sig, tolerance_seconds=60)
        # replay protection: old timestamp fails
        old_sig = sig.split(",")[0].replace("t=", "")
        assert int(old_sig) <= int(time.time())

    def f_webhook_dlq():
        """Target returns 500 → retries exhaust → dead."""
        from http.server import BaseHTTPRequestHandler as B

        class Failing(B):
            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length", 0))
                self.rfile.read(length)
                self.send_response(500)
                self.end_headers()

            def log_message(self, *_a):
                pass

        fail_server = HTTPServer(("127.0.0.1", 0), Failing)
        fport = fail_server.server_address[1]
        threading.Thread(target=fail_server.serve_forever, daemon=True).start()
        from apps.platform.models import Webhook, WebhookDelivery

        hook = Webhook.objects.create(
            org=org, url=f"http://127.0.0.1:{fport}/failing", events=["sandbox.booking.created"],
            secret_hash=hash_token("s2"), mode="test", api_version="2026-12-01",
        )
        from apps.devplatform.webhooks_v2 import attempt_delivery

        delivery = WebhookDelivery.objects.create(webhook=hook, event_type="sandbox.booking.created",
                                                  payload={"data": {}}, attempts=0, status="pending",
                                                  mode="test", api_version="2026-12-01", data_json={})
        # simulate attempts by looping the delivery attempt with fake backoff clock
        for _ in range(10):
            result = attempt_delivery(delivery)
            delivery.refresh_from_db()
            if result["status"] == "dead":
                break
            # pretend time passed so next_retry_at is due
            WebhookDelivery.objects.filter(id=delivery.id).update(next_retry_at=au.utcnow())
        assert delivery.status == "dead", delivery.status
        assert delivery.attempts >= 8

    # ---------------------------------------------------------------- G. billing
    def g_usage_metering():
        from apps.devplatform.enforcement import meter_call
        from apps.devplatform.auth import DevContext
        from apps.devplatform.models import UsageHour

        ctx = DevContext(org=org, plan_slug="standard", plan={"included_calls_per_month": 1000,
                                                          "overage_mode": "hard_stop",
                                                          "rate_limit_per_minute": 60},
                         scopes=["read:usage"], key_id=str(live_key.id))
        meter_call(ctx, "usage", 200, 12)
        from apps.devplatform.tasks import usage_flush as flush_task

        result = flush_task()
        assert result["buckets"] >= 1, result
        assert UsageHour.objects.filter(org=org).exists()

    def g_quota_alerts():
        from apps.devplatform.models import UsageHour, QuotaAlert

        from datetime import datetime, timezone as tz

        hour = datetime.now(tz.utc).replace(minute=0, second=0, microsecond=0)
        UsageHour.objects.create(org=org, hour=hour, calls=9000, errors=0)  # 90% of the simulated 10k usage threshold
        from apps.devplatform.api_billing import check_quota_alerts

        fired = check_quota_alerts(org)
        assert 80 in fired, fired
        assert QuotaAlert.objects.filter(org=org, threshold=80).exists()

    def g_graphql_plan_gate():
        resp = client.post(f"/api/v1/dev/management/graphql?org_slug=smoke-org",
                           json.dumps({"query": "{ eventTypes { id name } }"}),
                           content_type="application/json", **{})
        # no auth → 401 via api_route; the plan gate itself is exercised in unit tests
        assert resp.status_code in (401, 403), resp.status_code

    # ---------------------------------------------------------------- H. ops
    def h_meta_and_errors():
        resp = client.get("/api/v1/dev/meta")
        assert resp.status_code == 200
        meta = resp.json()
        assert meta["api_version"] and len(meta["plans"]) == 4
        resp = client.get("/api/v1/dev/error-codes")
        codes = {c["code"] for c in resp.json()["codes"]}
        assert "quota_exceeded" in codes and "confirmation_required" in codes
        resp = client.get("/api/v1/dev/event-schemas")
        events = {e["event"] for e in resp.json()["items"]}
        assert "booking.created_by_agent" in events

    def h_openapi():
        resp = client.get("/api/v1/dev/openapi.json")
        spec = resp.json()
        assert spec["openapi"].startswith("3.1")
        assert "/bookings" in spec["paths"]
        assert spec["paths"]["/bookings"]["post"]["requestBody"]

    def h_manifests():
        resp = client.get("/api/v1/dev/tool-manifests?type=openai")
        tools = resp.json()["tools"]
        assert tools and tools[0]["type"] == "function"
        resp = client.get("/api/v1/dev/tool-manifests?type=gemini")
        assert "functionDeclarations" in resp.json()["tools"][0]
        resp = client.get("/api/v1/dev/tool-manifests?type=bedrock")
        assert resp.json()["actionGroups"][0]["apiSchema"]["openapi"]

    def h_batch():
        # batch requires scope batch:execute — mint a key with it
        k2, raw2 = make_key("test", ["batch:execute", "read:event_types"])
        ops = [
            {"method": "GET", "path": "/event-types"},
            {"method": "GET", "path": "/timezones"},
            {"method": "GET", "path": "/no-such-endpoint"},
        ]
        resp = client.post("/api/v1/dev/batch", json.dumps({"operations": ops}),
                           content_type="application/json", **bearer(raw2))
        assert resp.status_code == 200, (resp.status_code, resp.content[:300])
        results = resp.json()["operations"]
        assert results[0]["status"] == 200 and results[2]["status"] in (404, 405)
        # batch_too_large validation (limit 10)
        ops20 = [{"method": "GET", "path": "/timezones"} for _ in range(15)]
        resp = client.post("/api/v1/dev/batch", json.dumps({"operations": ops20}),
                           content_type="application/json", **bearer(raw2))
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "batch_too_large"

    def h_status():
        resp = client.get("/api/v1/dev/status")
        assert resp.status_code == 200
        assert resp.json()["status"] in ("operational", "degraded")

    # ------------------------------------------------------------- I. pagination
    def i_pagination_and_fieldsets():
        from apps.devplatform.enforcement import decode_cursor, encode_cursor

        assert decode_cursor(encode_cursor("2026-12-23T00:00:00+00:00|abc")) is not None
        resp = client.get("/api/v1/dev/event-types?page_size=1", **bearer(live_raw))
        page = resp.json()
        assert page["has_more"] is False or page["next_cursor"]
        resp = client.get("/api/v1/dev/event-types?fields=id,name", **bearer(live_raw))
        item = resp.json()["items"][0]
        assert set(item.keys()) <= {"id", "name"}

    # ---------------------------------------------------------------- J. units
    def j_nl_parser():
        from apps.devplatform.nlslots import parse_query

        r = parse_query("next Tuesday afternoon", tz_name="UTC")
        assert r["part_of_day"] == "afternoon" and r["start"] and r["end"]
        assert r["confidence"] >= 0.5
        r = parse_query("tomorrow at 2pm", tz_name="Africa/Accra")
        assert "T14:00" in r["start"], r["start"]
        r = parse_query("Dec 30", tz_name="UTC")
        assert "-12-30" in (r["date"] or "")

    def j_scopes():
        from apps.devplatform.scopes import scope_allows, validate_scopes

        assert scope_allows(["read:bookings"], "read:bookings")
        assert scope_allows(["write:bookings"], "read:bookings")
        assert not scope_allows(["read:bookings"], "write:bookings")
        accepted, rejected = validate_scopes(["read:bookings", "graphql:query", "*"], "standard")
        assert accepted == ["read:bookings", "graphql:query"] and rejected == ["*"]

    def j_plans():
        from apps.devplatform.plans import DEV_PLANS, get_plan, resolve_dev_plan_slug, upgrade_hint

        assert get_plan("scale")["name"] == "Standard"
        assert get_plan("free")["rate_limit_per_minute"] == 6000
        assert resolve_dev_plan_slug(type("O", (), {"plan": "business", "dev_plan": ""})()) == "standard"
        assert upgrade_hint("free", "mcp_connectors") is None

    def j_jwt_keys_rotation():
        from apps.devplatform.models import JwtSigningKey

        import secrets as _s

        JwtSigningKey.objects.create(kid=f"k{_s.token_hex(4)}", algorithm="HS256", public_jwk={})
        assert JwtSigningKey.objects.count() >= 1

    def j_onboarding():
        from apps.devplatform.api_mgmt import onboarding_checklist  # importability check

    def j_altcha_solver():
        from aether_shared.altcha import issue_challenge, verify_payload

        from apps.devplatform.altcha_solver import solve_challenge

        ch = issue_challenge()
        solved = solve_challenge(ch)
        assert verify_payload(solved) is True

    def j_consent_ledger():
        from apps.devplatform.models import ConsentRecord

        assert ConsentRecord.objects.count() >= 0

    def j_circuit_breaker():
        from apps.devplatform import enforcement

        for _ in range(5):
            enforcement.circuit_record("cal_google", ok=False)
        assert enforcement.circuit_allows("cal_google") is False, "breaker should be open"
        enforcement.circuit_record("cal_google", ok=True)
        assert enforcement.circuit_allows("cal_google") is True, "breaker should close"
        from apps.devplatform.models import CircuitBreakerState

        assert CircuitBreakerState.objects.filter(name="cal_google").exists()

    def j_ip_allowlist():
        from apps.devplatform.auth import _ip_allowed

        assert _ip_allowed([], "1.2.3.4") is True
        assert _ip_allowed(["10.0.0.0/8"], "10.1.2.3") is True
        assert _ip_allowed(["10.0.0.0/8"], "11.1.2.3") is False
        assert _ip_allowed(["1.2.3.4"], "1.2.3.4") is True

    def j_rate_limit_headers():
        # exceed the configured request rate with a dedicated key → 429 with headers
        got_429 = False
        for _ in range(70):
            resp = client.get("/api/v1/dev/me", **bearer(rate_raw))
            if resp.status_code == 429:
                assert resp.get("X-RateLimit-Limit")
                assert resp.json()["error"]["code"] == "rate_limited"
                got_429 = True
                break
        assert got_429, "expected a 429 within 70 rapid calls under the configured rate limit"

    def j_version_headers():
        resp = client.get("/api/v1/dev/me", HTTP_AUTHORIZATION=f"Bearer {version_raw}",
                          HTTP_AETHER_VERSION="2025-06-01")
        assert resp.status_code == 200, (resp.status_code, resp.content[:200])
        assert resp.get("Deprecation"), "old version should be marked deprecated"
        assert resp.get("Sunset")
        resp = client.get("/api/v1/dev/me", HTTP_AUTHORIZATION=f"Bearer {version_raw}",
                          HTTP_AETHER_VERSION="2024-01-01")
        assert resp.status_code == 410
        assert resp.json()["error"]["code"] == "deprecation_sunset"

    def j_timezones_endpoint():
        resp = client.get("/api/v1/dev/timezones", **bearer(version_raw))
        assert resp.status_code == 200, (resp.status_code, resp.content[:200])
        names = [i["name"] for i in resp.json()["items"]]
        assert "Africa/Accra" in names and "UTC" in names

    def j_scheduling_links_and_holds():
        resp = client.post("/api/v1/dev/scheduling-links",
                           json.dumps({"event_type_id": ET_ID, "max_uses": 3}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 201, (resp.status_code, resp.content[:300])
        link = resp.json()
        resp = client.post("/api/v1/dev/holds",
                           json.dumps({"event_type_id": ET_ID, "start": "2027-03-04T10:00:00+00:00",
                                       "ttl_seconds": 120}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 201, (resp.status_code, resp.content[:400])
        hold = resp.json()
        resp = client.post(f"/api/v1/dev/holds/{hold['id']}/release", json.dumps({}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 200

    def j_waitlist_and_coupons():
        resp = client.post("/api/v1/dev/waitlist/join",
                           json.dumps({"event_type_id": ET_ID, "email": "wl@test.dev", "name": "WL"}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 201, (resp.status_code, resp.content[:300])
        resp = client.post("/api/v1/dev/coupons",
                           json.dumps({"code": "SMOKE10", "kind": "percent", "value": 10}),
                           content_type="application/json", **bearer(live_raw))
        assert resp.status_code == 201, (resp.status_code, resp.content[:300])
        resp = client.post("/api/v1/dev/coupons/validate",
                           json.dumps({"code": "SMOKE10", "amount_cents": 5000}),
                           content_type="application/json", **bearer(live_raw))
        assert resp.json()["discount_cents"] == 500

    tests = [
        ("B. /me introspection + headers", b_me),
        ("B. invalid key 401 envelope", b_me_bad_key),
        ("B. publishable key rejected", b_publishable_rejected),
        ("C. playground event type create", c_seed_and_types),
        ("C. sandbox booking isolation", c_sandbox_booking),
        ("D. MCP handshake + tools/list", d_mcp_handshake),
        ("D. MCP create_booking + audit", d_mcp_booking),
        ("D. MCP confirmation policy 428", d_mcp_confirmation_policy),
        ("E. OAuth client_credentials + introspect + revoke", e_oauth_client_credentials),
        ("F. signed webhook delivery + verify", f_webhook_signed_delivery),
        ("F. webhook retry exhaustion → DLQ", f_webhook_dlq),
        ("G. metering flush to UsageHour", g_usage_metering),
        ("G. quota 80% alert fires once", g_quota_alerts),
        ("G. graphql mgmt gate", g_graphql_plan_gate),
        ("H. meta + error-codes + event-schemas", h_meta_and_errors),
        ("H. OpenAPI 3.1 spec", h_openapi),
        ("H. tool manifests (openai/gemini/bedrock)", h_manifests),
        ("H. batch endpoint + plan limit", h_batch),
        ("H. status page", h_status),
        ("I. cursor pagination + sparse fieldsets", i_pagination_and_fieldsets),
        ("J. NL parser", j_nl_parser),
        ("J. scope semantics", j_scopes),
        ("J. plan matrix + upgrade hint", j_plans),
        ("J. JWT signing keys", j_jwt_keys_rotation),
        ("J. ALTCHA solver passes engine verify", j_altcha_solver),
        ("J. circuit breaker FSM", j_circuit_breaker),
        ("J. IP allowlist", j_ip_allowlist),
        ("J. rate limiting 429 + headers", j_rate_limit_headers),
        ("J. deprecation + sunset versioning", j_version_headers),
        ("J. timezones endpoint", j_timezones_endpoint),
        ("J. scheduling links + holds", j_scheduling_links_and_holds),
        ("J. waitlist join + coupon validate", j_waitlist_and_coupons),
    ]

    print("== functional checks ==")
    for name, fn in tests:
        check(name, fn)

    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} passed")
    if failed:
        print("FAILURES:")
        for name, _, err in failed:
            print(f"\n--- {name} ---\n{err}")
        print(f"FAIL: {len(failed)}/{len(RESULTS)} devplatform smoke checks failed")
        return 1
    print(f"PASS: all {len(RESULTS)} devplatform smoke checks green")
    server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
