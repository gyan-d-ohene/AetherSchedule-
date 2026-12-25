# AetherSchedule Developer Platform

The developer platform exposes versioned REST resources, scoped API
credentials, OAuth 2.0 applications, signed webhook delivery, an MCP endpoint,
usage telemetry, marketplace workflows, and operational reliability APIs.
The Aether 2050 extension adds agent identity and policy resources, booking
intents, candidate-slot holds, negotiations, internal wallet records,
attention budgets, lottery workflows, and tamper-evident audit records. Its
implementation limits are documented in `docs/AIPROOF_2050.md`.

The primary implementation is in `apps.devplatform`, with agent-policy
functionality in `apps.aether2050` and optional read-replica support in the
scheduling engine. Review `docs/SECURITY.md` and the release notes for security
and compatibility changes.

---

## 1. Surface map

| Surface | Base path | Auth | Notes |
| --- | --- | --- | --- |
| Developer resource API | `/api/v1/dev/*` | `Authorization: Bearer sk_live_…` / `sk_test_…` / `aoat_…` / `amcp_…` | 127 routes |
| Dashboard management | `/api/v1/dev/management/*` | user JWT (RBAC) | keys, webhooks, connectors, apps, usage, onboarding |
| OAuth 2.0 | `/api/v1/dev/oauth/*` | public + consent | authorization-code + PKCE (S256 only), client-credentials (test/live mode), refresh rotation with reuse detection (replay revokes all of the client's tokens), RFC 7662 introspection (scoped to the caller's client/org), RFC 7009 revocation |
| MCP server | `POST /api/v1/dev/mcp` | `amcp_…` connector token | JSON-RPC 2.0 (streamable HTTP), `initialize` / `tools/list` / `tools/call`; `GET` opens the SSE channel (Authorization header **or** `?token=<connector token>` for EventSource clients) |
| Slack connector | `/api/v1/dev/integrations/slack` | Slack signing secret | `/aether-slots`, `/aether-book` |
| Widget config | `/api/v1/dev/widget/config` | `pk_live_…` / `pk_test_…` | publishable-key embed configuration |
| DX / ops (public) | `/api/v1/dev/openapi.json`, `/meta`, `/error-codes`, `/event-schemas`, `/tool-manifests`, `/status`, `/uptime`, `/maintenance`, `/changelog`(+`/rss`), `/directory`, `/batch`, `/axioms` | none / API key | OpenAPI 3.1, tool manifests for OpenAI/Gemini/Bedrock, 2050 constitution |
| 2050 AI-proof layer | `/api/v1/dev/agents`, `/intents`, `/superpositions`, `/negotiations`, `/wallet`, `/standing-orders`, `/freeze`, `/audit-chain`, `/lotteries`, `/attention-budgets`, `/wellbeing/score`, `/access-policies` | API key / OAuth / connector | features 151-180 — see docs/AIPROOF_2050.md |
| Operator console | `/ctl/devplatform/*` | platform admin | app review, incidents, connectors, payouts, anomalies |

Versioning: send `Aether-Version` (current `2026-12-01`). Older versions get
`Deprecation` + `Sunset` headers (180-day window); versions older than
`2025-06-01` return `410 deprecation_sunset`.

---

## 2. Access profile, capacity, and rate controls

The developer API currently resolves credentials and organizations to the
`Standard` access profile. Historical organization and API-key identifiers
are normalized by `apps/devplatform/plans.py`; existing database values are
retained for compatibility and are not treated as active commercial tiers.
The profile defines feature availability, request capacity, log retention,
and accepted rate-control settings.

| Capability | Current effective configuration |
| --- | --- |
| Default request rate | 6,000 requests/minute |
| Burst | 2,000/10s |
| Supported rate overrides | standard 6,000, high 9,000, burst 12,000 requests/minute |
| API keys / webhook endpoints / MCP connectors | No fixed count limit in the current profile |
| Webhook events | all |
| GraphQL | ✓ |
| Monthly included-call quota | No monthly included-call quota is configured; request metering remains active |
| Batch ops | 100 |
| IP allowlists | ✓ |
| Request log retention | 90 days |
| Marketplace publishing | ✓ |
| Sandbox (test mode) | ✓ |
| mTLS | ✓ |

Every documented developer API error carries a stable `error.code` (see
`/api/v1/dev/error-codes`). A key's optional `rate_tier_override` must match
one of the supported named rate profiles. Arbitrary or unbounded tier names
are rejected during credential configuration.

