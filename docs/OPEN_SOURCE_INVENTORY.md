# AetherSchedule — Open Source Inventory

Every runtime dependency with its source, license, purpose and maintenance
status. AetherSchedule does not bundle any external repository's source: all
third-party code arrives through official package manifests (requirements.txt,
package.json/lockfiles) or official container images, and the versions below
are the ranges the project is tested against.

Integration method: `pip`/`npm` package dependency or official container image (postgres:16-alpine, redis:7-alpine, nginx:1.27-alpine).

## Python — backend (`backend/requirements.txt`)

| Package | Version | License | Purpose | Maintenance / security |
| --- | --- | --- | --- | --- |
| Django | >=5.2,<6.0 | BSD-3 | System-of-record web framework (ORM, admin, auth primitives). | Very active; 5.2 is an LTS line. |
| gunicorn | >=23.0 | MIT | WSGI server for Django + control plane. | Stable/mature. |
| celery[redis] | >=5.4 | BSD-3 | Background jobs (outbox consumer, reminders, webhooks, retention). | Active. |
| redis | >=5.0 | MIT | Python Redis client (cache, locks, pub/sub, rate limits). | Active. |
| psycopg[binary] | >=3.2 | LGPL-3 | PostgreSQL 16 driver. | Active; LGPL — used unmodified as a library. |
| cryptography | >=44.0 | Apache-2.0 / BSD | Fernet encryption (MultiFernet ring), HMAC primitives. | Active; security-critical, updated promptly. |
| httpx | >=0.28 | BSD-3 | Outbound HTTP (providers, engine client, SSRF-validated fetches). | Active. |
| PyJWT | >=2.10 | MIT | HS256 token encode/verify with kid headers. | Active. |
| pyotp | >=2.9 | MIT | TOTP for operator console + user 2FA. | Stable. |
| qrcode | >=8.2 | BSD-3 | TOTP enrollment QR codes. | Stable. |
| argon2-cffi | >=25.1 | MIT | Argon2id password hashing (first hasher). | Active. |
| python-dateutil | >=2.9 | Apache-2.0 / BSD | Date parsing utilities. | Stable. |
| django-cors-headers | >=4.4 | MIT | Explicit-origin CORS (no wildcard+credentials). | Active. |
| whitenoise | >=6.8 | MIT | Static file serving (admin CSS) behind gunicorn. | Active. |
| django-allauth | >=65.4 | MIT | Social login handshake (providers enabled only with env credentials). | Active. |
| croniter | >=3.0,<7.0 | MIT | Cron parsing for scheduled reports. | Active. |

## Python — engine (`engine/requirements.txt`)

| Package | Version | License | Purpose |
| --- | --- | --- | --- |
| fastapi | >=0.115,<1.0 | MIT | Scheduling engine API. |
| uvicorn | >=0.32,<1.0 | BSD-3 | ASGI server (non-root container). |
| sqlalchemy | >=2.0,<3.0 | MIT | Slot/booking queries against the shared Postgres. |
| pydantic / pydantic-settings | >=2.9,<3.0 | MIT | Request validation + typed settings. |
| email-validator | >=2.2,<3.0 | Unlicense/MIT dual | Email normalization/validation in schemas. |

(Shared: psycopg, redis, httpx, PyJWT, cryptography, python-dateutil — as above.)

## Frontend (`frontend/package.json`, React SPA)

| Package | Version | License | Purpose |
| --- | --- | --- | --- |
| react / react-dom | ^18.3.1 | MIT | UI runtime. |
| react-router-dom | ^6.24.0 | MIT | Routing. |
| @tanstack/react-query | ^5.51.0 | MIT | Server-state management. |
| zustand | ^4.5.0 | MIT | Local UI/auth stores. |
| i18next / react-i18next | ^23/^14 | MIT | Internationalization (en + zh-hans complete). |
| recharts | ^2.12.7 | MIT | Charts fed exclusively by API data. |
| tailwindcss | ^3.4.19 | MIT | Design tokens/utility CSS. |
| lucide-react | ^0.400.0 | ISC | Icon set. |
| altcha | ^3.9.1 | MIT | Proof-of-work human check on public flows. |
| @nangohq/frontend | ^0.72.10 | Apache-2.0 (SDK) | Nango Connect UI for connector hub. |
| date-fns | ^3.6.0 | MIT | Date formatting. |
| clsx / tailwind-merge / class-variance-authority | — | MIT | Styling utilities. |
| @fontsource-variable/inter | ^5.0.0 | OFL | Typeface (self-hosted, no CDN). |
| simple-icons | ^11.14.0 | CC0 | Brand icons for integrations page. |

