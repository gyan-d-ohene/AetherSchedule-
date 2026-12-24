# AetherSchedule V6 — with Aether AI (local open-weight model)

> **PROPRIETARY SOFTWARE** — This repository is private property. No rights to use, copy, modify, distribute, or sublicense are granted without prior written permission. See `LICENSE`.


**AetherSchedule V5** is a multi-tenant appointment scheduling platform with a web application, a **consumer mobile app** (Flutter) with a TikTok-style business discovery feed, a dedicated scheduling engine, and developer-facing APIs. V5 retires the separate operator console: **every platform operation runs inside the hardened Django administrator panel**, and the mobile backend (`apps.mobile`) ships as a first-class application module.

## 1. Platform architecture

| Layer | Implementation | Responsibilities |
|---|---|---|
| System-of-record API | Django 5.2 | Authentication, organizations, membership, RBAC, booking records, audit events, notifications, webhooks, developer resources, mobile app backend, and the platform administrator panel. |
| Scheduling engine | FastAPI and SQLAlchemy 2.x | Availability calculation, slot generation, booking operations, concurrency controls, waitlists, and server-sent events. |
| Persistence | PostgreSQL 16 | Relational system of record, transactional writes, database-enforced booking constraints (exclusion-constraint no-overlap guards). |
| Cache and coordination | Redis 7 | Rate limiting, distributed locks, pub/sub, and Celery broker transport. |
| Background processing | Celery worker and beat | Outbox processing, reminders, webhook delivery, waitlist operations, story expiry, feed maintenance, retention jobs. |
| Customer application | React 18, TypeScript, Vite | Public booking flows, customer accounts, organization workspaces, staff workflows, developer screens. |
| **Mobile app** | **Flutter (Dart)** | Consumer super-app: business video feed, stories, discovery/search, chat, booking, business console, deep links. Backend contract: `apps.mobile` under `/api/v1/mobile/*`. |
| **Platform administrator** | **Hardened Django AdminSite** (`apps.control.admin_site`) | ALL platform operations: BI overview, reports, runtime configuration (.env dashboard), security kill switches, health, AI console, operator management, developer-platform moderation, global search, data export, impersonation. |
| Edge and static delivery | Nginx | Reverse proxy, static assets, security headers, service routing, mobile media + deep-link routes, TLS termination. |
| Runtime | Docker Compose | Service orchestration, health checks, persistent volumes, single-host or scaled deployment. |

Django and FastAPI use the same PostgreSQL database. Django owns the application migrations; the scheduling engine accesses the relevant schema through the shared SQLAlchemy table definitions in `shared/aether_shared`.

## 2. Functional areas

- **Scheduling:** event types, availability rules, date overrides, blocked periods, booking holds, confirmations, rescheduling, cancellation, and calendar views.
- **Team operations:** organization membership, role-based access, team assignment, round-robin distribution, staff shifts, leave requests, tasks, and handover notes.
- **Resources:** rooms, equipment, and other capacity-constrained resources associated with event types and bookings.
- **Customer experience:** public booking pages, guest booking management links, notifications, calendar files, and waitlist workflows.
- **Mobile app:** business video feed (businesses-only publishing), 24h stories, discovery + search, in-app chat with booking cards, in-app booking over the engine, business console (analytics, appointments, booking codes), booking codes + universal links, push device registry. See `docs/MOBILE_APP.md`.
- **Integrations:** calendar synchronization, video-conferencing, CRM, messaging, OAuth, and signed webhook delivery. Provider capabilities require the corresponding credentials and configuration.
- **Developer platform:** scoped API keys (publishable/secret, live/test), OAuth applications, versioned APIs, webhooks, SDKs (Python, TypeScript, Dart), command-line tooling, and an MCP endpoint.
- **Aether 2050:** agent identities, policy controls, booking intents, negotiation primitives, internal wallet/escrow records, attention budgets, lotteries, and audit-chain functionality. See `docs/AIPROOF_2050.md`.
- **Platform administration:** single hardened Django admin (session auth, IP allowlist, superadmin/operator role scopes, audited mutations). The retired `/ctl/*` JWT realm and React console are gone.
- **Aether AI (built-in):** the platform's OWN AI on local open-weight models (Ollama — no external AI provider, no API key). Deep DB-persisted memory per user, whole-platform knowledge index (every business/service, auto-synced), tool-grounded booking actions, full history + memory erasure in the app and admin console. Surfaces: mobile/web user assistant (`/api/v1/ai/*`), Aether X, operator copilot, concierge. See `docs/AETHER_AI.md`.

## 3. Repository layout

```text
backend/       Django project, application modules (apps.mobile = mobile backend), migrations
engine/        FastAPI scheduling engine and domain services
shared/        Shared Python contracts, network utilities, configuration, and SQLAlchemy schema
frontend/      Customer-facing React application
mobile/        Flutter mobile app (consumer booking super-app)
sdk/           Python, TypeScript, and Dart SDKs
cli/           AetherSchedule command-line client
infra/         Nginx configuration and deployment templates
scripts/       Bootstrap, database backup/restore, smoke tests (backend, mobile API, admin), utilities
docs/          Architecture, API, security, deployment, and user documentation
```

