# API Documentation

AetherSchedule exposes four API surfaces. The authoritative machine-readable
contracts are served live by the running system:

| Surface | Base | Auth | Contract |
| --- | --- | --- | --- |
| Platform API (accounts/orgs/scheduling/platform) | `/api/v1/*` | Bearer JWT (session-bound) or `X-API-Key` | This document + `docs/CONTRACTS.md` |
| Scheduling engine | `/api/v1/sched/*` | JWT, API key (org-scoped), or guest management token | `GET /api/v1/sched/openapi.json` |
| Developer platform | `/api/v1/dev/*` | Scoped API keys, OAuth tokens, MCP connector tokens | `GET /api/v1/dev/openapi.json` (OpenAPI 3.1) |
| Operator control plane | `/ctl/*` | `typ=ctl` operator tokens (password+TOTP realm) | Separate host; see docs/ADMINISTRATOR_GUIDE.md |

## Conventions

- **Envelope**: successes return plain JSON (lists use
  `{items, total, page, page_size, pages}`); every error returns
  `{"error": {"code", "message", "details"?}}` with an accurate HTTP status.
- **Tenancy**: org-scoped endpoints resolve `org_slug` (query/body) and
  anti-enumerate: non-members get `404 not_found`, never `403`.
- **Idempotency**: booking/hold mutations accept `Idempotency-Key` scoped per
  event type.
- **Tracing**: send/keep `X-Request-ID`; it is sanitized, propagated and
  logged end-to-end.
- **Rate limits**: `X-RateLimit-*` headers on the dev surface; per-IP budgets
  on auth-sensitive public endpoints (`429 rate_limited` + `Retry-After`).

## API surface overview

### Auth & profile (`/api/v1/auth/*`, `/api/v1/me/*`)
register, login (+2FA challenge, lockout-integrated), verify-email,
forgot/reset password, token refresh (rotating cookie `aether_rt` or body),
logout, silent-refresh (session-bound tokens only), profile, password,
avatar upload/delete, sessions list/revoke/revoke-others, login history,
2FA enroll/activate/disable, GDPR export, delete-account,
`POST /me/calendar-feed/rotate` (ICS feed token rotation, 4.1).

### Orgs (`/api/v1/orgs/*`)
orgs CRUD + onboarding, members list/role/remove, invitations
(send/resend/revoke/accept/decline — rate limited), teams
(round-robin config; manager must be an active member), custom roles, org
audit (+CSV/JSON export), security policy (2FA enforcement, IP allowlist,
session cap), branding, ownership transfer, data export.

### Scheduling (`/api/v1/event-types|availability|blocked-dates|bookings|waitlist|…`)
event types CRUD + archive/restore/duplicate/transfer, availability rules +
overrides, blocked dates, bookings lifecycle
(approve/complete/no-show/reschedule/cancel/reassign/notes/attendees/seats),
calendar views (own; org-wide requires `bookings.view_all`), waitlist join,
series (RRULE), routing forms, resources + resource availability.

### Public (`/api/v1/public/*`)
booking pages (organization/user/team), site content, legal pages, poll
voting, booking ICS, ALTCHA challenges, and public booking creation using a
hold-and-confirm flow with per-IP limits.

### Staff (`/api/v1/staff/<org_slug>/…`)
`GET/POST /shifts`, `DELETE /shifts/{id}`,
`GET/POST /leave`, `POST /leave/{id}/approve|reject|cancel`,
`GET/POST /tasks`, `PATCH /tasks/{id}`,
`GET/POST /handover-notes`.
Permissions: `staff.view` (org-wide reads), `staff.manage` (shifts, task
assignment, leave decisions); members manage their own rows; leave approval
writes real availability blocks. Full behavior: `docs/STAFF_GUIDE.md`.

### Integrations (`/api/v1/integrations/*`, `/api/v1/public/integrations/*`)
connection status, OAuth authorize flows, CalDAV, Nango Connect, calendar
push receivers (signature-verified), Slack (signed), WhatsApp
(`X-Hub-Signature-256`; fails closed without the secret), Aether X chat
sessions, polls admin.

### Engine (`/api/v1/sched/*`)
`GET /slots` (public/hidden/private visibility rules; 62-day clamp),
`POST /holds` (10-min TTL), `POST /bookings` (+idempotency, hold
re-validation, exclusion-constraint authority),
`GET /bookings/{id}`, guest reschedule/cancel,
host lifecycle (`approve|complete|no-show` — user JWT only),
`GET /bookings/{id}/no-show-risk` (org-scoped history, 4.1),
waitlist join/position/leave/`{id}/claim` (signed offer + ALTCHA + atomic
claim), `GET /resources/availability`, `POST /recommendations`,
`POST /solver/schedule-multi` (calendar-authorized, 31-day clamp),
`GET /stream/{event_type_id}` (SSE, 5/IP), `GET /healthz`.

### Developer platform (`/api/v1/dev/*`)
event types, availability, bookings lifecycle, seats, round-robin, scheduling
links, waitlist, holds (`POST /holds/{id}/release` — canonical hold-release endpoint),
calendars, workflows (read-only runs), routing forms, usage, timezones,
batch, MCP, OAuth (`token`/`introspect`/`revoke`), management API for keys +
apps + webhooks v2, marketplace directory/installs, status/uptime/maintenance/
changelog, error-codes, event-schemas, tool-manifests, sandbox endpoints.
Legacy developer-platform payments, coupons, and billing routes are not part of
the current developer API contract. The current integration API does not expose
checkout or payment-ledger endpoints; payment-related schema fields are retained
for compatibility and are not an active payment workflow.

### Control plane (`/ctl/*`)
auth (login/refresh/logout — TOTP realm), overview, users (incl. bulk ops),
orgs, teams, bookings, reports, audit (+export), security events,
devplatform moderation, AI console (+approval re-auth), health, config
(runtime config, rotation, kill switches, setup/bootstrap, emergency-unlock —
all rate limited where public), operators management.

## Error codes

The developer-facing error dictionary is served at `GET /api/v1/dev/error-codes`.
Frequent ones: `unauthorized` (401), `forbidden` (403),
`not_found` (404 — anti-enumeration), `invalid_request`/`invalid_field` (400),
`slot_taken` (409), `offer_expired` / `invalid_offer_token` (400/409),
`rate_limited` (429), `engine_unavailable` (502), `config_required` /
`nango_unconfigured` (503), `internal_error` (500, generic message outside
DEBUG).