**Rate limiting** is per credential (minute + burst windows) with an org-level
ceiling — noisy-neighbor protection: one runaway key cannot starve the org's
other keys. Responses carry `X-RateLimit-Limit`, `X-RateLimit-Remaining`,
`X-RateLimit-Reset`.

Usage counters are collected in Redis and rolled into `dev_usage_hours` by
Celery. The `/usage` endpoint and dashboard report observed request volumes.
Quota and billing lifecycle hooks remain compatibility surfaces; they do not
establish an active invoicing or payment-settlement workflow.

---

## 3. Quick start

```bash
# 1. create a test key (dashboard → Developers → API keys, or the CLI)
export AETHER_KEY=sk_test_ab12cd34.deadbeef

# 2. introspect
curl -H "Authorization: Bearer $AETHER_KEY" http://localhost:8000/api/v1/dev/me

# 3. find slots + book (test mode → isolated sandbox booking)
curl -H "Authorization: Bearer $AETHER_KEY" \
  "http://localhost:8000/api/v1/dev/slots?event_type_id=$ET&days=7"
curl -X POST -H "Authorization: Bearer $AETHER_KEY" -H 'Content-Type: application/json' \
  -d '{"event_type_id":"'$ET'","start":"2027-03-01T10:00:00+00:00","attendee":{"name":"Ada","email":"ada@example.com"}}' \
  http://localhost:8000/api/v1/dev/bookings
```

Python SDK (`sdk/python`; requires `httpx`):

```python
from aether_sdk import Aether, verify_webhook

aether = Aether(secret_key="sk_test_…", base_url="http://localhost:8000")
slots = aether.nl_slots(et_id, "next Tuesday afternoon")
booking = aether.create_booking(et_id, slots["slots"][0]["start"], email="ada@example.com")
```

TypeScript SDK (`sdk/typescript`; no runtime package dependencies):

```ts
import { Aether, verifyWebhook } from "@aetherschedule/sdk";
const aether = new Aether({ secretKey: "sk_test_…" });
const { items } = await aether.listEventTypes();
```

CLI (`cli/aether`, httpx only):

```bash
aether me | slots <et> --days 7 | nl "next Tuesday afternoon" --event-type <et> | book … | bookings | usage | mcp tools
```

---

## 4. Webhooks

Subscribe to any event from `/api/v1/dev/event-schemas`; deliveries are signed
Stripe-style for replay protection:

```
X-Aether-Event: booking.cancelled
X-Aether-Signature: t=1700000000,v1=<hex>
X-Aether-Delivery: <uuid>
```

Verify (Python SDK):

```python
verify_webhook(raw_body, sig_header, secret, tolerance_seconds=300)
```

The envelope body is `{"event", "api_version", "created_at", "data"}`. Failed
deliveries retry with fixed exponential backoff (30s → 1d, 8 attempts) and
then land in the dead-letter queue (`status=dead`); re-send from the dashboard
or `POST /management/webhooks/{id}/deliveries/{did}/resend`. Test-mode
(`mode=test`) webhooks receive only sandbox events, live hooks never do.

Delivery runs through Celery (`devplatform.deliver_webhook_v2`; inline only
when `CELERY_TASK_ALWAYS_EAGER` is set). Endpoint URLs are validated against
SSRF at create/update **and at each delivery attempt**
(`validate_outbound_url`: http(s) only, resolvable hostnames, never
private/loopback/link-local/CGNAT/cloud-metadata targets; redirects are never
followed). `POST /management/webhooks/{id}/ping` emits the dedicated `ping`
event (a registered schema with its own delivery) — it does not fabricate a
fake `booking.created`.

---

## 5. MCP / AI agents

Register a connector (dashboard → Developers → MCP connectors) and get one
`amcp_` token — revocable through the operator control path, policy-gated (confirm
before booking, quiet hours, daily caps, event-type allowlist), fully audited
(`GET /management/connectors/{id}/actions`). The token is accepted as an
`Authorization` header on `POST /api/v1/dev/mcp` and, because EventSource
cannot set headers, as `?token=` on the `GET` SSE channel.

Handshake:

```json
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}
{"jsonrpc":"2.0","id":2,"method":"tools/list"}
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"create_booking",
 "arguments":{"event_type_id":"…","start":"…","attendee_email":"…"}}}
```

Tools: `list_event_types`, `check_availability`, `find_slots` (natural
language), `create_booking`, `reschedule_booking`, `cancel_booking`,
`request_handoff`. Auto-generated tool manifests for OpenAI, Gemini and
Bedrock: `GET /api/v1/dev/tool-manifests?type=openai|gemini|bedrock`.

Every booking created by a connector emits `booking.created_by_agent`, is
attributed to the connector id, and counts against its analytics.