Build tooling (devDependencies): Vite ^5, TypeScript ^5.5, PostCSS/Autoprefixer, @vitejs/plugin-react — MIT.

## Console (`console/package.json`)

Same stack as the frontend minus booking-specific libs (nangohq frontend, altcha, simple-icons not used). All MIT except Inter (OFL).

## SDK / CLI

- `sdk/typescript` — zero runtime dependencies (fetch-based), MIT (project license).
- `sdk/python` (`aether_sdk`) — depends on the standard library only for core flows (plus optional httpx for ALTCHA/public flows in some paths), MIT.

## Container images (official sources only)

| Image | Version | License | Notes |
| --- | --- | --- | --- |
| postgres:16-alpine | 16 | PostgreSQL License | Official image; authoritative datastore. |
| redis:7-alpine | 7 | RSALv2/SSPLv1 (Redis 7) | Official image; cache/locks/pub-sub/broker. License reviewed — Redis 7 is source-available under RSAL/SSPL; used unmodified as a server dependency, no redistribution of modified source. |
| nginx:1.27-alpine | 1.27 | BSD-2 | Edge proxy + static SPA hosting. |
| axllent/mailpit | v1.21 | MIT | Dev SMTP catcher (dev compose only). |
| python:3.12-slim, node:20-alpine | — | PSF / MIT | Build bases. |

## Evaluated but not adopted (directive §6 candidates)

| Project | Evaluation result |
| --- | --- |
| Apache APISIX (Apache-2.0) | nginx already provides routing, rate limiting zones, real-ip policy and SSE-safe proxying; adding APISIX would create double-proxy complexity with no demonstrated capability gain for the current deployment model. Reassess if a multi-gateway architecture is introduced. |
| OpenFGA (Apache-2.0) | Evaluated for fine-grained authz; the existing role + JSON-permission model with Redis-cached resolution covers current needs and is enforced by backend authorization paths; tenant-isolation coverage still requires deployment-specific integration testing. Revisit if relationship-based sharing (cross-application delegation) becomes a product requirement. |
| Svix (Svix Terms — source-available for self-host) | Outbound webhooks already have HMAC v2 signing, retries, DLQ + replay. Svix's license is not OSI-approved; adopting it as a bundled service would conflict with the open-source supply-chain policy. Not adopted. |
| Temporal (MIT) | Celery + beat + outbox cover current workflows (reminders, sweeps, retention); Temporal's operational footprint (extra cluster) is not justified yet. Backlog WF-009/010 designs user-defined workflows against the outbox first. |
| NATS JetStream (Apache-2.0) | Redis pub/sub + transactional outbox satisfy current event delivery; NATS remains an option if durable multi-region streaming is needed. |
| OpenTelemetry Collector (Apache-2.0) | Optional observability export; integration documented but not enabled by default (no external collector dependency in core compose). |
| Prometheus / Grafana (Apache-2.0 / AGPL-3.0) | Optional external monitoring; Grafana's AGPL noted — used as an external service only, never bundled. |
| OpenAPI Generator (Apache-2.0) | Recommended tool for generating additional SDKs from `/api/v1/dev/openapi.json`; generation output is not committed to the tree. |
| React Flow / XYFlow (MIT) | Candidate for the visual workflow editor (backlog WF-010) once the execution framework exists — the editor is deferred until a corresponding workflow execution service is implemented. |
| Keycloak (Apache-2.0) | OIDC/SAML/SSO already implemented natively with fail-closed verification; Keycloak would duplicate identity infrastructure. |
| Backstage (Apache-2.0) | Concepts (software catalog) studied for the developer portal; not adopted to avoid replacing the existing React dashboard. |
| Infisical (MIT; optional external secret-management service) | The bootstrap store and database-backed runtime configuration service provide core secret-management functions; Infisical optional for larger operators. |
| Novu (Novu license — cloud/SSPL-style for newer versions) | Optional external notification service, used via API when `NOVU_API_KEY` is configured; never bundled. |

## Notices

- All bundled Python/npm dependencies are used as published packages; no third-party source is vendored into the repository.
- Redis 7 (server image) is used as an external service under its own license; AetherSchedule does not redistribute Redis source or offer it as a service.
- Mailpit is a development-only convenience and is not required in production.
- Project license: see the repository-root `LICENSE`. Software licensing governs distribution and use; hosting, support, and any commercial terms are determined separately by the deployment operator.
