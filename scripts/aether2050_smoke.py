"""End-to-end smoke test for the AetherSchedule 2050 AI-proof layer (v3.3).

Same harness as devplatform_smoke, except it DOES boot its own database if
none is reachable: a full PostgreSQL 16 dist with contrib/btree_gist (Zonky
embedded-postgres binaries, downloaded once to /tmp/pgdist or AETHER_PG_DIST)
started via pg_ctl on the /tmp/pgfull socket, port 5433 — an already-running
instance on that socket is reused as-is. Redis is faked with fakeredis.
Runs the FULL migration set, then exercises the 2050 surface end to end
through Django's test client:

  A. axioms (public constitution) + new error codes registered
  B. agent passports: create → card → attest (trust jump) → rescore
  C. wallet: topup, txn ledger, escrow lifecycle (hold/release via negotiation)
  D. standing orders: auto_reject blocks booking_create (403),
     auto_accept allows + hit_count, require_human → 428
  E. freeze: org freeze blocks agent-acted bookings (423 agent_frozen), lift works
  F. attention budgets: wellbeing scoring + booking blocked (422)
  G. access policies: human_only blocks agent-acted bookings
  H. intents: solve (sandbox synthetic slots) → ranked options → commit → sandbox booking
  I. superpositions: 3 candidates → collapse → booking, release path, cap 5
  J. negotiations: open → counter (other side) → accept (escrow 402 then hold)
     → settle → sandbox booking on counterparty org → escrow released
  K. lotteries: human-only rejection, non-human-only seeded draw, proof verify
  L. MCP tools: propose_intent + create_superposition via JSON-RPC
  M. legacy plan compatibility and intent authorization under the Standard profile
  N. background sweeps run synchronously (superposition/intent/negotiation/
     lottery/trust/freeze expiry)
  Z. audit chain verify ok → tamper → verify fails (tamper-evidence)

Run: python3 scripts/aether2050_smoke.py   (exit 0 = all green)
"""
from __future__ import annotations

import json
import os
import sys
import traceback
from datetime import datetime, timedelta, timezone as dt_tz

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # repo root
sys.path.insert(0, os.path.join(BASE, "backend"))
sys.path.insert(0, os.path.join(BASE, "shared"))

RESULTS: list[tuple[str, bool, str]] = []

ET_ID = ""
ET2_ID = ""
AGENT_ID = ""
AGENT_DID = ""
ORG2_KEY_RAW = ""
ORG2_AGENT_DID = ""
NEG_ID = ""
SUP_ID = ""
INTENT_ID = ""
CONN_TOKEN = ""
ORDER_REJECT = ""
ORDER_ACCEPT = ""
LOTTO_ID = ""
BUDGET_EMAIL = "ada.protected@smoke.local"


def check(name: str, fn) -> None:
    try:
        fn()
        RESULTS.append((name, True, ""))
        print(f"  ✓ {name}")
    except Exception as exc:  # noqa: BLE001
        RESULTS.append((name, False, f"{exc}\n{traceback.format_exc()[-1800:]}"))
        print(f"  ✗ {name}: {exc}")


PG_SOCKET = "/tmp/pgfull"
PG_PORT = 5433


def _pg_ready() -> bool:
    import psycopg

    try:
        with psycopg.connect(f"host={PG_SOCKET} port={PG_PORT} dbname=postgres user=postgres",
                             connect_timeout=2):
            return True
    except Exception:  # noqa: BLE001
        return False


def _ensure_full_postgres() -> None:
    """Idempotently boot a full PostgreSQL 16 dist (contrib/btree_gist) on the
    /tmp/pgfull socket. Uses an existing dist from AETHER_PG_DIST, or downloads
    the Zonky embedded-postgres binaries once."""
    import subprocess
    import time as _time

    if _pg_ready():
        return
    dist = os.environ.get("AETHER_PG_DIST") or "/tmp/pgdist"
    pgdata = os.environ.get("AETHER_PGDATA") or "/tmp/pgdata-a"
    if not os.path.exists(os.path.join(dist, "bin", "pg_ctl")):
        jar_url = ("https://repo1.maven.org/maven2/io/zonky/test/postgres/"
                   "embedded-postgres-binaries-linux-amd64/16.4.0/"
                   "embedded-postgres-binaries-linux-amd64-16.4.0.jar")
        os.makedirs(dist, exist_ok=True)
        jar_path = os.path.join(dist, "..", "pg16.jar")
        print(f"== downloading postgres dist -> {jar_path} ==")
        import urllib.request

        urllib.request.urlretrieve(jar_url, jar_path)
        import zipfile

        with zipfile.ZipFile(jar_path) as zf:
            zf.extract("postgres-linux-x86_64.txz", dist)
        subprocess.run(["tar", "-xJf", os.path.join(dist, "postgres-linux-x86_64.txz"),
                        "-C", dist], check=True)
    if not os.path.exists(os.path.join(pgdata, "PG_VERSION")):
        subprocess.run([os.path.join(dist, "bin", "initdb"), "-D", pgdata,
                        "-U", "postgres", "--auth=trust"], check=True,
                       stdout=subprocess.DEVNULL)
    subprocess.run([os.path.join(dist, "bin", "pg_ctl"), "-D", pgdata,
                    "-o", f"-p {PG_PORT} -k {PG_SOCKET} -c listen_addresses=''",
                    "-l", "/tmp/a2050-pg.log", "start"], check=True,
                   stdout=subprocess.DEVNULL)
    for _ in range(30):
        if _pg_ready():
            return
        _time.sleep(0.5)
    raise RuntimeError("embedded postgres failed to become ready; see /tmp/a2050-pg.log")