---

## 6. Sandbox (test mode)

`sk_test_` keys operate in an isolated sandbox: bookings land in
`dev_sandbox_bookings` (never the production table — no calendars, payments,
emails or live webhooks), scheduling links / holds / coupons are mode-scoped,
and the playground seed (`POST /management/playground/seed`) fills the space
with deterministic fixtures. `sandbox.booking.created` events let SDK tests
assert the full loop.

---

## 7. Marketplace

Apps are OAuth clients (`POST /management/apps`) → submitted for review →
operator approves in the console (`/ctl/devplatform/review-queue`) → installs
through the consent screen (`/oauth/authorize`) with a durable consent ledger
(`GET /management/consent-ledger`). Uninstall emits `app.uninstalled` +
`app.data_deleted` (GDPR compliance pair). Payout entries (operator-run) are
computed per approved app from **active installs × the runtime setting
`marketplace_payout_per_install_cents`** (default 0 until an operator
configures it) × the configured marketplace revenue-share setting — the per-install rate, not a
per-call or fixed figure.

---

## 8. Reliability & ops

* **Circuit breakers** on external sync paths (closed → open after 5 failures,
  half-open probe after 30s), visible at `/api/v1/dev/circuit-breakers`.
* **Uptime**: internal probes sampled every 5 min into `dev_uptime_samples`;
  historical uptime API `/api/v1/dev/uptime?days=90` (uptime reporting endpoint; any service-level commitment is defined separately by the deployment operator) + status page `/api/v1/dev/status`.
* **Maintenance windows**: `/api/v1/dev/maintenance` + console CRUD.
* **Key anomaly detection** (hourly): volume spikes, error storms, leaked-key
  fingerprints (distinct-IP counts) → console review + `ApiKeyAnomaly` rows.
* **Read replicas**: set `REPLICA_DSN` on the engine container to serve slot
  reads from a replica; empty = primary only (writes and every other route
  always use the primary). The current `Standard` profile enables `multi_region_reads`; the runtime setting still requires an available read replica and correct database configuration.
* **Per-key traffic isolation**: separate sliding windows per credential plus
  the org ceiling (see §2).

---

## 9. Operations

```bash
# migrations run automatically on container boot (backend entrypoint);
# manual equivalent:
docker compose exec django python manage.py migrate

# background jobs added to the beat schedule (config/celery.py):
#   devplatform.webhook_retry_sweep      every 30s
#   devplatform.usage_flush              every 5 min
#   devplatform.quota_alerts_sweep       every 10 min
#   devplatform.uptime_sample            every 5 min
#   devplatform.hold_expiry_sweep        every 60s
#   devplatform.trial_sweep              hourly
#   devplatform.anomaly_scan_keys        hourly
#   devplatform.daily_rollups            02:15
#   devplatform.sync_event_schemas       04:40
#   devplatform.request_log_retention    03:50

# end-to-end verification (deployment smoke test; it is not a replacement for CI — it requires an
# running PostgreSQL 16 + `pip install fakeredis`; a zero exit status indicates that the smoke run completed successfully):
python3 scripts/devplatform_smoke.py

# background jobs added in V1 (config/celery.py):
#   devplatform.rotate_jwt_signing_keys   daily 03:10  (retire 30d, revoke 90d)
```

Task naming follows the existing `app.task` convention so the beat entries
stay greppable.

---

## 10. Implementation boundaries and compatibility

The developer platform exposes the resource, credential, OAuth, webhook, MCP, marketplace, usage, and operational endpoints mounted by `backend/apps/devplatform/urls.py`. The live OpenAPI document at `GET /api/v1/dev/openapi.json` is the authoritative inventory for a deployed build. Do not use historical roadmap numbering as an API contract.

The current effective developer access profile is `Standard`. Historical organization and API-key plan slugs are normalized by `backend/apps/devplatform/plans.py`; they remain in persisted records for compatibility and are not separate public pricing tiers. The current resolver does not generate upgrade hints or apply per-plan feature gating. Rate limits, abuse controls, endpoint scopes, and runtime configuration continue to apply.

The developer platform includes usage metering and marketplace operational records. These records do not imply that subscription billing, overage invoicing, or external marketplace settlement is implemented. Marketplace payout records are generated through operator workflows and must be reconciled using the deployment's configured accounting process.

Features marked as planned or not started in `docs/IMPLEMENTATION_BACKLOG.md` are not part of the current API merely because they appear in planning material. Confirm the live OpenAPI schema, endpoint implementation, and provider configuration before relying on a capability.