## 4. Quick deployment overview

A deployment requires Docker Engine, Docker Compose v2, PostgreSQL, and Redis. The supplied Compose stack defines PostgreSQL and Redis services and builds the application services from this repository.

1. Review `docs/DEPLOYMENT.md`, `docs/ENVIRONMENT_VARIABLES.md`, and `docs/SECURITY.md`.
2. Create the bootstrap configuration using `scripts/bootstrap_setup.py` and store the generated setup credentials securely.
3. Export the required Compose-time values from the bootstrap store. At minimum, `POSTGRES_PASSWORD` must be present when Compose interpolates the service configuration.
4. Start the stack with `docker compose up -d --build`.
5. Complete system activation in the Django administrator panel (Configuration → Security → release kill switches; Operators → create staff).
6. Verify service health, migrations, email delivery, provider connectivity, and backup/restore procedures before exposing the deployment to production traffic.

### Mobile app deployment

1. Configure `MOBILE_APP_SCHEME`, `MOBILE_DEEP_LINK_HOST`, `MOBILE_ANDROID_PACKAGE`, `MOBILE_ANDROID_CERT_SHA256`, `MOBILE_IOS_TEAM_ID`, `MOBILE_IOS_BUNDLE_ID` (see `docs/ENVIRONMENT_VARIABLES.md`).
2. Build the app from `mobile/` with `--dart-define=AETHER_BASE_URL=… --dart-define=AETHER_DEEP_LINK_HOST=…`.
3. Ship the store builds; the backend serves `/.well-known/assetlinks.json` and `apple-app-site-association` automatically for universal-link verification.

The repository's Compose defaults are not a substitute for a production deployment review. Configure TLS termination, domain routing, SMTP delivery, trusted proxy settings, secret rotation, backups, monitoring, and access restrictions for the actual hosting environment.

## 5. API surfaces

| Surface | Base path | Purpose | Contract |
|---|---|---|---|
| Platform API | `/api/v1/*` | Accounts, organizations, scheduling records, and platform operations. | `docs/API_DOCUMENTATION.md`, `docs/CONTRACTS.md` |
| Scheduling engine | `/api/v1/sched/*` | Slot calculation, holds, booking operations, resource availability, and event streams. | Engine OpenAPI document exposed by the running service. |
| Developer API | `/api/v1/dev/*` | Scoped developer resources, integrations, webhooks, OAuth, and agent workflows. | `GET /api/v1/dev/openapi.json` |
| **Mobile API** | `/api/v1/mobile/*` | App auth, discover, feed, stories, chat, bookings, business console, codes, devices. | `docs/MOBILE_APP.md` |
| **Aether AI API** | `/api/v1/ai/*` | The platform's local-model assistant: chat, history, deep memory, knowledge sync. | `docs/AETHER_AI.md` |
| Deep-link surface | `/b/<code>`, `/.well-known/*` | Universal-link handoff pages + app-store asset files. | `docs/MOBILE_APP.md` |
| Platform administrator | `/django-admin/` (configurable via `DJANGO_ADMIN_URL`) | Session-authenticated platform operations. | `docs/ADMINISTRATOR_GUIDE.md` |

Treat the live OpenAPI documents and the versioned contract documentation as the source of truth for request and response schemas. Do not infer authorization requirements from frontend navigation alone; authorization is enforced by the backend.

## 6. Engineering and security references

| Document | Scope |
|---|---|
| `docs/ARCHITECTURE.md` | Service boundaries, data ownership, repository structure, and runtime interactions. |
| `docs/MOBILE_APP.md` | Mobile app + backend contract, deep links, store publishing. |
| `docs/ADMINISTRATOR_GUIDE.md` | Platform administrator panel, operator roles and scopes, security operations. |
| `docs/DEVELOPER_PLATFORM.md` | API keys, OAuth, webhooks, SDKs, MCP. |
| `docs/SECURITY.md` | Threat model, controls, reporting. |
| `docs/DEPLOYMENT.md` | Compose deployment, bootstrap store, activation. |
| `docs/ENVIRONMENT_VARIABLES.md` | Every runtime variable, grouped by owner. |
| `docs/PRODUCTION_OPERATIONS.md` | Runbooks: backups, rotation, incidents. |

## 7. Testing

```bash
# backend unit/integration suite (CI mode; sqlite, no Redis required)
cd backend && DB_ENGINE=sqlite python manage.py test

# mobile API end-to-end smoke (dev server on :8011)
python scripts/smoke_mobile.py

# platform administrator smoke
python scripts/smoke_admin.py

# scheduling engine + frontend builds
cd engine && uvicorn app.main:app --port 8001   # boots against the shared schema
cd frontend && npm run build
```

## License

See `LICENSE`. Proprietary — all rights reserved.
