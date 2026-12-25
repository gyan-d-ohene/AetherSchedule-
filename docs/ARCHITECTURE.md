# AetherSchedule V1 — System Architecture

> **V1 NOTE — Operator console retired.** The `/ctl/*` control plane, the separate
> control server (`config.control_settings` / `config.control_wsgi`) and the React console
> were consolidated into the hardened **Django administrator panel**
> (`apps.control.admin_site`, mounted at `DJANGO_ADMIN_URL`). Any section below describing
> `/ctl/…` routes or the console host describes the pre-V1 architecture and is retained for
> historical reference only.

## Scope

This document describes the logical service boundaries and data flow in the AetherSchedule V1 source package. It is intended for engineers responsible for deployment, integration, and maintenance. Endpoint-level behavior is documented in `API_DOCUMENTATION.md` and `CONTRACTS.md`.

## Services

| Service | Image/Command | Owns |
| --- | --- | --- |
| `django` | gunicorn/runserver `config.wsgi` | Auth (JWT issuance, 2FA, sessions), users, orgs, teams, RBAC, event types (metadata), booking records, audit, notifications, webhooks, API keys, feature flags, system settings, legal/CMS content, legacy catalogue records, analytics queries, exports/reports, Django admin, outbox consumer (Celery) |
| `fastapi` | uvicorn `app.main` | Availability computation (DST-correct), slot generation, the deterministic CSP solver, booking create/hold/confirm/reschedule/cancel with distributed locking, round-robin fairness, no-show risk scoring, SSE live availability, resource reads |
| `celery-worker` | celery worker | Executes outbox events (transactional emails, webhook deliveries), periodic sweeps |
| `celery-beat` | celery beat | Schedule: outbox (30s), hold expiry (60s), reminders (10m), waitlist sweep (5m), series expansion (daily), purge (daily), session cleanup (daily), anomaly scan (hourly), scheduled reports (5m), JWT signing-key rotation (daily 03:10), user-audit retention prune (daily 03:30) |
| `postgres` | postgres:16-alpine | The single system of record (112 models created by the app migrations; the engine's SQLAlchemy mirror covers 33 tables) |
| `redis` | redis:7-alpine | Cache, rate limiting (sliding window ZSET), distributed locks, pub/sub (live slots), Celery broker |
| `frontend` | node build → nginx:8080 | Serves the built SPA + `/widget.js` |
| `nginx` | nginx:1.27-alpine | Edge routing, security headers, static delivery, and reverse proxy (`/api/v1/sched` → engine with SSE buffering disabled; remaining application routes → Django/static). TLS server blocks require operator configuration. |
| `mailpit` | axllent/mailpit | Dev SMTP sink + web UI |

## Repository layout

| Tree | Contents |
| --- | --- |
| `backend/` | Django system of record — `apps/accounts` (auth, sessions, 2FA), `apps/orgs` (orgs, memberships, teams, roles, SSO), `apps/scheduling` (event types, availability, bookings records, waitlist, polls), `apps/staff` (4.1: shifts, leave, tasks, handover), `apps/platform` (audit, notifications, webhooks, keys, CMS, analytics, integrations), `apps/devplatform` (OAuth, API keys, MCP, marketplace, status), `apps/aether2050` (agent identity/trust/wallet/lottery), `apps/envcontrol` (runtime config, kill switches), `apps/control` (operator console backend), `core/` (auth resolution, permissions, middleware, mail, validators, engine client), `config/` (settings, URLs, celery) |
| `engine/` | FastAPI scheduling engine — `routers/` (slots, holds, bookings, waitlist, stream, resources, recommendations, health), `services/` (availability, booking service, locks, rate limit, round-robin, solver, no-show) |
| `shared/` | `aether_shared/` — the contract layer both backends import (JWT, validation, enums/constants, ICS, bootstrap store, runtime config, net, tz-truth, rotation, tables mirror) |
| `frontend/` | Public SPA (React 18 + Vite + TS) — `features/` per area (public, auth, booking, dashboard, org, staff, aether, integrations, polls, developers) with per-feature i18n strings |
| `console/` | Operator console SPA — separate app, separate auth realm |
| `sdk/` | TypeScript SDK + Python SDK |
| `cli/` | `aether` CLI |
| `infra/` | nginx (base config + two vhost templates + entrypoint) |
| `scripts/` | bootstrap_setup, gen_secrets, pg_backup/restore, ctl_login, smoke scripts |

## Data flow examples

### Booking creation (the concurrency-critical path)

1. `POST /api/v1/sched/holds` — engine validates the slot (availability windows,
   busy expansion by buffers, notice/horizon), inserts a `hold` booking row
   (exclusion-constraint-guarded) with `hold_expires_at = now + 10 min`.
2. `POST /api/v1/sched/bookings` with `hold_id` + `idempotency_key`:
   * idempotency check (`bookings_idempotency_unique` partial unique index);
   * distributed lock (Redis SET NX PX) on `lock:host:{id}`, `lock:res:{id}`,
     `lock:et:{id}`;
   * authoritative re-validation (the hold row itself is excluded from the busy
     set so hold→confirm cannot self-conflict);
   * INSERT/UPDATE — PostgreSQL's `bookings_host_no_overlap` exclusion
     constraint is the final guarantee; `IntegrityError` → `409 slot_taken`;
   * the same transaction writes `booking_events` (application-level event history), `outbox_events`
     (confirmation email + ICS attachment, webhook dispatch), `analytics_events`
     (funnel), then publishes `aether:events:et:<id>` on Redis for live updates.
3. Celery `process_outbox` renders emails from `notification_templates`
   (locale-aware) with the RFC 5545 ICS attachment; `deliver_webhook` posts
   HMAC-signed payloads with exponential-backoff retries.

### Waitlist

Cancellation releases a slot and creates a `waitlist.check` outbox event; the waitlist worker evaluates eligible entries.
picks the highest-priority `waiting` entry (server-computed priority, FIFO by
created_at), flips it to `promoted` with an expiring offer and emails a claim
link. When a specific slot is promoted (the cancellation path) the email
carries a **signed claim offer token** (`k=waitlist_offer` HMAC) that the
engine requires at claim time plus a fresh single-use ALTCHA; sweep
re-promotions that are not pinned to a slot send an offer-less link. The
sweep expires stale offers and promotes the next entry. Claiming runs through
the normal booking path (constraints apply).

### Live availability

Booking mutations publish to `aether:events:et:<id>`; open booking pages hold an
SSE subscription (`/api/v1/sched/stream/{event_type_id}`) and refetch slots on
`slots-changed`. Nginx proxies SSE with buffering disabled.

## Cross-service schema policy

* `backend/apps/*/models.py` — Django models + migrations (the only migration
  authority). Includes `BtreeGistExtension` + both `ExclusionConstraint`s.
* `shared/aether_shared/tables.py` — SQLAlchemy Core mirror (33 tables the
  engine touches, including `dev_jwt_keys` for JWT signing-key resolution).
  Column names/types/defaults match exactly; Python-side
  defaults mirror Django's app-level defaults because Django does not create DB
  server defaults.
* `shared/aether_shared/{enums,constants,jwt,validation,ics,utils}.py` — logic
  both backends import (RBAC matrix, JWT encode/decode, question/answer
  validation, ICS builders, interval math) so rules cannot drift.

## Authentication model: session-bound JWTs and refresh rotation

* Access token 15 min (`typ=access`, `sid`, `fam`), refresh 7/30 days
  (`typ=refresh`). Rotation updates the session row's `refresh_token_hash`;
  presenting a hash that no longer matches → **reuse detected** → the entire
  `family_id` is revoked + security event logged. Access tokens are
  session-bound: logout, password change and suspension kill them immediately
  (suspended users are rejected during token resolution).
* Signing keys rotate: tokens carry a `kid` header pointing at a row in
  `dev_jwt_keys` (private half Fernet-encrypted at rest); a beat task retires
  keys after 30 days and revokes them after 90. Django and the engine resolve
  kids through the shared/mirrored table (cached); revoking a kid instantly
  invalidates every token it signed, while legacy tokens without a `kid` still
  verify against the static secret.
* FastAPI validates signatures + session liveness (and nothing else — scopes
  live on API keys).
* 2FA: TOTP (RFC 6238) with Fernet-encrypted secrets, 10 hashed single-use
  recovery codes, challenge tokens (`typ=challenge`, 5 min).
* Impersonation: `typ=impersonate` tokens (30 min, `act=<admin>`), feature-flag
  gated, audit-logged, cannot nest.
* API keys: `aeth_<prefix>.<secret>` — sha256 hash at rest, Fernet-encrypted
  raw secret, scope list checked per endpoint.
* Encrypted columns (`*_enc`) and runtime-config secrets are wrapped in a
  MultiFernet ring: `FERNET_KEY` is primary, `FERNET_PREVIOUS_KEYS` (seeded
  from the bootstrap store) keep old data readable across rotations.
* The engine's slot listing reads go through a separate read engine —
  `REPLICA_DSN` when configured, the primary otherwise — while every write
  path stays on the primary.

## Performance notes

* Slot ranking precomputes circadian histograms, fairness ledgers and per-day
  meeting counts once per request (no per-candidate queries); participant and
  resource busy sets are subtracted with interval math in one pass.
* The solver is deterministic and has no runtime dependency on an external solver package; performance is a design
  target, not a benchmarked guarantee — request windows are clamped (31 days
  for recommendations/multi-solver, 62 days for slot listings) and queries are
  bounded so cost scales with the requested window.
* Analytics aggregates run as single grouped SQL statements (no N+1); admin
  lists use server-side pagination with indexed filters.

## Historical 4.1 additions

* **Staff workspace app** (`apps.staff`): Shift, LeaveRequest, StaffTask and
  HandoverNote — org-scoped with check constraints + composite indexes, 7
  API routes at `/api/v1/staff/<org_slug>/…`, and `staff.view` /
  `staff.manage` RBAC keys added to the shared permission matrix
  (owner/org_admin/team_manager defaults; custom roles resolve through the
  same cache). Leave approval writes BlockedDate rows (org-timezone full
  days) so the FastAPI slot generator stops offering those days — the
  availability engine remains the single source of truth for bookable time;
  the staff app only writes through the existing block model. Handover
  notes are append-only.
* **Tenant boundary corrections**: no-show risk history is scoped per org in
  the engine; org booking pages render only hosts with active membership;
  org-wide calendars require `bookings.view_all`; team managers must be
  active members.
* **Contract alignment**: the served OpenAPI spec matches the route table
  exactly (removed payments/coupons/billing paths dropped; `POST
  /holds/{id}/release` documented). Django admin now registers every model
  across devplatform/aether2050/envcontrol/control plus the previously
  missing platform/scheduling/orgs rows.
* **Deployment topology**: backend containers run as uid 1000 (mirroring the
  engine's 10001); the bootstrap store becomes group-readable (0640, gid
  1000) when created by root; the CSP framing policy is scoped
  ('self' server-level, framable only on public `/book/` pages); edge rate
  limits now cover `/api/v1/dev/`, `/ctl/auth/login` and the Django admin
  path.
