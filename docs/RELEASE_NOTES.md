# Release Notes

## V5 — Mobile app, unified administrator panel, developer platform refresh

### Operator console consolidation (breaking)

- **The separate operator console (React app + `/ctl/*` control plane) is removed.** Every
  operator feature — BI overview, report builder, `.env`/configuration dashboard, security kill
  switches and rotation, health probes, AI copilot console, operator management, developer-platform
  moderation, global search, data export and user impersonation — now lives in the **hardened
  Django administrator panel** (`apps.control.admin_site`, mounted at `DJANGO_ADMIN_URL`).
- Access model: session auth (CSRF-protected), `is_staff`/`is_platform_admin` gate, IP allowlist
  via `ADMIN_IP_ALLOWLIST`, superadmin/operator role scopes enforced per view, audited mutations,
  confirmation-typed destructive actions. `apps.control` models are now part of the main
  application; the `config.control_settings` / `control_wsgi` server and the `control` Compose
  service are gone (single Django service).

### Mobile application (new)

- `apps.mobile` backend: business profiles, TikTok-style feed (businesses-only publishing),
  stories (24h), likes/comments/follows/reviews, customer ↔ business chat with booking cards,
  in-app booking over the scheduling engine, business console APIs (analytics, appointments,
  booking codes), FCM device registry, persisted notifications.
- Booking codes + deep links: `aether://book/<CODE>`, universal links `/b/<CODE>` with handoff
  page, `/.well-known/assetlinks.json` + `apple-app-site-association` served by the backend,
  paste-anything resolver (`POST /api/v1/mobile/link/resolve`).
- Flutter app under `mobile/` (feed pager, discover, stories viewer, booking flow, chat,
  business console, code redemption) — see `docs/MOBILE_APP.md`.
- Mobile media pipeline: `UPLOADS_DIR/mobile/{videos,images,stories}` with type/size validation
  and traversal-safe range-enabled serving. Celery tasks `mobile.purge_expired_stories` (hourly)
  and `mobile.feed_maintenance` (daily).

### Developer platform

- New official **Dart SDK** (`sdk/dart/aether_sdk`) alongside Python and TypeScript: idempotency
  keys, Retry-After handling, test-mode detection, typed models.
- API-key capabilities verified end-to-end (scoped keys, publishable/secret kinds, live/test
  modes, rotation with successor linkage, per-key usage).

### Reliability and hardening

- `DB_ENGINE=sqlite` CI mode: PostgreSQL-only constructs (exclusion constraints, GIN/GIST
  indexes, range fields, schema-alignment SQL) are vendor-shimmed through `core.pg_compat`,
  so the full migration chain and test suite run without Postgres. Production (Postgres)
  behavior is unchanged.
- Rate limiter fails open with a warning when the Redis store is unreachable (availability
  over strictness; nginx edge limits still apply).
- Login rate limits and per-user rotation sweep unchanged; kill-switch middleware keeps the
  fail-closed dormant boot on production engines.

## V4 professional documentation and compatibility package

This source package consolidates the V4 technical documentation and records compatibility and security-hardening changes present in the delivered tree. It does not represent a production certification or a guarantee that all defects have been identified.

### Documentation changes

- Reorganized the root README and documentation index around architecture, service responsibilities, deployment, API surfaces, security, operations, and validation requirements.
- Reworked operator, business, customer, and staff guides to use consistent terminology and to distinguish current workflows from roadmap items.
- Updated the backup and restore procedures to account separately for PostgreSQL, the bootstrap store, and persistent application files.
- Clarified the difference between the current `Standard` access profile and legacy plan identifiers retained in the database schema.
- Removed unsupported public pricing claims and aligned the public-site API documentation with the current response shape.
- Corrected API-contract documentation that described legacy public-server administration and pricing routes no longer mounted by the current URL configuration.
- Documented Aether 2050 personhood, wallet, escrow, and audit-chain limitations explicitly.

### Source and compatibility changes recorded in this package

- The developer API resolves historical organization and API-key access identifiers to the canonical `Standard` profile. Existing database values are not rewritten.
- Migration `orgs.0006_standard_access_profile_default` sets the `Standard` profile as the default for new organization records.
- Legacy pricing-catalogue records are deactivated by the non-user seed command. The active entitlement resolver is implemented in `backend/core/entitlements.py`; it is not backed by the legacy pricing table.
- Aether 2050 human-only lottery checks fail closed because this repository does not implement an independent human-personhood verification mechanism.
- The security changes documented in `PATCH_NOTES_SECURITY_HARDENING.md` are present in the source tree. Review that record for scope and limitations.

### Current validation status

The following checks were completed during this documentation and packaging pass:

- Markdown local-link, heading, and fenced-code-block validation;
- Python AST parsing and in-memory bytecode compilation for 253 Python files;
- shell-script syntax checks;
- JSON configuration and package-manifest parsing;
- YAML syntax parsing for both Compose files;
- JavaScript syntax validation for `frontend/public/widget.js`;
- ZIP archive integrity verification after packaging.

Docker Compose configuration validation was not run because the Docker CLI was
not available in the packaging environment. The complete Django test suite,
database-backed smoke scripts, Redis-backed integration tests, frontend and
console production builds, browser end-to-end tests, dependency audits, and
container builds were also not executed. The repository contains a narrow
Django URL-resolution test and deployment smoke scripts; these do not
constitute a comprehensive automated test suite.

### Known implementation and deployment boundaries

- Aether 2050 does not independently verify human personhood. Human-only lottery rounds remain unavailable until a separate verification mechanism is implemented and audited.
- Aether 2050 wallet and escrow amounts are internal accounting units; the source does not implement fiat settlement or bank payout rails.
- Hash-chained audit records are tamper-evident but are not independently immutable against a privileged database operator without external anchoring.
- Payment-related schema fields do not establish an active payment-collection workflow. The booking engine does not initiate payment collection from `requires_payment`; checkout, provider reconciliation, refund handling, and settlement are not exposed by the current integration API.
- TLS certificates, trusted proxy configuration, DNS, SMTP, monitoring, secret management, and backup storage require deployment-specific configuration and validation.
- Calendar, messaging, video, CRM, identity, and AI integrations depend on provider credentials, scopes, quotas, and external service availability.
- Features marked `NOT_STARTED` or `planned` in `IMPLEMENTATION_BACKLOG.md` are not part of the delivered implementation merely because they appear in planning documentation.

## Historical release record

The source tree includes historical 4.1 hardening and Staff workspace changes. Historical release validation statements must not be interpreted as validation of the current V4 package. Use the current validation status above and rerun the applicable checks against the target deployment.
