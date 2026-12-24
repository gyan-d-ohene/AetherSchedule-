# AetherSchedule Developer Guide

This guide explains how to integrate with the AetherSchedule developer API. The live OpenAPI document at `GET /api/v1/dev/openapi.json` is authoritative for the deployed API version; the dashboard documentation interface is available at `/dashboard/developers/docs` when enabled.

## 1. Quickstart

1. Create or join an organization (workspace). Your org is your developer
   identity for keys, OAuth apps and marketplace listings.
2. Generate a secret key: `/dashboard/developers/keys` → keys are scoped,
   shown once, and exist in `sk_test_` (sandbox) or `sk_live_` modes.
3. Make your first call:

```bash
curl -H "X-API-Key: sk_live_..." \
     "https://your-host/api/v1/dev/event-types"
```

```python
from aether_sdk import AetherClient
client = AetherClient(base_url="https://your-host", api_key="sk_live_...")
print(client.list_event_types())
```

```ts
import { AetherClient } from "@aetherschedule/sdk"; // sdk/typescript (zero-dep)
const client = new AetherClient({ baseUrl: "https://your-host", apiKey: "sk_live_..." });
const eventTypes = await client.listEventTypes();
```

The CLI (`cli/aether`) supports login, listing event types, bookings and
webhook signature verification (`aether webhooks verify`).

## 2. Scopes and rate limits

- Every key carries scopes (`read:bookings`, `write:bookings`, …); requests
  outside scope return `403` naming the required scope.
- Per-key rate limits return `X-RateLimit-Limit/Remaining/Reset` headers and
  `429 rate_limited` with `Retry-After` when exceeded. Usage is reported at
  `GET /api/v1/dev/usage` using hourly rollups from recorded API requests.
  Rate limits remain active regardless of entitlement settings.
- Mutations accept an `Idempotency-Key` header (scoped per event type):
  replays return the original result instead of creating duplicates.

## 3. Booking lifecycle

1. `GET /api/v1/sched/slots?event_type_id=…` — real-time availability
   (DST-safe, buffers/blocked dates/waitlist-aware).
2. `POST /api/v1/sched/holds` — optional 10-minute hold (TTL bounded).
3. `POST /api/v1/sched/bookings` — create with attendee + answers +
   idempotency key; hold re-validation happens server-side; conflicts map to
   `409 slot_taken`.
4. Lifecycle: `reschedule`, `cancel`, `approve`, `complete`, `no-show`
   (host JWT) — all audited, all constrained by the same DB exclusion
   constraints the engine enforces.

Guests manage bookings via signed management tokens (`?t=` links) — no
password required, no scope creep.

## 4. OAuth 2.0 / MCP / webhooks

- **OAuth**: authorization-code with S256-only PKCE + consent ledger,
  client-credentials for M2M, refresh rotation with reuse detection,
  RFC 7662 introspection, RFC 7009 revocation. Register apps at
  `/dashboard/developers/apps`.
- **MCP agents**: `POST /api/v1/dev/mcp` (JSON-RPC over streamable HTTP) with
  per-connector tokens, a kill switch, quiet hours, daily caps and a
  confirm-before-booking policy. Tool manifests for OpenAI/Gemini/Bedrock at
  `/api/v1/dev/tool-manifests`.
- **Webhooks**: `t=…,v1=…` HMAC signatures (verify with the SDK helpers —
  timestamps enforce replay protection), exponential backoff (30s→1d) with a
  dead-letter queue + re-send, event schema registry at
  `/api/v1/dev/event-schemas`. Endpoint URLs are SSRF-validated at create AND
  at delivery time.

Verify signatures (TypeScript):

```ts
import { verifyWebhookSignature } from "@aetherschedule/sdk";
const ok = verifyWebhookSignature(rawBody, header, secret);
```

## 5. Sandbox

`sk_test_` keys operate in an isolated sandbox (separate bookings, mode-scoped
objects, playground seeder, `sandbox.booking.created` events). Live and test
never mix.

## 6. Errors, changelog, status

- Error envelope: `{"error": {"code": "...", "message": "...", "details": ...}}`
  with the dictionary at `GET /api/v1/dev/error-codes`.
- Status/uptime/maintenance/changelog endpoints serve real operator-recorded
  data (see `docs/PRODUCTION_OPERATIONS.md`).
- Deprecations use `Sunset` headers and are announced in the changelog.

## 7. Marketplace

Publish apps from `/dashboard/developers/apps`: review workflow, categories,
developer profile, one-click OAuth installs, uninstall + data-deletion
compliance pair. Publishing is subject to the configured review workflow.
Payout-related fields are bookkeeping metadata and do not imply that a
payment settlement rail is connected.

## 8. SDK notes

- Tokens live in your storage; the SDK never persists them to disk.
- SDK `ApiError` carries `status` and `code` from the platform envelope.
- `refresh` handling matches `/auth/token/refresh` (cookie or body).