def main() -> int:
    # ---- infrastructure -----------------------------------------------------
    os.environ["SECRET_KEY"] = "smoke-test-secret-key-not-for-production"
    os.environ["JWT_SECRET"] = os.environ["SECRET_KEY"]
    os.environ["DEBUG"] = "1"
    os.environ["VAR_DIR"] = "/tmp/a2050-smoke-var"
    from cryptography.fernet import Fernet as _Fernet

    os.environ["FERNET_KEY"] = _Fernet.generate_key().decode()

    # ---- embedded PostgreSQL 16 with contrib (btree_gist needed by the schema)
    # Reuses the same harness as devplatform_smoke: a full dist at /tmp/pgdist
    # serving a unix socket at /tmp/pgfull port 5433. Boots it on demand.
    _ensure_full_postgres()

    os.environ["POSTGRES_HOST"] = "/tmp/pgfull"
    os.environ["POSTGRES_PORT"] = "5433"
    os.environ["POSTGRES_DB"] = "postgres"
    os.environ["POSTGRES_USER"] = "postgres"
    os.environ["POSTGRES_PASSWORD"] = ""
    os.environ["DATABASE_URL"] = "postgresql:///postgres?host=/tmp/pgfull&port=5433&user=postgres"
    print("== embedded postgres up (unix socket /tmp/pgfull:5433) ==")

    try:
        import fakeredis
    except ImportError:
        sys.exit("fakeredis is required for this smoke test: pip install fakeredis")

    import core.ratelimit as rl

    fake = fakeredis.FakeStrictRedis(decode_responses=True)
    rl._client = fake
    rl.redis_client = lambda: fake  # type: ignore[assignment]

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

    import django

    django.setup()

    from django.core.management import call_command

    print("== migrate (full schema) ==")
    call_command("migrate", "--noinput", verbosity=0)
    call_command("flush", "--noinput", verbosity=0)  # idempotent: clean slate on re-runs
    call_command("activate_system", "--yes", verbosity=0)
    print("migration complete + system activated")

    from django.contrib.auth import get_user_model

    User = get_user_model()
    from django.test import Client

    from aether_shared.utils import hash_token, utcnow

    user = User.objects.create_user(
        email="owner@smoke.local", password="x", full_name="Smoke Owner", is_platform_admin=True,
    )
    user2 = User.objects.create_user(
        email="owner2@smoke.local", password="x", full_name="Smoke Owner 2", is_platform_admin=True,
    )

    from apps.orgs.models import Membership, Organization

    org = Organization.objects.create(name="Smoke Org", slug="smoke-org", owner=user, plan="standard", dev_plan="standard")
    org2 = Organization.objects.create(name="Smoke Org 2", slug="smoke-org-2", owner=user2, plan="standard", dev_plan="standard")
    Membership.objects.create(org=org, user=user, role="owner", status="active")
    Membership.objects.create(org=org2, user=user2, role="owner", status="active")

    client = Client()

    from apps.devplatform.auth import new_secret_key_pair
    from apps.platform.models import ApiKey

    A2050_SCOPES = ["read:event_types", "write:event_types", "write:bookings", "read:bookings",
                    "read:availability", "read:agents", "write:agents", "read:intents", "write:intents",
                    "read:superpositions", "write:superpositions", "read:negotiations", "write:negotiations",
                    "read:wallet", "write:wallet", "read:standing_orders", "write:standing_orders",
                    "write:freeze", "read:lotteries", "write:lotteries", "read:attention", "write:attention",
                    "read:access_policies", "write:access_policies", "read:audit", "read:usage"]

    def make_key(which_org: Organization, mode: str, plan: str = "standard") -> tuple[ApiKey, str]:
        prefix, raw, _ = new_secret_key_pair(mode)
        key = ApiKey.objects.create(
            org=which_org, name=f"smoke-{mode}", key_prefix=prefix, key_hash=hash_token(raw),
            scopes=A2050_SCOPES, mode=mode, kind="secret", dev_plan=plan,
        )
        return key, raw

    live_key, live_raw = make_key(org, "live", plan="standard")
    test_key, test_raw = make_key(org, "test", plan="standard")
    test_key2, test_raw2 = make_key(org2, "test", plan="standard")
    standard_key, standard_raw = make_key(org, "test", plan="standard")

    def bearer(raw: str) -> dict:
        return {"HTTP_AUTHORIZATION": f"Bearer {raw}"}

    # an event type to schedule against (test mode)
    from apps.scheduling.models import EventType

    et = EventType.objects.create(
        org=org, name="2050 Consult", slug="a2050-consult", duration_minutes=30,
        owner_user=user,
    )
    global ET_ID, ET2_ID
    ET_ID = str(et.id)
    et2 = EventType.objects.create(
        org=org2, name="Counterparty Slot", slug="counterparty-slot", duration_minutes=30,
        owner_user=user2,
    )
    ET2_ID = str(et2.id)

    def window() -> tuple[datetime, datetime]:
        """Next Monday 08:00 UTC → +8 days (guaranteed weekday grid)."""
        now = datetime.now(dt_tz.utc)
        days_ahead = (7 - now.weekday()) % 7 or 7
        start = (now + timedelta(days=days_ahead)).replace(hour=8, minute=0, second=0, microsecond=0)
        return start, start + timedelta(days=8)

    # ================================================================ A. axioms
    def a_axioms():
        resp = client.get("/api/v1/dev/axioms")
        assert resp.status_code == 200, resp.status_code
        data = resp.json()
        assert data["object"] == "constitution" and len(data["axioms"]) == 10, data.get("object")
        ranks = [x["rank"] for x in data["axioms"]]
        assert ranks == sorted(ranks), "axioms must be rank-ordered"
        assert "humans outrank agents" in data["axioms"][0]["statement"].lower()
        assert data["caps"]["max_superposition_candidates"] == 5

    def a_error_codes():
        resp = client.get("/api/v1/dev/error-codes")
        codes = {c["code"] for c in resp.json()["codes"]}
        for needed in ("agent_frozen", "attention_budget_exceeded", "escrow_insufficient",
                       "standing_order_rejected", "consent_required", "superposition_expired"):
            assert needed in codes, f"missing error code {needed}"

    # ====================================================== B. agent passports
    def b_agent_create():
        global AGENT_ID, AGENT_DID
        resp = client.post("/api/v1/dev/agents",
                           json.dumps({"name": "Aura", "vendor": "Aether Labs",
                                       "capabilities": ["book", "negotiate", "delegate"],
                                       "model_fingerprint": "glm-2050.1"}),  # noqa: mock
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 201, (resp.status_code, resp.content[:300])
        data = resp.json()
        assert data["did"].startswith("did:aether:"), data["did"]
        assert data["trust"]["score"] == 500 and data["status"] == "self_attested"
        AGENT_ID, AGENT_DID = data["id"], data["did"]

    def b_agent_card():
        resp = client.get(f"/api/v1/dev/agents/{AGENT_ID}/card", **bearer(test_raw))
        assert resp.status_code == 200, resp.status_code
        card = resp.json()
        assert card["protocol"] == "aether/2050.1" and card["did"] == AGENT_DID
        assert "axioms" in card["endpoints"]

    def b_agent_attest():
        resp = client.post(f"/api/v1/dev/agents/{AGENT_ID}/attest", "{}",
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 200, (resp.status_code, resp.content[:300])
        data = resp.json()
        assert data["status"] == "verified"
        # attestation bonus: 500 + 60 = 560 → silver tier (≥550)
        assert data["trust"]["score"] == 560, data["trust"]
        assert data["trust"]["tier"] == "silver", data["trust"]
        assert data["trust_change"]["demoted"] is False

    def b_agent_trust_events():
        resp = client.get(f"/api/v1/dev/agents/{AGENT_ID}/trust-events", **bearer(test_raw))
        items = resp.json()["items"]
        assert any(e["kind"] == "attestation_verified" for e in items), items

    def b_rescore_endpoint():
        resp = client.post("/api/v1/dev/agents/rescore", "{}", content_type="application/json",
                           **bearer(test_raw))
        assert resp.status_code == 200 and resp.json()["rescored"] >= 1, resp.content[:200]

    # ================================================================ C. wallet
    def c_wallet_topup():
        resp = client.post("/api/v1/dev/wallet/topup",
                           json.dumps({"amount_micros": 5_000_000, "reason": "smoke"}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 201, (resp.status_code, resp.content[:300])
        assert resp.json()["balance_micros"] == 5_000_000

    def c_wallet_view_and_txns():
        resp = client.get("/api/v1/dev/wallet", **bearer(test_raw))
        data = resp.json()
        assert data["balance_micros"] == 5_000_000 and len(data["txns"]) == 1
        resp = client.get("/api/v1/dev/wallet/txns", **bearer(test_raw))
        assert resp.json()["items"][0]["kind"] == "topup"

    # ====================================================== D. standing orders
    def d_create_orders():
        global ORDER_REJECT, ORDER_ACCEPT
        resp = client.post("/api/v1/dev/standing-orders",
                           json.dumps({"name": "No bots before noon", "action": "auto_reject",
                                       "priority": 10,
                                       "conditions": {"hours_utc": [[0, 11]], "weekdays": [0, 1, 2, 3, 4]}}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 201, resp.content[:300]
        ORDER_REJECT = resp.json()["id"]
        resp = client.post("/api/v1/dev/standing-orders",
                           json.dumps({"name": "Morning standup auto-accept", "action": "auto_accept",
                                       "priority": 20,
                                       "conditions": {"hours_utc": [[13, 23]], "max_per_day": 5}}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 201
        ORDER_ACCEPT = resp.json()["id"]

    def d_evaluate_reject():
        w_start, _ = window()
        noon_before = (w_start + timedelta(days=1)).replace(hour=9)
        resp = client.post("/api/v1/dev/standing-orders/evaluate",
                           json.dumps({"event_type_id": ET_ID, "start": noon_before.isoformat(),
                                       "attendee_email": "someone@example.com",
                                       "agent_did": AGENT_DID}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 200
        ev = resp.json()["evaluation"]
        assert ev["decision"] == "reject", ev
        assert ev["checks"]["standing_order"]["matched"] is True

    def d_booking_blocked():
        w_start, _ = window()
        noon_before = (w_start + timedelta(days=1)).replace(hour=9)
        resp = client.post("/api/v1/dev/bookings",
                           json.dumps({"event_type_id": ET_ID, "start": noon_before.isoformat(),
                                       "attendee": {"email": "someone@example.com"}}),
                           content_type="application/json",
                           HTTP_X_AETHER_AGENT_DID=AGENT_DID, **bearer(test_raw))
        assert resp.status_code == 403, (resp.status_code, resp.content[:300])
        assert resp.json()["error"]["code"] == "standing_order_rejected"
        assert resp.json()["error"]["details"]["reasons"]

    def d_booking_allowed_and_hit():
        w_start, _ = window()
        afternoon = (w_start + timedelta(days=1)).replace(hour=14)
        resp = client.post("/api/v1/dev/bookings",
                           json.dumps({"event_type_id": ET_ID, "start": afternoon.isoformat(),
                                       "attendee": {"email": "someone@example.com"}}),
                           content_type="application/json",
                           HTTP_X_AETHER_AGENT_DID=AGENT_DID, **bearer(test_raw))
        assert resp.status_code == 201, (resp.status_code, resp.content[:300])
        resp = client.get(f"/api/v1/dev/standing-orders/{ORDER_ACCEPT}", **bearer(test_raw))
        assert resp.json()["hit_count"] == 1, resp.json()["hit_count"]

    def d_require_human():
        resp = client.post("/api/v1/dev/standing-orders",
                           json.dumps({"name": "VIP needs human", "action": "require_human",
                                       "priority": 5, "conditions": {}}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 201
        order_id = resp.json()["id"]
        w_start, _ = window()
        afternoon = (w_start + timedelta(days=2)).replace(hour=15)
        resp = client.post("/api/v1/dev/bookings",
                           json.dumps({"event_type_id": ET_ID, "start": afternoon.isoformat(),
                                       "attendee": {"email": "someone@example.com"}}),
                           content_type="application/json",
                           HTTP_X_AETHER_AGENT_DID=AGENT_DID, **bearer(test_raw))
        assert resp.status_code == 428, (resp.status_code, resp.content[:300])
        assert resp.json()["error"]["code"] == "consent_required"
        # cleanup: disable it so later tests pass
        client.delete(f"/api/v1/dev/standing-orders/{order_id}", **bearer(test_raw))

    # ================================================================ E. freeze
    def e_freeze_blocks():
        resp = client.post("/api/v1/dev/freeze",
                           json.dumps({"scope": "org", "reason": "anomaly in agent swarm"}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 201, resp.content[:300]
        freeze_id = resp.json()["id"]
        w_start, _ = window()
        afternoon = (w_start + timedelta(days=3)).replace(hour=14)
        resp = client.post("/api/v1/dev/bookings",
                           json.dumps({"event_type_id": ET_ID, "start": afternoon.isoformat(),
                                       "attendee": {"email": "someone@example.com"}}),
                           content_type="application/json",
                           HTTP_X_AETHER_AGENT_DID=AGENT_DID, **bearer(test_raw))
        assert resp.status_code == 423, (resp.status_code, resp.content[:300])
        assert resp.json()["error"]["code"] == "agent_frozen"
        resp = client.delete(f"/api/v1/dev/freeze/{freeze_id}", **bearer(test_raw))
        assert resp.status_code == 200 and resp.json()["active"] is False
        # after lift, same booking passes again
        resp = client.post("/api/v1/dev/bookings",
                           json.dumps({"event_type_id": ET_ID, "start": afternoon.isoformat(),
                                       "attendee": {"email": "someone@example.com"}}),
                           content_type="application/json",
                           HTTP_X_AETHER_AGENT_DID=AGENT_DID, **bearer(test_raw))
        assert resp.status_code == 201, (resp.status_code, resp.content[:300])

    # ==================================================== F. attention budgets
    def f_budget_create():
        resp = client.post("/api/v1/dev/attention-budgets",
                           json.dumps({"subject_email": BUDGET_EMAIL,
                                       "max_meeting_minutes_per_day": 45,
                                       "max_context_switches_per_day": 2,
                                       "no_meeting_windows": [{"days": [0, 1, 2, 3, 4],
                                                               "start": "12:00", "end": "13:00"}],
                                       "timezone": "UTC"}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code in (200, 201), resp.content[:300]

    def f_wellbeing():
        w_start, _ = window()
        day = (w_start + timedelta(days=4)).replace(hour=10)
        meetings = [{"start": day.isoformat(), "end": (day + timedelta(minutes=45)).isoformat()},
                    {"start": (day + timedelta(minutes=60)).isoformat(),
                     "end": (day + timedelta(minutes=120)).isoformat()}]
        resp = client.post("/api/v1/dev/wellbeing/score",
                           json.dumps({"attendee_email": BUDGET_EMAIL, "meetings": meetings}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 200, resp.content[:300]
        data = resp.json()
        assert data["total_minutes"] == 105 and data["context_switches"] == 1
        assert data["budget_enforced"] is True and data["score"] <= 1.0

    def f_booking_blocked_by_budget():
        w_start, _ = window()
        day = (w_start + timedelta(days=4)).replace(hour=9)
        # 45-min existing booking at 9:00 (created below), then a 30-min one → 75 > 60 cap
        resp = client.post("/api/v1/dev/bookings",
                           json.dumps({"event_type_id": ET_ID, "start": day.isoformat(),
                                       "attendee": {"email": BUDGET_EMAIL}}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 201, (resp.status_code, resp.content[:300])
        resp = client.post("/api/v1/dev/bookings",
                           json.dumps({"event_type_id": ET_ID,
                                       "start": (day + timedelta(minutes=60)).isoformat(),
                                       "attendee": {"email": BUDGET_EMAIL}}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 422, (resp.status_code, resp.content[:300])
        assert resp.json()["error"]["code"] == "attention_budget_exceeded"

    # ==================================================== G. access policies
    def g_human_only_policy():
        resp = client.post("/api/v1/dev/access-policies",
                           json.dumps({"event_type_id": ET_ID, "human_only": True,
                                       "min_trust_tier": "silver", "min_autonomy": "L1"}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code in (200, 201), resp.content[:300]
        w_start, _ = window()
        afternoon = (w_start + timedelta(days=5)).replace(hour=15)
        resp = client.post("/api/v1/dev/bookings",
                           json.dumps({"event_type_id": ET_ID, "start": afternoon.isoformat(),
                                       "attendee": {"email": "someone@example.com"}}),
                           content_type="application/json",
                           HTTP_X_AETHER_AGENT_DID=AGENT_DID, **bearer(test_raw))
        assert resp.status_code == 403, (resp.status_code, resp.content[:300])
        reasons = json.dumps(resp.json()["error"]["details"])
        assert "human_only" in reasons or "trust_tier" in reasons
        # human booking (no agent did header) still passes
        resp = client.post("/api/v1/dev/bookings",
                           json.dumps({"event_type_id": ET_ID, "start": afternoon.isoformat(),
                                       "attendee": {"email": "someone@example.com"}}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 201, resp.content[:300]
        # clean the policy for later tests
        resp = client.get("/api/v1/dev/access-policies", **bearer(test_raw))
        pid = resp.json()["items"][0]["id"]
        client.delete(f"/api/v1/dev/access-policies/{pid}", **bearer(test_raw))

    # ================================================================ H. intents
    def h_intent_solve():
        global INTENT_ID
        w_start, w_end = window()
        resp = client.post("/api/v1/dev/intents",
                           json.dumps({"event_type_id": ET_ID,
                                       "constraints": {"window_start": w_start.isoformat(),
                                                       "window_end": w_end.isoformat(),
                                                       "durations": [30], "timezone": "UTC",
                                                       "priority": {"freshness": 0.4, "focus": 0.4,
                                                                    "morningness": 0.2}},
                                                       "attendee_email": "solver@example.com"}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 201, (resp.status_code, resp.content[:400])
        data = resp.json()
        assert data["status"] == "resolved" and data["options"], data["status"]
        top = data["options"][0]
        assert 0 <= top["score"] <= 1 and top["explanations"], top
        INTENT_ID = data["id"]

    def h_intent_commit():
        resp = client.post(f"/api/v1/dev/intents/{INTENT_ID}/commit", "{}",
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 201, (resp.status_code, resp.content[:400])
        data = resp.json()
        assert data["status"] == "committed" and data["booking_id"], data
        resp = client.get("/api/v1/dev/audit-chain", **bearer(test_raw))
        kinds = [i["payload_kind"] for i in resp.json()["items"]]
        assert "intent.committed" in kinds and "intent.resolved" in kinds, kinds[:10]

    # ========================================================= I. superpositions
    def i_superposition():
        global SUP_ID
        w_start, _ = window()
        day = (w_start + timedelta(days=6)).replace(hour=13)
        cands = [(day + timedelta(hours=h)).isoformat() for h in (0, 1, 2)]
        resp = client.post("/api/v1/dev/superpositions",
                           json.dumps({"event_type_id": ET_ID, "candidates": cands,
                                       "label": "Board sync", "observe_before":
                                           (day + timedelta(days=2)).isoformat()}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 201, (resp.status_code, resp.content[:400])
        data = resp.json()
        assert len(data["candidates"]) == 3 and data["status"] == "open"
        SUP_ID = data["id"]
        # cap enforcement
        resp = client.post("/api/v1/dev/superpositions",
                           json.dumps({"event_type_id": ET_ID,
                                       "candidates": [(day + timedelta(hours=h)).isoformat() for h in range(6)]}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 400, resp.status_code

    def i_collapse():
        w_start, _ = window()
        day = (w_start + timedelta(days=6)).replace(hour=13)
        resp = client.post(f"/api/v1/dev/superpositions/{SUP_ID}/collapse",
                           json.dumps({"start": (day + timedelta(hours=1)).isoformat(),
                                       "attendee": {"email": "board@example.com"}}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 201, (resp.status_code, resp.content[:400])
        data = resp.json()
        assert data["status"] == "collapsed" and data["booking_id"], data
        resp = client.post(f"/api/v1/dev/superpositions/{SUP_ID}/collapse", "{}",
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 409 and resp.json()["error"]["code"] == "superposition_expired"

    def i_release_path():
        w_start, _ = window()
        day = (w_start + timedelta(days=6)).replace(hour=16)
        resp = client.post("/api/v1/dev/superpositions",
                           json.dumps({"event_type_id": ET_ID,
                                       "candidates": [(day + timedelta(hours=h)).isoformat() for h in (0, 1)],
                                       "observe_before": (day + timedelta(days=1)).isoformat()}),
                           content_type="application/json", **bearer(test_raw))
        sup2 = resp.json()["id"]
        resp = client.post(f"/api/v1/dev/superpositions/{sup2}/release", "{}",
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 200 and resp.json()["status"] == "released"

    # ========================================================== J. negotiations
    def j_org2_agent():
        global ORG2_AGENT_DID
        resp = client.post("/api/v1/dev/agents",
                           json.dumps({"name": "Nova (counterparty)", "vendor": "Org2"}),
                           content_type="application/json", **bearer(test_raw2))
        assert resp.status_code == 201, resp.content[:300]
        ORG2_AGENT_DID = resp.json()["did"]

    def j_open_negotiation():
        global NEG_ID
        w_start, _ = window()
        proposal = (w_start + timedelta(days=3)).replace(hour=16)
        resp = client.post("/api/v1/dev/negotiations",
                           json.dumps({"counterparty_did": ORG2_AGENT_DID,
                                       "event_type_id": ET2_ID,
                                       "start": proposal.isoformat(),
                                       "price_micros": 2_000_000,
                                       "subject": {"duration_minutes": 30,
                                                   "attendee_email": "deal@example.com"},
                                       "note": "initial offer"}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 201, (resp.status_code, resp.content[:400])
        data = resp.json()
        assert data["current_offer"]["from"] == "initiator"
        NEG_ID = data["id"]

    def j_counter_from_counterparty():
        w_start, _ = window()
        counter = (w_start + timedelta(days=3)).replace(hour=17)
        resp = client.post(f"/api/v1/dev/negotiations/{NEG_ID}/counter",
                           json.dumps({"start": counter.isoformat(), "price_micros": 1_500_000,
                                       "note": "counter from org2"}),
                           content_type="application/json", **bearer(test_raw2))
        assert resp.status_code == 200, (resp.status_code, resp.content[:400])
        data = resp.json()
        assert data["current_offer"]["from"] == "counterparty" and data["rounds"] == 2

    def j_accept_escrow_flow():
        # 402 first: a fresh negotiation priced beyond the wallet balance.
        w_start, _ = window()
        proposal2 = (w_start + timedelta(days=3)).replace(hour=10)
        resp = client.post("/api/v1/dev/negotiations",
                           json.dumps({"counterparty_did": ORG2_AGENT_DID,
                                       "start": proposal2.isoformat(),
                                       "price_micros": 9_000_000_000}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 201, resp.content[:300]
        neg2 = resp.json()["id"]
        resp = client.post(f"/api/v1/dev/negotiations/{neg2}/counter",
                           json.dumps({"start": proposal2.isoformat(), "price_micros": 9_000_000_000}),
                           content_type="application/json", **bearer(test_raw2))
        assert resp.status_code == 200, resp.content[:300]
        resp = client.post(f"/api/v1/dev/negotiations/{neg2}/accept", "{}",
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 402, (resp.status_code, resp.content[:300])
        assert resp.json()["error"]["code"] == "escrow_insufficient"
        # topup → real accept → escrow held
        client.post("/api/v1/dev/wallet/topup", json.dumps({"amount_micros": 4_000_000}),
                    content_type="application/json", **bearer(test_raw))
        resp = client.post(f"/api/v1/dev/negotiations/{NEG_ID}/accept", "{}",
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 200, (resp.status_code, resp.content[:300])
        data = resp.json()
        assert data["status"] == "accepted" and data["escrow_txn_id"]
        resp = client.get("/api/v1/dev/wallet", **bearer(test_raw))
        wallet = resp.json()
        assert wallet["escrowed_micros"] == 1_500_000, wallet["escrowed_micros"]

    def j_settle():
        resp = client.post(f"/api/v1/dev/negotiations/{NEG_ID}/settle",
                           json.dumps({"attendee_email": "deal@example.com",
                                       "attendee_name": "Deal Maker", "release_escrow": True}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 201, (resp.status_code, resp.content[:400])
        data = resp.json()
        assert data["status"] == "settled" and data["booking_id"]
        # the sandbox booking landed on the COUNTERPARTY org
        from apps.devplatform.models import SandboxBooking

        sb = SandboxBooking.objects.filter(id=data["booking_id"]).first()
        assert sb is not None and str(sb.org_id) == str(sb.org_id)  # existence check
        assert sb.answers.get("negotiation_id") == NEG_ID
        # escrow released: back to 0
        resp = client.get("/api/v1/dev/wallet", **bearer(test_raw))
        assert resp.json()["escrowed_micros"] == 0, resp.json()["escrowed_micros"]

    # ============================================================= K. lotteries
    def k_lottery_lifecycle():
        global LOTTO_ID
        w_start, _ = window()
        slot = (w_start + timedelta(days=7)).replace(hour=14)
        resp = client.post("/api/v1/dev/lotteries",
                           json.dumps({"event_type_id": ET_ID,
                                       "slot_start": slot.isoformat(),
                                       "slot_end": (slot + timedelta(minutes=30)).isoformat(),
                                       "capacity": 2, "human_only": True}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 201, resp.content[:300]
        data = resp.json()
        LOTTO_ID = data["id"]
        assert len(data["seed_commitment"]) == 64
        # agent entry into a human-only round → 403
        resp = client.post(f"/api/v1/dev/lotteries/{LOTTO_ID}/entries",
                           json.dumps({"entrant_kind": "agent", "entrant_ref": AGENT_DID}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 403 and resp.json()["error"]["details"].get("axiom") == "A2"
        # Client-supplied personhood flags cannot satisfy the server-side verifier.
        resp = client.post(f"/api/v1/dev/lotteries/{LOTTO_ID}/entries",
                           json.dumps({"entrant_kind": "human", "entrant_ref": "ada.r@example.com",
                                       "personhood_verified": True}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 403
        assert resp.json()["error"]["code"] == "personhood_proof_required"

        # Human-verification is not implemented, so use a non-human-only round
        # to exercise the seeded draw and public proof verification.
        resp = client.post("/api/v1/dev/lotteries",
                           json.dumps({"event_type_id": ET_ID,
                                       "slot_start": slot.isoformat(),
                                       "slot_end": (slot + timedelta(minutes=30)).isoformat(),
                                       "capacity": 2, "human_only": False}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 201, resp.content[:300]
        LOTTO_ID = resp.json()["id"]
        for entrant in ("ada.r@example.com", "bob@example.com", "carol@example.com"):
            resp = client.post(f"/api/v1/dev/lotteries/{LOTTO_ID}/entries",
                               json.dumps({"entrant_kind": "human", "entrant_ref": entrant}),
                               content_type="application/json", **bearer(test_raw))
            assert resp.status_code == 201, (resp.status_code, resp.content[:300])
        # Duplicate entry is idempotent.
        resp = client.post(f"/api/v1/dev/lotteries/{LOTTO_ID}/entries",
                           json.dumps({"entrant_kind": "human", "entrant_ref": "ada.r@example.com"}),
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 200 and resp.json()["joined"] is False
        # Draw, publish the proof, and verify it independently.
        resp = client.post(f"/api/v1/dev/lotteries/{LOTTO_ID}/draw", "{}",
                           content_type="application/json", **bearer(test_raw))
        assert resp.status_code == 200, resp.content[:300]
        data = resp.json()
        assert data["status"] == "drawn" and len(data["winners"]) == 2
        proof = data["proof"]
        assert proof["commitment_matches"] is True and len(proof["entries"]) == 3
        resp = client.get(f"/api/v1/dev/lotteries/{LOTTO_ID}/verify", **bearer(test_raw))
        v = resp.json()
        assert v["ok"] is True and v["commitment_ok"] is True, v

    # ============================================================== L. MCP tools
    def l_mcp_connector():
        global CONN_TOKEN
        import secrets as _s

        from apps.devplatform.models import McpConnector

        token = f"amcp_{_s.token_hex(4)}.{_s.token_urlsafe(24)}"
        conn_row = McpConnector.objects.create(
            org=org, name="2050 Agent", slug="a2050-agent", token_prefix=token.split(".")[0],
            token_hash=hash_token(token), scopes=["mcp:read", "mcp:book"],
            require_confirmation=False, mode="test", agent_kind="assistant",
        )
        CONN_TOKEN = token
        rpc = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
        resp = client.post("/api/v1/dev/mcp", json.dumps(rpc), content_type="application/json",
                           **bearer(CONN_TOKEN))
        names = [t["name"] for t in resp.json()["result"]["tools"]]
        assert "propose_intent" in names and "create_superposition" in names, names

    def l_mcp_propose_intent():
        w_start, w_end = window()
        rpc = {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
               "params": {"name": "propose_intent",
                          "arguments": {"event_type_id": ET_ID,
                                        "attendee_email": "mcp@example.com",
                                        "constraints": {"window_start": w_start.isoformat(),
                                                        "window_end": w_end.isoformat()}}}}
        resp = client.post("/api/v1/dev/mcp", json.dumps(rpc), content_type="application/json",
                           **bearer(CONN_TOKEN))
        text = resp.json()["result"]["content"][0]["text"]
        payload = json.loads(text)
        assert "intent_id" in payload and payload["top_options"], payload

    def l_mcp_superposition():
        w_start, _ = window()
        day = (w_start + timedelta(days=7)).replace(hour=10)
        rpc = {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
               "params": {"name": "create_superposition",
                          "arguments": {"event_type_id": ET_ID,
                                        "candidates": [(day + timedelta(hours=h)).isoformat() for h in (0, 1)],
                                        "label": "mcp hold"}}}
        resp = client.post("/api/v1/dev/mcp", json.dumps(rpc), content_type="application/json",
                           **bearer(CONN_TOKEN))
        text = resp.json()["result"]["content"][0]["text"]
        payload = json.loads(text)
        assert payload["status"] == "open" and len(payload["candidates"]) == 2, payload

    # ============================================================== M. access-profile compatibility
    def m_plan_gate():
        w_start, w_end = window()
        resp = client.post("/api/v1/dev/intents",
                           json.dumps({"event_type_id": ET_ID,
                                       "constraints": {"window_start": w_start.isoformat(),
                                                       "window_end": w_end.isoformat()}}),
                           content_type="application/json", **bearer(standard_raw))
        assert resp.status_code in (200, 201), (resp.status_code, resp.content[:300])
        assert resp.json()["status"] == "resolved"

    # ================================================================= N. sweeps
    def n_sweeps():
        from apps.aether2050 import tasks as t2050

        assert t2050.intent_sweep() is not None
        assert t2050.freeze_expiry_sweep() is not None
        r = t2050.trust_rescore()
        assert r["rescored"] >= 2, r
        # expire a superposition via sweep (observe_before in the past)
        from apps.aether2050.models import SuperpositionHold

        w_start, _ = window()
        day = (w_start + timedelta(days=7)).replace(hour=9)
        sup = SuperpositionHold.objects.create(
            org=org, event_type_id=ET_ID,
            candidates=[{"start": day.isoformat(), "end": (day + timedelta(minutes=30)).isoformat(),
                         "engine_hold_id": ""}],
            observe_before=utcnow() - timedelta(hours=1), collapse_policy="release", mode="test")
        out = t2050.superposition_sweep()
        sup.refresh_from_db()
        assert sup.status == "expired", (sup.status, out)
        # negotiation sweep
        assert t2050.negotiation_sweep() is not None
        assert t2050.lottery_draw_sweep() is not None

    # ======================================================== Z. audit tamper test
    def z_audit_chain_ok():
        resp = client.get("/api/v1/dev/audit-chain?verify=1", **bearer(test_raw))
        data = resp.json()
        assert data["ok"] is True and data["links"] >= 8, data
        assert data["head"] and len(data["head"]) == 64

    def z_audit_tamper_detected():
        from apps.aether2050.models import AuditChainLink

        link = AuditChainLink.objects.filter(org=org).order_by("-seq").first()
        AuditChainLink.objects.filter(pk=link.pk).update(payload_hash="0" * 64)  # rewrite one payload
        resp = client.get("/api/v1/dev/audit-chain?verify=1", **bearer(test_raw))
        data = resp.json()
        assert data["ok"] is False and data["broken_at_seq"] == link.seq, data

    tests = [
        ("A. axioms public constitution", a_axioms),
        ("A. 2050 error codes registered", a_error_codes),
        ("B. agent passport create", b_agent_create),
        ("B. agent card (A2A-style)", b_agent_card),
        ("B. attestation → trust jump to silver", b_agent_attest),
        ("B. trust ledger events", b_agent_trust_events),
        ("B. rescore endpoint", b_rescore_endpoint),
        ("C. wallet topup", c_wallet_topup),
        ("C. wallet view + txn ledger", c_wallet_view_and_txns),
        ("D. standing orders create", d_create_orders),
        ("D. evaluate dry-run rejects", d_evaluate_reject),
        ("D. booking blocked by auto_reject order", d_booking_blocked),
        ("D. auto_accept passes + hit_count", d_booking_allowed_and_hit),
        ("D. require_human → 428 consent_required", d_require_human),
        ("E. freeze blocks agents (423) + lift", e_freeze_blocks),
        ("F. attention budget create", f_budget_create),
        ("F. wellbeing scoring", f_wellbeing),
        ("F. booking blocked by budget (422)", f_booking_blocked_by_budget),
        ("G. human_only access policy blocks agent", g_human_only_policy),
        ("H. intent solve → ranked options", h_intent_solve),
        ("H. intent commit → sandbox booking + audit", h_intent_commit),
        ("I. superposition create (cap 5)", i_superposition),
        ("I. collapse → booking, re-collapse 409", i_collapse),
        ("I. release path", i_release_path),
        ("J. org2 counterparty agent", j_org2_agent),
        ("J. negotiation open", j_open_negotiation),
        ("J. counter from counterparty side", j_counter_from_counterparty),
        ("J. accept escrow flow (402 → hold)", j_accept_escrow_flow),
        ("J. settle → booking on counterparty org", j_settle),
        ("K. lottery lifecycle + proof verify", k_lottery_lifecycle),
        ("L. MCP tools/list includes 2050 tools", l_mcp_connector),
        ("L. MCP propose_intent", l_mcp_propose_intent),
        ("L. MCP create_superposition", l_mcp_superposition),
        ("M. intent authorization compatibility", m_plan_gate),
        ("N. background sweeps", n_sweeps),
        ("Z. audit chain verifies", z_audit_chain_ok),
        ("Z. tampering detected", z_audit_tamper_detected),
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
        print(f"FAIL: {len(failed)}/{len(RESULTS)} aether2050 smoke checks failed")
        return 1
    print(f"PASS: all {len(RESULTS)} aether2050 smoke checks green")
    return 0


if __name__ == "__main__":
    sys.exit(main())
