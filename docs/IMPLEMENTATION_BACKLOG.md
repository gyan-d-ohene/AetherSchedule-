# AetherSchedule V4 — Engineering Backlog

This file is the repository engineering backlog. It groups implementation
work into numbered tasks and workstreams spanning the customer application,
organization operations, developer platform, operator console, and shared
infrastructure. Task descriptions and status values are planning metadata;
they are not independent test evidence.

**Status semantics:**

| Status | Meaning |
| --- | --- |
| `VERIFIED` | The task was marked as implemented and its acceptance criteria were reviewed during the referenced development cycle. This status does not imply that the current package has passed a fresh test run. |
| `IMPLEMENTED` | Functionality exists; acceptance criteria not yet independently re-checked. |
| `IN_PROGRESS` | Active work. |
| `BLOCKED` | Cannot proceed without an external dependency (credentials, infrastructure, decision). |
| `NOT_STARTED` | Work that has not been implemented. A file, route, or user-interface control alone does not satisfy an acceptance criterion. |

A task counts as implemented only when the required behavior exists — a
model without a migration, a route without authorization, or a user-interface
control without a working backend does not satisfy the acceptance criteria.
Tasks describing placeholder analytics, simulated payment success, or workflow
editors without an execution service are recorded as `(planned)` with their
design dependencies; they are not represented as delivered capabilities in
the product documentation.

Priorities: `P0` = release blocker, `P1` = next release, `P2` = near-term,
`P3` = backlog.


## 1. Repository architecture (ARCH)

| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| ARCH-001 | repository-architecture | Repository forensics report | Produce docs/REPOSITORY_AUDIT.md covering every backend app, engine router, SPA feature and infra file with verified findings and file:line evidence. | — | P0 | Audit doc exists and every finding cites a file path; no fabricated claims. | VERIFIED |
| ARCH-002 | repository-architecture | Dependency map | Document service-to-service dependencies (Django <-> FastAPI <-> Redis <-> Postgres) and the shared-library contract surface in ARCHITECTURE.md. | ARCH-001 | P1 | Diagram + table in ARCHITECTURE.md matches the actual entrypoints. | VERIFIED |
| ARCH-003 | repository-architecture | Single source of business rules | Verify booking invariants (exclusion constraints, hold re-validation) live in exactly one layer per rule; document ownership per rule. | — | P1 | ARCHITECTURE.md lists each invariant with its owning layer. | VERIFIED |
| ARCH-004 | repository-architecture | Frontend feature module boundaries | Keep one directory per feature under frontend/src/features with its own strings.ts; document the convention. | — | P2 | No feature imports another feature's internals; i18n auto-discovery works. | NOT_STARTED |
| ARCH-005 | repository-architecture | Console app isolation | Operator console stays a separate Vite app with no shared bundle with the public SPA. | — | P1 | Console dist has its own vendor chunk; no dashboard code imported. | VERIFIED |
| ARCH-006 | repository-architecture | Import hygiene audit | No circular imports across apps; app code imports core/ and aether_shared/ only through their public symbols. | — | P2 | Boot is clean; no cross-app private imports in grep. | NOT_STARTED |
| ARCH-007 | repository-architecture | Dead code sweep | Remove or document every unused model/route (Coupon orphan reviewed, SmsUsage gating documented). | — | P3 | grep shows no unreachable route; remaining orphans have docstrings explaining why. | NOT_STARTED |
| ARCH-008 | repository-architecture | Duplicate implementation check | Ensure Django and the engine never re-implement the same mutation (reschedule/cancel proxied to engine). | — | P1 | engine_client usage documented; direct-insert paths only as documented degraded fallbacks. | NOT_STARTED |
| ARCH-009 | repository-architecture | Task ownership normalization | Celery task functions live in their owning apps where practical while keeping the beat task-name contract stable. | — | P3 | Beat schedule unchanged; every task name resolves at worker boot. | NOT_STARTED |
| ARCH-010 | repository-architecture | Versioned release notes | RELEASE_NOTES.md records every hardening release with implemented/verified counts. | — | P2 | 4.1 section present with itemized changes. | NOT_STARTED |
| ARCH-011 | repository-architecture | Branch/tag strategy | Document git branching, tagging and hotfix flow for the platform. | — | P3 | RELEASE_NOTES or PRODUCTION_OPERATIONS describes the flow. | NOT_STARTED |
| ARCH-012 | repository-architecture | Bundle size budgets | Frontend production build stays within reasonable chunk budgets; heavy libs code-split. | ARCH-004 | P3 | vite build completes; chart/vendor chunks split as configured. | NOT_STARTED |
| ARCH-013 | repository-architecture | Type safety coverage | TypeScript strict mode passes on frontend, console and SDK with zero errors. | — | P1 | tsc --noEmit exits 0 on all three projects. | VERIFIED |
| ARCH-014 | repository-architecture | Python type coverage | Backend hot paths (core/, apps/*/services.py, engine services) carry annotations; mypy optional follow-up. | — | P3 | Annotated signatures on all public service functions. | NOT_STARTED |
| ARCH-015 | repository-architecture | Editor/config hygiene | Shared editorconfig + lint configs committed so contributions are consistent. | — | P3 | Configs exist at repo root; no conflicting settings. | NOT_STARTED |
| ARCH-016 | repository-architecture | Reproducible dev bootstrap | bootstrap_setup.py + compose override give a working dev stack from a clean clone. | — | P1 | Fresh clone + quickstart commands boot the stack. | NOT_STARTED |
| ARCH-017 | repository-architecture | Dependency pinning policy | requirements.txt and package-lock.json pin upper bounds; engine deps upper-bound pinned. | — | P2 | No unpinned ranges in engine requirements. | VERIFIED |
| ARCH-018 | repository-architecture | License files | Third-party notices collected in docs/OPEN_SOURCE_INVENTORY.md with licenses. | — | P2 | Inventory lists license per dependency. | VERIFIED |
| ARCH-019 | repository-architecture | Repository structure doc | Directory-by-directory map of backend/apps, engine/app, frontend/src, console/src, sdk, cli, shared. | — | P2 | ARCHITECTURE.md section covers all nine top-level trees. | VERIFIED |
| ARCH-020 | repository-architecture | Architecture decision records | ADRs for the five biggest decisions (two-backend split, single Postgres, outbox pattern, bootstrap-store configuration, RBAC model). | ARCH-002 | P3 | docs/ADR or ARCHITECTURE.md section records decision + rationale. | NOT_STARTED |

## 2. Database architecture (DB)


| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| DB-001 | database-architecture | PostgreSQL 16 single-database policy | One authoritative database; document why every subsystem (engine included) reads/writes the same Postgres. | — | P0 | ARCHITECTURE.md documents the policy; both backends share the DSN. | VERIFIED |
| DB-002 | database-architecture | Double-booking exclusion constraints | EXCLUDE USING gist on bookings (host, time_range) and booking_resources stays the authoritative conflict guard. | — | P0 | Constraints present in migrations and enforced at insert. | VERIFIED |
| DB-003 | database-architecture | Idempotency-unique constraints | Idempotency keys scoped per event type with unique constraint backing. | — | P1 | Duplicate create with same key returns the original booking. | NOT_STARTED |
| DB-004 | database-architecture | FK + index coverage review | Every FK has a supporting index for its hot query path; org-scoped queries are indexed. | — | P1 | No seq-scan on org-scoped list endpoints for large tables. | NOT_STARTED |
| DB-005 | database-architecture | Check constraints | Range validity checks (blocked_dates_valid_range, staff_shifts_valid_range, staff_leave_valid_range) present. | — | P2 | Invalid ranges rejected at the DB layer. | VERIFIED |
| DB-006 | database-architecture | Migration safety process | Migrations serialized with a Postgres advisory lock in the entrypoint; documented for operators. | — | P1 | docker-entrypoint.sh holds advisory lock across migrate. | VERIFIED |
| DB-007 | database-architecture | Migration consistency check in CI | makemigrations --check runs on every settings module. | — | P1 | No changes detected; release validation runs the command. | VERIFIED |
| DB-008 | database-architecture | Soft-delete policy | deleted_at used only where list queries need it (orgs, event types); document where hard delete is correct. | — | P2 | ARCHITECTURE.md documents the soft-delete inventory. | VERIFIED |
| DB-009 | database-architecture | Retention policies | Org-configurable audit + data retention enforced by the daily prune task. | — | P2 | Prune task deletes rows older than the org policy and logs counts. | NOT_STARTED |
| DB-010 | database-architecture | Audit trail integrity | Application-level append-only audit and booking-event paths; hash-chain for Aether 2050 audit links. | — | P1 | Application routes do not expose update/delete operations for the reviewed event records. | VERIFIED |
| DB-011 | database-architecture | Connection pooling | CONN_MAX_AGE + engine pool sizing documented; no per-request connection storms. | — | P2 | Sustained load does not open more connections than workers x threads. | NOT_STARTED |
| DB-012 | database-architecture | N+1 elimination | List endpoints use select_related/prefetch_related for FK-heavy serializers. | — | P2 | Booking/calendar/org list endpoints issue bounded queries. | NOT_STARTED |
| DB-013 | database-architecture | Unbounded query guards | All list endpoints paginate or clamp ranges (calendar, slots, exports capped). | — | P1 | No endpoint returns unbounded rows; exports capped at documented limits. | NOT_STARTED |
| DB-014 | database-architecture | Backup/restore runbook | pg_dump -Fc custom format + verified restore procedure. | — | P1 | scripts/pg_backup.sh + pg_restore.sh documented in BACKUP_AND_RESTORE.md. | NOT_STARTED |
| DB-015 | database-architecture | Data model review for finance | PaymentRecord schema reviewed against the current integration boundary (records only; no payment service provider is integrated in core). | — | P3 | FIN workstream decisions recorded; no fake transactions possible. | NOT_STARTED |
| DB-016 | database-architecture | Transaction boundaries | Multi-table mutations (booking + mirrors + outbox) wrapped in transaction.atomic. | — | P1 | No partial-write window in booking creation paths. | VERIFIED |
| DB-017 | database-architecture | Timezone-safe storage | All timestamps stored UTC (USE_TZ); display tz computed per user/org. | — | P1 | No naive datetime columns; tz conversion at render boundaries only. | VERIFIED |
| DB-018 | database-architecture | Sensitive column encryption | *_enc columns (tokens, secrets, TOTP) Fernet-encrypted with MultiFernet ring. | — | P1 | No plaintext secret columns; rotation documented. | VERIFIED |
| DB-019 | database-architecture | Database health probes | /healthz + /api/v1/sched/healthz check DB and Redis without leaking exception text. | — | P2 | Health endpoints return 503 on degraded DB; message generic. | VERIFIED |
| DB-020 | database-architecture | Query performance baseline | EXPLAIN baseline for the ten hottest queries recorded in docs for regression tracking. | — | P3 | Baseline table exists in PRODUCTION_OPERATIONS.md. | NOT_STARTED |

## 3. Multi-tenancy (TEN)

| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| TEN-001 | multi-tenancy | Org as primary tenant | Organization is the tenant root; every tenant-scoped row carries org FK with cascade rules. | — | P0 | No tenant-scoped table lacks an org scoping column or equivalent. | VERIFIED |
| TEN-002 | multi-tenancy | Anti-enumeration 404 | Org-scoped endpoints return 404 (not 403) for non-members so org existence is never leaked. | — | P0 | org_route/scheduling guards implement the pattern consistently. | VERIFIED |
| TEN-003 | multi-tenancy | Membership-scoped queries | Every org query joins through the caller's active membership or platform-admin check. | — | P0 | Code review of org-scoped endpoints shows no unguarded org query. | VERIFIED |
| TEN-004 | multi-tenancy | Platform-admin boundary | is_platform_admin grants separate staff_route surface only; never merged into business APIs. | — | P1 | Admin routes mount on separate URLs; scope map enforced. | VERIFIED |
| TEN-005 | multi-tenancy | API-key tenant binding | Devplatform API keys resolve only to their issuing org; scope map gates endpoints. | — | P1 | Cross-org API access with a key returns 403/404. | VERIFIED |
| TEN-006 | multi-tenancy | Engine org isolation | Slot/resource queries filter by org and authorize via membership/admin/key-owner rules. | — | P1 | authorize_org_access covers slots, resources and recommendations. | VERIFIED |
| TEN-007 | multi-tenancy | Cross-tenant no-show scoring fix | No-show risk counts prior no-shows within the same org only. | TEN-006 | P1 | Score for the same attendee differs per org as expected. | VERIFIED |
| TEN-008 | multi-tenancy | Booking-page host scoping | Public org booking page renders only hosts with an active org membership. | — | P2 | Foreign user slug under a valid org slug 404s. | VERIFIED |
| TEN-009 | multi-tenancy | Org calendar visibility | Org-wide calendar requires bookings.view_all; members see own bookings only. | — | P2 | Member request returns own bookings; manager request returns all. | VERIFIED |
| TEN-010 | multi-tenancy | Team manager validation | Team managers must be active members of the same org. | — | P2 | PATCH/POST with a foreign user id is rejected 400. | VERIFIED |
| TEN-011 | multi-tenancy | Webhook payload tenancy | Outbound payloads carry only the owning org's data; no cross-org references. | — | P2 | Payload review shows org-scoped data only. | NOT_STARTED |
| TEN-012 | multi-tenancy | Event routing tenancy | Webhook/event subscriptions are per-org/per-app; delivery fan-out respects ownership. | — | P1 | One org's event never reaches another org's endpoint. | NOT_STARTED |
| TEN-013 | multi-tenancy | Search tenancy | Customer/booking search endpoints filter by caller scope (own org). | — | P1 | Requests using foreign tenant identifiers are rejected by organization-scoped query resolution. | VERIFIED |
| TEN-014 | multi-tenancy | File storage tenancy | Uploads resolve strictly inside their directory; no guessable cross-tenant paths. | — | P2 | Avatar serving rejects path traversal attempts (keep verified). | VERIFIED |
| TEN-015 | multi-tenancy | Tenant export | Org data export endpoint produces a complete JSON/CSV bundle for the requesting org only. | — | P2 | Export contains no rows outside the org. | NOT_STARTED |
| TEN-016 | multi-tenancy | Tenant deletion/erasure | Org delete + GDPR erasure anonymize member data while preserving booking history integrity. | — | P2 | Erasure runbook documented; anonymization verified in erasure service. | NOT_STARTED |
| TEN-017 | multi-tenancy | Tenant quotas | Org-level quotas (entitlements) always-unlimited by policy but enforced server-side as pass-through guards. | — | P3 | enforce_limit calls remain in code for future policy changes. | VERIFIED |
| TEN-018 | multi-tenancy | Sandbox isolation | sk_test_ keys hit sandbox tables only; sandbox bookings never mix with live. | — | P2 | Sandbox booking creation lands in SandboxBooking with mode-scoped objects. | VERIFIED |
| TEN-019 | multi-tenancy | Tenant audit | Per-org audit log with CSV/JSON export (50k cap). | — | P2 | Org admins can export their own audit trail only. | VERIFIED |
| TEN-020 | multi-tenancy | Tenant onboarding wizard | Guided business creation (details/brand/team/done) for every new org. | — | P2 | Wizard at /dashboard/business/new completes to an active org. | VERIFIED |

## 4. Developer accounts (DEV)

| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| DEV-001 | developer-accounts | Developer registration | Email/password registration with verification and the shared auth stack. | — | P1 | Register + verify endpoints work with rate limits. | VERIFIED |
| DEV-002 | developer-accounts | Developer profile | DeveloperProfile (org-linked display name, bio, website, verified badge) via devplatform. | — | P1 | Profile CRUD through the developer surface; marketplace shows it. | NOT_STARTED |
| DEV-003 | developer-accounts | Developer organizations | Any org can act as a developer org (org = developer identity). | — | P1 | OAuth apps/marketplace entries tie to orgs. | VERIFIED |
| DEV-004 | developer-accounts | Team invitations | Org invitations with hashed single-use tokens and accept/decline flows. | — | P1 | Invite → accept → membership created; tokens consumed once. | VERIFIED |
| DEV-005 | developer-accounts | Developer roles | Membership roles + custom Role rows with JSON permission sets. | — | P1 | Custom role resolves through core.permissions with cache. | VERIFIED |
| DEV-006 | developer-accounts | Access policies | Org security policy (2FA requirement, IP allowlist, session cap) enforced server-side. | — | P2 | PATCH /orgs/<slug>/security changes behavior on login. | NOT_STARTED |
| DEV-007 | developer-accounts | Developer activity history | Per-user audit events + login history endpoints. | — | P2 | me/login-history + org audit show real events. | VERIFIED |
| DEV-008 | developer-accounts | Account recovery | Password reset via hashed single-use tokens; email verified before use. | — | P0 | Reset flow enforces token expiry and single-use redemption. | VERIFIED |
| DEV-009 | developer-accounts | Session management | UserSession families with revocation, device history and revoke-others. | — | P1 | Sessions list/kill endpoints operate on real sessions. | VERIFIED |
| DEV-010 | developer-accounts | 2FA enrollment | TOTP enrollment requires account password; activation replaces recovery codes. | — | P1 | Enroll requires password; login enforces challenge when enabled. | VERIFIED |
| DEV-011 | developer-accounts | 2FA lockout integration | 2FA challenge failures feed the same lockout counter as passwords. | — | P1 | 5 failures/15 min lockout applies. | VERIFIED |
| DEV-012 | developer-accounts | Suspicious login detection | UserLoginAttempt records anomalies; security events land in audit. | — | P2 | Failed logins visible in control-plane security center. | VERIFIED |
| DEV-013 | developer-accounts | Login throttling | Login, register, forgot-password rate limits with captcha/ALTCHA where exposed. | — | P0 | 429s after configured budgets. | VERIFIED |
| DEV-014 | developer-accounts | Credential rotation hooks | Per-user midnight secret rotation with grace window. | — | P3 | Rotation task runs at each user's real local midnight. | NOT_STARTED |
| DEV-015 | developer-accounts | Service accounts | Machine-to-machine credentials via scoped API keys (no interactive login). | — | P2 | API keys authenticate engine/devplatform calls within scope. | NOT_STARTED |
| DEV-016 | developer-accounts | Account linking (social) | Social accounts connect to existing emails with explicit linking, never email-equality auto-merge. | — | P2 | Social login with a mismatched email does not merge accounts. | NOT_STARTED |
| DEV-017 | developer-accounts | Developer verification | Marketplace developer verification workflow (badge) controlled by operators. | — | P3 | Verified badge reflected in directory. | NOT_STARTED |
| DEV-018 | developer-accounts | Developer onboarding checklist | First-run checklist walks developers through keys → webhooks → first call. | — | P3 | Checklist state real (derived from actual resources). | NOT_STARTED |
| DEV-019 | developer-accounts | Developer API tokens revocation | Logout/suspension revokes sessions and kills API access immediately. | — | P1 | Suspended user's bearer tokens fail on next request. | VERIFIED |
| DEV-020 | developer-accounts | Developer account deletion | GDPR export + account deletion with erasure service. | — | P2 | Deletion anonymizes; export provides the data first. | NOT_STARTED |

## 5. Application registry (APP)

| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| APP-001 | application-registry | OAuth application registry | OAuthApplication rows with client_id/secret hashing, redirect URIs and scopes. | — | P1 | App creation via management API persists and secrets show once. | VERIFIED |
| APP-002 | application-registry | Application lifecycle | pending → approved → suspended statuses with operator review workflow. | — | P1 | Status transitions audited; suspended apps fail OAuth. | VERIFIED |
| APP-003 | application-registry | Per-app credentials | Client secrets hashed; enc copy for display-once only; never logged. | — | P0 | No plaintext secret storage beyond the show-once response. | VERIFIED |
| APP-004 | application-registry | Application environments | Dev/staging/prod isolation via live/test mode on keys and tokens. | — | P2 | sk_test_ keys hit sandbox; mode recorded on objects. | VERIFIED |
| APP-005 | application-registry | API keys with scopes | Scoped publishable/secret keys, rotation, expiry, revocation, last-used tracking. | — | P1 | Key CRUD + rotation endpoints enforce scope gating. | VERIFIED |
| APP-006 | application-registry | Key IP allowlists | Per-key IP allowlist enforced with the hardened client_ip extraction. | TEN-005 | P1 | Spoofed XFF cannot pass an allowlist. | NOT_STARTED |
| APP-007 | application-registry | Application audit history | App-level audit trail for create/update/suspend/review. | — | P2 | AuditLog rows for every app mutation. | NOT_STARTED |
| APP-008 | application-registry | Application health | App usage dashboards (AppUsageDaily) + uptime samples. | — | P2 | Usage endpoint returns real aggregates. | NOT_STARTED |
| APP-009 | application-registry | Marketplace listing data | Category, tagline, embed_url, data_deletion_url on apps. | — | P2 | Directory renders real fields. | NOT_STARTED |
| APP-010 | application-registry | Install flow | One-click OAuth install with consent, uninstall + data-deletion pair. | — | P1 | Install/uninstall lifecycle audited and functional. | NOT_STARTED |
| APP-011 | application-registry | App analytics | Installs, active orgs, api_calls per day per app. | — | P3 | Analytics endpoint returns real counts. | NOT_STARTED |
| APP-012 | application-registry | App collaborators | Org team model governs who can edit apps (org membership roles). | — | P3 | Non-members cannot modify an org's apps. | NOT_STARTED |
| APP-013 | application-registry | Sandbox playground seeder | Deterministic fake data seeder for sk_test_ sandboxes only. | — | P3 | Sandbox seeding works; live mode never seeded. | NOT_STARTED |
| APP-014 | application-registry | App suspension blast radius | Suspending an app revokes its tokens and blocks MCP connectors owned by it. | — | P2 | Suspension kills live tokens immediately. | NOT_STARTED |
| APP-015 | application-registry | Application configuration API | Management API for app CRUD with validation + error dictionary. | — | P1 | Dev management endpoints documented in the OpenAPI spec. | NOT_STARTED |
| APP-016 | application-registry | Redirect URI validation | Strict redirect_uri matching at consent + token exchange. | — | P0 | Unregistered redirect URIs rejected. | VERIFIED |
| APP-017 | application-registry | Application logos/assets | Logo URL fields validated; no arbitrary file upload surface for apps. | — | P3 | Logo rendering safe (URL field only). | NOT_STARTED |
| APP-018 | application-registry | Multi-app per org | Orgs own multiple apps with independent credentials. | — | P2 | Two apps on one org do not share tokens. | NOT_STARTED |
| APP-019 | application-registry | Review notes + reviewer tracking | Operator review notes and reviewer id stored on apps. | — | P2 | reviewed_by/reviewed_at set on approval. | NOT_STARTED |
| APP-020 | application-registry | App deletion compliance | Uninstall triggers documented data-deletion contract (URL + audit). | — | P2 | Uninstall + delete-data flow recorded. | NOT_STARTED |

## 6. Developer APIs (API)

| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| API-001 | developer-apis | Versioned API surface | All developer endpoints under /api/v1/dev/* with an API version header/deprecation policy. | — | P1 | openapi.json documents the version; Sunset headers on deprecated routes. | VERIFIED |
| API-002 | developer-apis | OpenAPI 3.1 spec served | /api/v1/dev/openapi.json generated from the real route table. | — | P0 | Spec paths match registered routes exactly (no phantom endpoints). | VERIFIED |
| API-003 | developer-apis | Contract drift removal | Removed payments/coupons/billing paths from the spec; holds release route corrected. | API-002 | P1 | No spec path 404s; /holds/{id}/release documented. | VERIFIED |
| API-004 | developer-apis | Standardized error envelope | Every error returns {error:{code,message,details}} with an error-code dictionary. | — | P1 | All error paths use the envelope; /dev/error-codes lists codes. | VERIFIED |
| API-005 | developer-apis | Cursor pagination | List endpoints support cursor/page pagination with stable ordering. | — | P1 | Large lists paginate consistently across dev endpoints. | VERIFIED |
| API-006 | developer-apis | Filtering + sorting | List endpoints accept documented filter/sort parameters. | — | P2 | Filter params validated; unknown params ignored safely. | NOT_STARTED |
| API-007 | developer-apis | Idempotency keys | POST booking/hold/coupon mutations honor Idempotency-Key scoped per event type. | — | P1 | Replay returns the original response without duplicate creation. | NOT_STARTED |
| API-008 | developer-apis | Per-key rate limits | X-RateLimit-* headers + per-key budgets enforced in devplatform enforcement. | — | P1 | Limit headers present; 429 includes Retry-After. | VERIFIED |
| API-009 | developer-apis | Usage metering | UsageHour rollups power /dev/usage with hourly granularity. | — | P2 | Usage endpoint aggregates real ApiRequestLog rows. | VERIFIED |
| API-010 | developer-apis | API request logs | ApiRequestLog rows per request with request_id for tracing. | — | P2 | Request id echoed in response headers and logs. | VERIFIED |
| API-011 | developer-apis | Request tracing | X-Request-ID propagated nginx → Django → engine → logs. | — | P2 | One id visible across service logs for a single request. | VERIFIED |
| API-012 | developer-apis | API explorer / try-it console | Dashboard try-it console executes real calls with a held-in-memory key. | — | P2 | Console calls hit real endpoints; key never persisted to disk. | NOT_STARTED |
| API-013 | developer-apis | Batch endpoint | Batch API executes up to N operations with per-item results. | — | P3 | Batch respects scopes + rate limits. | NOT_STARTED |
| API-014 | developer-apis | Circuit breakers | CircuitBreakerState protects engine/external calls from cascade failure. | — | P3 | Open circuit short-circuits with a clear error. | NOT_STARTED |
| API-015 | developer-apis | Error code dictionary | Documented dictionary endpoint mapping codes → meaning/remediation. | — | P2 | /dev/error-codes matches codes actually emitted. | NOT_STARTED |
| API-016 | developer-apis | Changelog + RSS | ChangelogEntry rows power /dev/changelog + RSS feed. | — | P3 | Changelog reflects real releases. | NOT_STARTED |
| API-017 | developer-apis | Status/uptime/maintenance APIs | StatusIncident/UptimeSample/MaintenanceWindow surface real health. | — | P2 | Status endpoints reflect recorded samples, not hardcoded values. | NOT_STARTED |
| API-018 | developer-apis | Deprecation policy | Sunset headers + docs describe the removal timeline for old fields. | — | P3 | Policy section in DEVELOPER_GUIDE. | NOT_STARTED |
| API-019 | developer-apis | Altcha-protected public flows | Public booking/waitlist/claim flows require single-use ALTCHA. | — | P1 | Requests without a solved challenge are rejected. | NOT_STARTED |
| API-020 | developer-apis | API quota reporting | Current entitlement resolver reports usage without applying count limits. | — | P3 | /dev/usage shows real numbers with no artificial limits. | VERIFIED |

## 7. OAuth and identity (OAUTH)

| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OAUTH-001 | oauth-identity | Authorization code + PKCE | S256-only PKCE authorization code flow with consent screen. | — | P0 | Plain/code challenges rejected; consent persists. | VERIFIED |
| OAUTH-002 | oauth-identity | Client credentials flow | M2M token issuance for confidential apps. | — | P1 | Client credentials token works within scopes. | VERIFIED |
| OAUTH-003 | oauth-identity | Refresh token rotation | Refresh tokens rotate with reuse detection killing the family. | — | P0 | Replayed refresh revokes the client's tokens. | VERIFIED |
| OAUTH-004 | oauth-identity | Token introspection (RFC 7662) | Scoped introspection endpoint for resource servers. | — | P2 | Introspection scoped to caller's client/org. | VERIFIED |
| OAUTH-005 | oauth-identity | Token revocation (RFC 7009) | Revocation endpoint kills access+refresh pairs. | — | P2 | Revoked tokens fail immediately. | VERIFIED |
| OAUTH-006 | oauth-identity | Consent ledger | ConsentRecord rows per grant/revoke with scopes and actor. | — | P1 | Consent history queryable; revoke updates ledger. | VERIFIED |
| OAUTH-007 | oauth-identity | OIDC discovery | Discovery-based OIDC with fail-closed id_token verification (issuer/aud/exp/JWKS, alg allowlist). | — | P2 | Invalid issuer/alg rejected; metadata cached 1h. | VERIFIED |
| OAUTH-008 | oauth-identity | SAML SSO | Signed-response requirement, InResponseTo pinning, NotBefore/NotOnOrAfter + Audience validation. | — | P2 | Replay/re-injection attacks fail closed. | VERIFIED |
| OAUTH-009 | oauth-identity | Domain verification | DNS TXT domain verification for SSO configs. | — | P3 | Verified domains gate JIT provisioning. | NOT_STARTED |
| OAUTH-010 | oauth-identity | JWT kid rotation | dev_jwt_keys rotation with retire/revoke windows; legacy static-secret tokens still verify. | — | P1 | Rotated keys sign new tokens; old tokens verify until retire. | VERIFIED |
| OAUTH-011 | oauth-identity | Fail-closed kid resolution | Unknown/undecryptable kid → token rejected in both backends. | — | P1 | Engine mirror rejects unknown kids (verified in deps.py). | VERIFIED |
| OAUTH-012 | oauth-identity | Session-bound tokens | Access/refresh carry sid; revocation checked per request. | — | P0 | Revoked session kills the token immediately. | VERIFIED |
| OAUTH-013 | oauth-identity | Impersonation session binding | Impersonate tokens bind to the admin's session; admin logout ends impersonation. | — | P1 | Impersonation dies with the admin session (4.1). | VERIFIED |
| OAUTH-014 | oauth-identity | Silent-refresh hardening | Only session-bound access tokens may silently rotate; sid-less/impersonate tokens rejected. | OAUTH-012 | P1 | silent-refresh returns 401 reauth_required for non-access tokens. | VERIFIED |
| OAUTH-015 | oauth-identity | Social login exchange | Single-use exchange codes traded for the session pair. | — | P2 | Code replay rejected; rate limited. | VERIFIED |
| OAUTH-016 | oauth-identity | Scopes management | Scope catalogue + per-app/per-key scope gating across endpoints. | — | P1 | Scope violations 403 with the required scope in the error. | VERIFIED |
| OAUTH-017 | oauth-identity | Token leakage defense | Secrets hashed at rest; token prefixes for lookup only. | — | P1 | No full token stored; DB dump cannot mint requests. | VERIFIED |
| OAUTH-018 | oauth-identity | Consent screen hardening | Consent page HTML-escapes app names/scope labels. | — | P2 | Escaping verified in the consent template. | VERIFIED |
| OAUTH-019 | oauth-identity | OIDC/SAML metadata SSRF guard | Issuer/metadata URLs validated against private ranges before fetch. | — | P2 | Private-range IdP URLs rejected (4.1). | VERIFIED |
| OAUTH-020 | oauth-identity | Logout + session revocation UX | Logout kills the session family; revoke-others supported. | — | P1 | After logout the access token stops working. | VERIFIED |

## 8. Authorization (AUTHZ)

| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| AUTHZ-001 | authorization | RBAC matrix | ROLE_PERMISSIONS covers owner/org_admin/team_manager/member/guest with explicit permission keys. | — | P0 | Matrix in aether_shared/constants drives both UI and API checks. | VERIFIED |
| AUTHZ-002 | authorization | Custom roles | Org-defined Role rows with JSON permissions + Redis-cached resolution. | — | P1 | Custom role grants/denies work with cache invalidation on edit. | VERIFIED |
| AUTHZ-003 | authorization | staff.view / staff.manage permissions | New staff workspace permissions wired into the matrix and enforced in staff APIs. | — | P1 | Members without staff.view see only their own rows. | VERIFIED |
| AUTHZ-004 | authorization | Server-side enforcement only | Frontend permission checks are cosmetic; the API is the authority. | — | P0 | Every mutating endpoint re-checks permissions server-side. | VERIFIED |
| AUTHZ-005 | authorization | Object-level permission checks | Org-object helpers (_check_object_permission etc.) run on every object fetch. | — | P0 | IDOR sweep found no unguarded object accessor. | VERIFIED |
| AUTHZ-006 | authorization | Operator scope map | Console roles (superadmin/operator and 9 admin specializations) map to endpoint scopes. | — | P1 | Operator cannot call superadmin-only endpoints. | VERIFIED |
| AUTHZ-007 | authorization | Privileged action audit | Every admin action writes AuditLog with actor + target + metadata. | — | P1 | Bulk user ops write per-user audit rows. | VERIFIED |
| AUTHZ-008 | authorization | Impersonation permission | users.impersonate scope restricted to superadmin; flag-gated + audited. | — | P1 | Non-superadmin cannot impersonate. | VERIFIED |
| AUTHZ-009 | authorization | Destructive-action confirmations | Dangerous control-plane actions require password+TOTP re-auth or explicit confirm. | — | P1 | AI approvals and kill switches demand re-auth. | VERIFIED |
| AUTHZ-010 | authorization | Permission-change monitoring | Role/membership changes audited and visible in security center. | — | P2 | Security center lists permission-change events. | NOT_STARTED |
| AUTHZ-011 | authorization | API scope map | Devplatform scopes (read:/write:*) gate every dev endpoint. | — | P1 | Scope map in scopes.py covers registered routes. | NOT_STARTED |
| AUTHZ-012 | authorization | Frontend route guards | SPA hides routes for missing permissions but never trusts client state. | — | P2 | Direct URL access to unauthorized page shows empty/error state. | VERIFIED |
| AUTHZ-013 | authorization | Entitlement pass-through | enforce_limit/enforce_feature retain compatibility signatures; current resolver does not reject the configured default profile. | — | P3 | Calls present; no artificial restrictions. | VERIFIED |
| AUTHZ-014 | authorization | Owner transfer | Ownership transfer with one-owner constraint + confirmation. | — | P2 | Transfer moves owner safely; constraint holds. | NOT_STARTED |
| AUTHZ-015 | authorization | Org delete permission | org.delete restricted to owner with slug confirmation. | — | P1 | Only owner sees the delete path. | NOT_STARTED |
| AUTHZ-016 | authorization | Team-scoped permissions | team_manager permission sets bound to their teams for round-robin management. | — | P2 | Team manager cannot manage other teams' data. | NOT_STARTED |
| AUTHZ-017 | authorization | Security policy enforcement | Org IP allowlist/2FA-required/session-cap policies applied at login. | — | P2 | Policy changes alter login behavior immediately. | NOT_STARTED |
| AUTHZ-018 | authorization | Anti-privilege-escalation review | No endpoint lets a member escalate their own role. | — | P0 | Role changes require org.members.remove/org.roles.edit or operator scope. | VERIFIED |
| AUTHZ-019 | authorization | Guest role isolation | guest role sees minimal data (no customer PII). | — | P2 | Guest members cannot list customers/bookings. | NOT_STARTED |
| AUTHZ-020 | authorization | Authorization test matrix | Documented matrix (role x endpoint) for the ten most sensitive endpoints. | — | P2 | Matrix in SECURITY.md or DEVELOPER_GUIDE. | NOT_STARTED |

## 9. White-label infrastructure (WL)

| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| WL-001 | white-label | Org branding fields | Logo, brand colors, typography hints on Organization; reflected in org surfaces. | — | P2 | Branding page updates persist and render. | NOT_STARTED |
| WL-002 | white-label | Booking page branding | Org booking pages render org brand (logo/colors) for customers. | — | P2 | Public booking page shows the org's brand. | NOT_STARTED |
| WL-003 | white-label | Custom domains | Org custom_domain field with host routing at nginx. | — | P3 | Custom domain serves the org booking page. | NOT_STARTED |
| WL-004 | white-label | Domain ownership verification | Safe verification flow (TXT token) preventing takeover. | — | P3 | Unverified domains cannot claim trusted pages. | NOT_STARTED |
| WL-005 | white-label | Custom login/registration branding | Org-configurable auth page presentation within platform constraints. | — | P3 | Config fields exist and are honored in themed surfaces. | NOT_STARTED |
| WL-006 | white-label | Email template branding | NotificationTemplate rows per org/locale with brand placeholders. | — | P2 | Org emails use org templates when present. | NOT_STARTED |
| WL-007 | white-label | Customer portal branding | Customer-facing manage/waitlist pages themed per org. | — | P3 | Theming visible on manage pages. | NOT_STARTED |
| WL-008 | white-label | Application branding (dev apps) | OAuth apps carry name/logo/homepage for consent + directory. | — | P2 | Consent screen shows the app's own brand. | NOT_STARTED |
| WL-009 | white-label | Legal pages per org | LegalPage rows + /legal/:slug rendering. | — | P2 | Org legal content editable and served. | NOT_STARTED |
| WL-010 | white-label | Support links | Org-configurable support contact surfaced on customer pages. | — | P3 | Support link renders on booking/manage surfaces. | NOT_STARTED |
| WL-011 | white-label | Favicon management | Org favicon config where custom domains serve. | — | P3 | Favicon served for custom domains. | NOT_STARTED |
| WL-012 | white-label | Whitelist-safe email senders | From addresses per org via runtime config (no spoofing of other domains). | — | P2 | Sender config validated; DEFAULT_FROM_EMAIL honored. | NOT_STARTED |
| WL-013 | white-label | Brand asset validation | Logo URLs validated (scheme/host checks) at save. | — | P3 | javascript:/data: URLs rejected. | NOT_STARTED |
| WL-014 | white-label | Theme tokens in SPA | CSS custom properties drive brand colors on org surfaces. | — | P2 | Theming via tokens, not hardcoded colors. | NOT_STARTED |
| WL-015 | white-label | Widget white-label | Embeddable widget.js parameterized (color/label/lang) per merchant. | — | P2 | Widget attributes change rendered UI. | NOT_STARTED |
| WL-016 | white-label | Custom subdomain routing | Wildcard subdomain support for org booking pages (documented nginx setup). | — | P3 | Docs describe DNS + nginx configuration. | NOT_STARTED |
| WL-017 | white-label | TLS for custom domains | Documented certbot flow for custom domain certificates. | — | P3 | DEPLOYMENT.md covers the procedure. | NOT_STARTED |
| WL-018 | white-label | Booking page privacy | Org-level booking page visibility settings respected. | — | P2 | Hidden orgs/users do not render public pages. | NOT_STARTED |
| WL-019 | white-label | White-label email footers | Org address/brand footer in transactional emails. | — | P3 | Footer rendered from org settings. | NOT_STARTED |
| WL-020 | white-label | Domain health monitoring | Documented external uptime/monitoring guidance for custom domains. | — | P3 | PRODUCTION_OPERATIONS mentions domain monitoring. | NOT_STARTED |

## 10. Developer SDKs and CLI (SDK)

| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| SDK-001 | sdk-cli | TypeScript SDK | Zero-dependency typed SDK covering auth, event types, availability, bookings, webhooks. | — | P1 | SDK typecheck passes; methods cover the core surface. | NOT_STARTED |
| SDK-002 | sdk-cli | Python SDK | aether_sdk package with the same surface + ALTCHA solver for public flows. | — | P1 | Import works; booking flow helper present. | NOT_STARTED |
| SDK-003 | sdk-cli | CLI | cli/aether for login, event types, bookings, webhooks verification. | — | P2 | CLI commands run against a live stack. | NOT_STARTED |
| SDK-004 | sdk-cli | Webhook signature verification helpers | SDKs verify t=…,v1=… HMAC signatures with replay protection. | — | P1 | Verify helper rejects bad/replayed signatures. | NOT_STARTED |
| SDK-005 | sdk-cli | SDK version sync | SDK/CLI versions track platform releases (4.x). | — | P2 | Version strings updated with releases. | NOT_STARTED |
| SDK-006 | sdk-cli | Generated SDKs from OpenAPI | OpenAPI Generator evaluation for Go/PHP/Java/C# outputs (documented, not bundled). | — | P3 | OPEN_SOURCE_INVENTORY notes the evaluation + command. | NOT_STARTED |
| SDK-007 | sdk-cli | SDK auth flows | Token refresh handling + cookie/body refresh parity with the SPA. | — | P2 | SDK refresh path matches /auth/token/refresh contract. | NOT_STARTED |
| SDK-008 | sdk-cli | SDK error typing | ApiError-shaped errors with code/status surfaced to callers. | — | P2 | Errors carry code + status. | NOT_STARTED |
| SDK-009 | sdk-cli | Retry/idempotency helpers | SDK helpers send Idempotency-Key on mutations. | — | P3 | Helpers documented in DEVELOPER_GUIDE. | NOT_STARTED |
| SDK-010 | sdk-cli | SDK docs + examples | DEVELOPER_GUIDE quickstarts for TS/Python/CLI. | — | P2 | Quickstart code matches real SDK APIs. | NOT_STARTED |
| SDK-011 | sdk-cli | SDK validation policy | Smoke scripts are present; dedicated SDK unit-test suites are not currently included. | — | P3 | No test directories in the package. | NOT_STARTED |
| SDK-012 | sdk-cli | CLI secure token storage | CLI stores tokens with user-only file perms; never world-readable. | — | P2 | Token file 0600. | NOT_STARTED |
| SDK-013 | sdk-cli | Python/CLI ALTCHA solver | Public booking flows solvable without a browser. | — | P2 | Solver produces accepted challenges. | NOT_STARTED |
| SDK-014 | sdk-cli | SDK pagination support | List helpers expose page/page_size cursors. | — | P3 | Helpers documented. | NOT_STARTED |
| SDK-015 | sdk-cli | SDK custom base URL | Self-hosted deployments can point SDKs at their host. | — | P2 | Base URL configurable. | NOT_STARTED |
| SDK-016 | sdk-cli | SDK webhook event types | Typed event payload helpers for webhook consumers. | — | P3 | Types match the event schema registry. | NOT_STARTED |
| SDK-017 | sdk-cli | SDK rate-limit awareness | Helpers expose remaining budget from X-RateLimit headers. | — | P3 | Documented behavior. | NOT_STARTED |
| SDK-018 | sdk-cli | Package publishing workflow | Documented (not executed) npm/PyPI publishing steps. | — | P3 | RELEASE_NOTES/DEVELOPER_GUIDE describe it. | NOT_STARTED |
| SDK-019 | sdk-cli | CLI output formats | JSON + table outputs for scripting. | — | P3 | --json flag where supported. | NOT_STARTED |
| SDK-020 | sdk-cli | SDK changelog | SDK-facing changelog entries per release. | — | P3 | Changelog reflects SDK changes. | NOT_STARTED |

## 11. Webhooks and events (WH)

| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| WH-001 | webhooks-events | Transactional outbox | OutboxEvent rows published in the same transaction as business writes. | — | P0 | No event lost between DB commit and dispatch. | VERIFIED |
| WH-002 | webhooks-events | Outbox consumer | Celery task processes outbox rows with retry + failure states. | — | P0 | Consumer drains queue; failures retried with backoff. | VERIFIED |
| WH-003 | webhooks-events | Webhook signing v2 | t=…,v1=… HMAC signatures with timestamp replay protection. | — | P0 | Signatures verify with SDK helpers; stale timestamps rejected. | VERIFIED |
| WH-004 | webhooks-events | Delivery retries + DLQ | Fixed exponential backoff (30s→1d) with dead-letter + re-send. | — | P1 | Failed deliveries land in dead state; operator re-send works. | VERIFIED |
| WH-005 | webhooks-events | SSRF-guarded endpoints | Webhook URLs validated at create/update AND at delivery (DNS re-check). | — | P1 | Private-range targets rejected everywhere (4.1). | VERIFIED |
| WH-006 | webhooks-events | Event schema registry | EventSchema rows version webhook payloads. | — | P2 | Schemas served at /dev/event-schemas. | NOT_STARTED |
| WH-007 | webhooks-events | Test/live isolation | Sandbox events separated from live deliveries. | — | P2 | sk_test_ deliveries never hit live endpoints. | NOT_STARTED |
| WH-008 | webhooks-events | Ping event | Dedicated ping event for endpoint verification. | — | P2 | Ping works on endpoint creation. | VERIFIED |
| WH-009 | webhooks-events | Delivery logs | WebhookDelivery history with status/response/attempts. | — | P1 | Logs queryable per webhook. | VERIFIED |
| WH-010 | webhooks-events | Event payload hygiene | Payloads exclude secrets and unnecessary private data. | — | P1 | Payload review: no tokens/passwords/PII beyond need. | VERIFIED |
| WH-011 | webhooks-events | Event permissions | Event subscriptions tied to org/app ownership with scope checks. | — | P1 | Unauthorized cross-organization subscription attempts are rejected. | VERIFIED |
| WH-012 | webhooks-events | Retry policy configurability | RetryPolicy rows define backoff sequences per event class. | — | P3 | Policies loaded by the delivery task. | NOT_STARTED |
| WH-013 | webhooks-events | WebhookEventOutbox for devplatform | Devplatform event fan-out through its own outbox with attempts. | — | P2 | Outbox rows processed and marked delivered. | NOT_STARTED |
| WH-014 | webhooks-events | Inbound webhook signatures | Slack/WhatsApp/Nango/Zoom inbound verification fail closed. | — | P1 | Missing/invalid signature → 401/503 (4.1 Nango fix included). | VERIFIED |
| WH-015 | webhooks-events | Google calendar push verification | Channel token + per-channel rate limit for calendar pushes. | — | P2 | Unverified pushes rejected. | NOT_STARTED |
| WH-016 | webhooks-events | Event replay tooling | Re-send UI/API for failed deliveries (window-limited). | — | P2 | Operator can replay a failed delivery safely. | NOT_STARTED |
| WH-017 | webhooks-events | Notification fan-out on events | Booking events trigger emails/SMS/WhatsApp through templates. | — | P2 | Event → notification pipeline delivers via outbox. | NOT_STARTED |
| WH-018 | webhooks-events | Redis pub/sub live updates | Slot changes published for instant booking-page refresh. | — | P2 | SSE listeners receive slots-changed events. | VERIFIED |
| WH-019 | webhooks-events | Event retention | Delivery + outbox rows pruned per retention policy. | — | P3 | Retention task caps table growth. | NOT_STARTED |
| WH-020 | webhooks-events | Idempotent processing | Consumers tolerate duplicate deliveries (idempotency keys/state checks). | — | P2 | Replayed events do not double-book or double-send. | VERIFIED |

## 12. Workflow automation (WF)

| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| WF-001 | workflow-automation | Booking reminder pipeline | reminder_24h/reminder_1h scheduled per booking via WorkflowRun rows. | — | P1 | Reminders fire from the beat sweep exactly once. | VERIFIED |
| WF-002 | workflow-automation | Follow-up messages | Post-booking followup step with consent checks. | — | P2 | Follow-up queued after completion. | VERIFIED |
| WF-003 | workflow-automation | No-show recovery | Recovery email step after no_show status. | — | P2 | Recovery WorkflowRun created + delivered. | VERIFIED |
| WF-004 | workflow-automation | Event-type step overrides | Per-event-type reminder offsets (<=24h) + remap. | — | P2 | Offsets respected by the sweep. | VERIFIED |
| WF-005 | workflow-automation | WorkflowRun audit trail | Every run recorded with status/sent_at/detail. | — | P1 | Runs inspectable in admin + API. | VERIFIED |
| WF-006 | workflow-automation | Channel routing | email | sms | whatsapp channels selected per step config. | — | P2 | Channels honor provider configuration; unconfigured → skipped_not_configured (never fake success). | VERIFIED |
| WF-007 | workflow-automation | SMS quota gating hooks | sms_allow_send gating hook remains wired to the current entitlement profile. | — | P3 | Gate function documented; calls remain. | VERIFIED |
| WF-008 | workflow-automation | Honest enqueue semantics | _send_email reports queued, not delivered; WorkflowRun.sent reflects dispatch. | — | P2 | Status semantics documented in code + docs. | VERIFIED |
| WF-009 | workflow-automation | Custom trigger framework (planned) | User-defined triggers beyond the 4 fixed steps — designed against the outbox + WorkflowRun model. | WH-001 | P3 | Design doc; implementation follows the outbox pattern. | NOT_STARTED |
| WF-010 | workflow-automation | Visual workflow editor (planned) | React-Flow-style editor persisting to a real backend execution engine (not decorative). | WF-009 | P3 | Persisted workflows execute with history; no dead editor. | NOT_STARTED |
| WF-011 | workflow-automation | Waitlist promotion automation | waitlist_sweep promotes entries with signed offers + claim UI. | — | P1 | Promotion emails carry offer tokens; claims book atomically. | VERIFIED |
| WF-012 | workflow-automation | Hold expiry automation | hold_expiry_sweep cancels expired holds and makes the associated slots available. | — | P1 | Expired holds cannot be confirmed afterwards. | VERIFIED |
| WF-013 | workflow-automation | Series expansion | RRULE expansion with bounded iteration (1000 occurrences). | — | P2 | Infinite RRULEs terminate. | VERIFIED |
| WF-014 | workflow-automation | Poll consensus booking | Poll sweep books winners via engine with degraded fallback. | — | P2 | Consensus creates real bookings. | VERIFIED |
| WF-015 | workflow-automation | Scheduled reports | croniter-parsed cron schedules generate real CSV/JSON reports. | — | P2 | One-shots complete; recurring schedules fire. | VERIFIED |
| WF-016 | workflow-automation | Anomaly scan | ApiKeyAnomaly detection (volume spikes, unusual geo, error rates). | — | P2 | Scan creates real anomalies from UsageHour data. | VERIFIED |
| WF-017 | workflow-automation | Workflow failure handling | Failed steps recorded; retries bounded; no silent swallowing. | — | P2 | Failures visible in WorkflowRun.detail. | VERIFIED |
| WF-018 | workflow-automation | Workflow permissions | Workflow config mutations require bookings.manage_all or operator scopes. | — | P3 | Members cannot alter org-wide reminders. | NOT_STARTED |
| WF-019 | workflow-automation | Execution tracing | Steps carry tool/step metadata for debugging (steps JSON). | — | P3 | Traces inspectable per run. | NOT_STARTED |
| WF-020 | workflow-automation | Kill-switch integration | Workers respect surface switches + master kill (no-op when closed). | — | P1 | Closed workers no-op; emergency-unlock isolates kill.all. | VERIFIED |

## 13. Business management (BIZ)

| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| BIZ-001 | business-management | Business registration + profile | Org creation with profile, category, description, contact, timezone, currency. | — | P0 | Onboarding wizard creates a complete org. | VERIFIED |
| BIZ-002 | business-management | Business hours + availability | Per-user AvailabilitySchedule/Rule/Override with org defaults. | — | P0 | Slot generation honors rules/overrides. | VERIFIED |
| BIZ-003 | business-management | Holidays / out-of-office | BlockedDate full-day and range blocks feed the engine. | — | P1 | Blocked days produce no slots. | VERIFIED |
| BIZ-004 | business-management | Team scheduling | Teams with round-robin config + fairness preview. | — | P1 | Round-robin distributes per weights/window. | VERIFIED |
| BIZ-005 | business-management | Resource management | Resources with per-slot capacity + availability rules. | — | P1 | Resource conflicts constrained at DB level. | VERIFIED |
| BIZ-006 | business-management | Event type catalog | Durations, buffers, capacity, modes (single/round_robin/collective), visibility. | — | P0 | Booking flows respect every event-type setting. | VERIFIED |
| BIZ-007 | business-management | Custom booking questions | Question validation (types, options, dependencies) shared with the engine. | — | P1 | Answers validated server-side on every booking. | VERIFIED |
| BIZ-008 | business-management | Cancellation policies | Policy fields on event types enforced in cancel flows. | — | P2 | Policies surfaced to customers + enforced. | VERIFIED |
| BIZ-009 | business-management | Booking approval flow | requires_approval bookings land pending_approval with approve/reject. | — | P1 | Approval lifecycle audited. | VERIFIED |
| BIZ-010 | business-management | Group bookings + seats | Collective events with BookingParticipant seat management. | — | P1 | Seat add/remove adjusts capacity correctly. | VERIFIED |
| BIZ-011 | business-management | Multi-service booking | Multi-slot/multi-service holds + bookings via the engine. | — | P2 | Engine books multi-slot sequences atomically. | VERIFIED |
| BIZ-012 | business-management | Waitlist | Flag-gated waitlist with promotions + signed claim offers. | — | P1 | Join → promote → claim produces a booking. | VERIFIED |
| BIZ-013 | business-management | Customer directory (aggregated) | Customer views aggregated from bookings (email, counts, no-shows). | — | P1 | Directory reflects real booking data. | VERIFIED |
| BIZ-014 | business-management | Customer privacy requests | GDPR export + erasure flows per user. | — | P2 | Erasure anonymizes while preserving aggregates. | NOT_STARTED |
| BIZ-015 | business-management | Business audit + export | Org audit log with CSV/JSON export; org data export bundle. | — | P2 | Exports contain only the requesting org's data. | VERIFIED |
| BIZ-016 | business-management | Booking notes + history | BookingEvent history and notes endpoint for authorized hosts. | — | P2 | Event history is queryable through the authorized application paths; correction is recorded as a subsequent event. | VERIFIED |
| BIZ-017 | business-management | Reschedule + cancel via engine | Lifecycle mutations proxied to the engine for slot re-validation. | — | P1 | Reschedules keep exclusion-constraint safety. | VERIFIED |
| BIZ-018 | business-management | Recurring bookings | BookingSeries RRULE with bounded expansion + conflict checks. | — | P2 | Series bookings respect availability + constraints. | NOT_STARTED |
| BIZ-019 | business-management | Public booking pages | Org/user/team pages + embeddable widget with live SSE slots. | — | P0 | Public flows work end-to-end with ALTCHA. | VERIFIED |
| BIZ-020 | business-management | Routing forms | RoutingForm qualification routes to event types. | — | P3 | Submit routes to the configured target. | VERIFIED |

## 14. Scheduling and bookings (SCHED)

| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| SCHED-001 | scheduling-bookings | Slot generation engine | FastAPI availability + slot generation honoring rules/overrides/blocked dates/buffers. | — | P0 | Slots match every constraint; DST-safe. | VERIFIED |
| SCHED-002 | scheduling-bookings | Hold → confirm flow | 2-phase hold with TTL + re-validation at confirm; writes real time_range. | — | P0 | Confirm validates the hold against the payload. | VERIFIED |
| SCHED-003 | scheduling-bookings | Concurrency defense-in-depth | DB exclusion constraint + Redis locks + in-lock re-check + 409 mapping. | — | P0 | Parallel creates cannot double-book. | VERIFIED |
| SCHED-004 | scheduling-bookings | Idempotency per event type | Idempotency keys scoped per event type with race-safe rollback. | — | P1 | Duplicate submits return the original booking. | VERIFIED |
| SCHED-005 | scheduling-bookings | DST + timezone correctness | ZoneInfo-aware conversions; attendee timezone honored everywhere. | — | P1 | DST transitions produce correct slots. | VERIFIED |
| SCHED-006 | scheduling-bookings | Round-robin assignment | Fairness-aware host assignment with weights + window caps. | — | P2 | Distribution matches the configured weights. | VERIFIED |
| SCHED-007 | scheduling-bookings | No-show scoring | Rule-based explainable score with org-scoped history. | — | P2 | Score reasons shown; history scoped per org (4.1). | VERIFIED |
| SCHED-008 | scheduling-bookings | SSE live availability | Stream endpoint capped per IP with pub/sub invalidation. | — | P2 | Open pages update on slot changes. | VERIFIED |
| SCHED-009 | scheduling-bookings | Read-replica slot reads | Optional REPLICA_DSN used for slot listing reads only. | — | P3 | Writes always hit primary. | NOT_STARTED |
| SCHED-010 | scheduling-bookings | Solver (CSP) scheduling | schedule-multi + recommendations with authorization + 31-day clamp. | — | P2 | Solver output respects all constraints. | VERIFIED |
| SCHED-011 | scheduling-bookings | Private event types | visibility=private requires auth; hidden excluded from public lists. | — | P1 | Auth checks enforced on slots/bookings for private types. | VERIFIED |
| SCHED-012 | scheduling-bookings | Slot window clamps | Slot windows clamp to 62 days; solver to 31 days. | — | P2 | Over-range requests rejected/clamped. | VERIFIED |
| SCHED-013 | scheduling-bookings | Waitlist claim offers | Signed offer tokens (entry+slot+expiry) + atomic conditional claim. | — | P1 | Expired/foreign offers rejected; claim books once. | VERIFIED |
| SCHED-014 | scheduling-bookings | WhatsApp waitlist claims | WhatsApp claim button verifies offer + phone binding, books via engine. | — | P2 | Claim from the joining phone succeeds; others rejected (4.1). | VERIFIED |
| SCHED-015 | scheduling-bookings | Guest booking management | HMAC management tokens for guest reschedule/cancel/view. | — | P1 | Token-scoped access only. | VERIFIED |
| SCHED-016 | scheduling-bookings | Calendar feed + sync | Per-user ICS feed + Google/Outlook/CalDAV two-way sync. | — | P2 | Feed token rotatable (4.1); sync mirrors bookings. | NOT_STARTED |
| SCHED-017 | scheduling-bookings | External busy blocks | Connected calendars feed busy computation. | — | P2 | External events block slots per check_conflicts. | VERIFIED |
| SCHED-018 | scheduling-bookings | Booking limits | Minimum notice + maximum advance + per-day limits enforced. | — | P2 | Out-of-policy slots hidden/rejected. | VERIFIED |
| SCHED-019 | scheduling-bookings | Buffer periods | Before/after buffers respected in slot math. | — | P2 | Buffers appear in engine availability output. | VERIFIED |
| SCHED-020 | scheduling-bookings | Rate-limited public writes | Public booking endpoints rate-limited per IP with ALTCHA. | — | P1 | 429s under abuse; limits documented. | VERIFIED |

## 15. Customer experience (CX)

| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| CX-001 | customer-experience | Customer accounts | Registration/login/verification/recovery with the shared auth stack. | — | P0 | Full auth lifecycle works with rate limits. | VERIFIED |
| CX-002 | customer-experience | Profile + preferences | Profile, timezone, language, notification preferences. | — | P1 | Preferences persist and affect rendering. | VERIFIED |
| CX-003 | customer-experience | Business discovery | Public directory + search (business/category/location). | — | P2 | Directory serves real public orgs only. | NOT_STARTED |
| CX-004 | customer-experience | Booking flow (guest) | Two-phase hold → booking with ALTCHA + idempotency. | — | P0 | Guest booking completes without an account. | VERIFIED |
| CX-005 | customer-experience | Booking confirmation page | Confirmation with ICS + management link. | — | P1 | Confirmation assets all real. | VERIFIED |
| CX-006 | customer-experience | Manage booking (guest) | View/reschedule/cancel via signed management token. | — | P1 | Token-scoped actions work. | VERIFIED |
| CX-007 | customer-experience | Reschedule UX | Reschedule picker honoring availability + policies. | — | P1 | Reschedule keeps constraints. | VERIFIED |
| CX-008 | customer-experience | Waitlist join UX | Waitlist page with position feedback + claim flow. | — | P2 | Claim UI books the offered slot. | VERIFIED |
| CX-009 | customer-experience | Booking history (customers) | Customer-side upcoming/past bookings across businesses. | — | P2 | History reflects real bookings. | NOT_STARTED |
| CX-010 | customer-experience | Favorites + recent | Saved businesses/staff and recently viewed (where implemented). | — | P3 | Feature parity with directive §12.4 as built. | NOT_STARTED |
| CX-011 | customer-experience | Reviews & ratings (planned) | Customer reviews for businesses/services with moderation. | BIZ-013 | P3 | Design + schema plan; not yet implemented (honest gap). | NOT_STARTED |
| CX-012 | customer-experience | Loyalty & referrals (planned) | Referral tracking + loyalty records distinct from a2050 escrow units. | FIN-010 | P3 | Design doc; not yet implemented (honest gap). | NOT_STARTED |
| CX-013 | customer-experience | Customer messaging (planned) | Two-way customer↔business conversations beyond transactional email. | COMMS-001 | P3 | Design doc; not yet implemented (honest gap). | NOT_STARTED |
| CX-014 | customer-experience | Calendar sync for customers | ICS download + subscribe links. | — | P2 | ICS correct across timezones. | VERIFIED |
| CX-015 | customer-experience | Reminders for customers | Email/SMS reminders with quiet-hours + preferences. | — | P1 | Reminders honor prefs; unconfigured providers skip honestly. | VERIFIED |
| CX-016 | customer-experience | Cancellation notices | Cancel/reschedule notices with reason. | — | P2 | Notices dispatched via outbox. | VERIFIED |
| CX-017 | customer-experience | Business announcements (planned) | Broadcast announcements to opted-in customers. | COMMS-002 | P3 | Announcement pipeline documented; provider-config dependent. | NOT_STARTED |
| CX-018 | customer-experience | Accessibility pass | Keyboard navigation, labels, contrast on customer flows. | — | P2 | WCAG-minded audit documented. | NOT_STARTED |
| CX-019 | customer-experience | Mobile usability | Booking flow responsive on small screens. | — | P2 | Layout verified at common breakpoints. | NOT_STARTED |
| CX-020 | customer-experience | Data export for customers | me/export provides the customer's data. | — | P2 | Export includes bookings + profile. | VERIFIED |

## 16. Staff management (STAFF)

| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| STAFF-001 | staff-management | Staff app data model | Shift, LeaveRequest, StaffTask, HandoverNote models org-scoped with constraints and indexes. | — | P1 | apps.staff migration 0001 created; constraints enforced. | VERIFIED |
| STAFF-002 | staff-management | Leave approval → availability | Approved leave writes BlockedDate rows (org-tz full days); cancel/reject removes exactly those rows. | STAFF-001 | P0 | Approved leave blocks slots in the engine; cancellation unblocks. | VERIFIED |
| STAFF-003 | staff-management | Staff API: shifts | GET/POST /staff/<org>/shifts + DELETE with staff.manage / own-shift rules. | STAFF-001 | P1 | Members see own; managers org-wide; mutations audited. | VERIFIED |
| STAFF-004 | staff-management | Staff API: leave | GET/POST leave + approve/reject/cancel actions with overlap guard. | STAFF-001 | P1 | Overlap 409; decisions audited; only pending approvable. | VERIFIED |
| STAFF-005 | staff-management | Staff API: tasks | GET/POST tasks + PATCH (assignee: status only; managers: all fields). | STAFF-001 | P1 | Assignee cannot edit title/assignee; managers can. | VERIFIED |
| STAFF-006 | staff-management | Staff API: handover notes | Append-only notes per org with optional shift link. | STAFF-001 | P2 | No edit/delete paths; notes listed newest first. | VERIFIED |
| STAFF-007 | staff-management | RBAC permissions staff.view/manage | Matrix + team_manager defaults + custom-role support. | STAFF-002 | P1 | Members lack org-wide access; managers have it. | VERIFIED |
| STAFF-008 | staff-management | Anti-enumeration org guard | staff endpoints 404 non-members, never 403. | STAFF-003 | P1 | Foreign org access returns 404. | VERIFIED |
| STAFF-009 | staff-management | Staff workspace frontend | /dashboard/staff with Shifts/Leave/Tasks/Handover tabs, KPIs computed from lists. | STAFF-003 | P1 | Page loads with loading/empty/error states; all actions call real APIs. | VERIFIED |
| STAFF-010 | staff-management | Staff i18n (en + zh-hans) | Feature strings registered via auto-discovery; nav key localized. | STAFF-009 | P2 | UI renders localized; en fallbacks elsewhere. | VERIFIED |
| STAFF-011 | staff-management | Staff audit trail | shift/leave/task/note mutations audited with actor + org. | STAFF-003 | P2 | AuditLog rows visible in org audit. | VERIFIED |
| STAFF-012 | staff-management | Shift scheduling UI | Shift create form with member picker from real org membership. | STAFF-009 | P2 | Member list sourced from /orgs/<slug>/members. | VERIFIED |
| STAFF-013 | staff-management | Leave requests by members | Members request leave for themselves; managers decide. | STAFF-004 | P1 | Member-created requests appear for managers. | VERIFIED |
| STAFF-014 | staff-management | Task assignment workflow | Managers assign; assignees progress todo → in_progress → done. | STAFF-005 | P2 | Status transitions persisted + completed_at set. | VERIFIED |
| STAFF-015 | staff-management | Booking-linked tasks | Tasks may reference a booking (prep/follow-up). | STAFF-005 | P3 | booking_id validated against org bookings. | VERIFIED |
| STAFF-016 | staff-management | Staff directory privacy | Members cannot see others' leave reasons/tasks; managers can. | STAFF-007 | P2 | Scoped queries verified per role. | VERIFIED |
| STAFF-017 | staff-management | Django admin registration | Shift/Leave/Task/Note registered for back-office inspection. | STAFF-001 | P3 | Admin lists render with search/filters. | VERIFIED |
| STAFF-018 | staff-management | Personal calendar integration | Staff see assigned bookings in /dashboard/calendar (host-based). | — | P2 | Calendar shows the member's own bookings. | VERIFIED |
| STAFF-019 | staff-management | Shift handover for teams | Handover notes link to shifts for context. | STAFF-006 | P3 | shift_id validated; note shows shift context. | VERIFIED |
| STAFF-020 | staff-management | Leave → calendar surface | Approved leave visible as blocked time in availability editor. | STAFF-002 | P3 | BlockedDate rows appear in the availability UI. | NOT_STARTED |

## 17. Business communication (COMMS)

| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| COMMS-001 | business-communication | Transactional email pipeline | Outbox-driven email with templates per locale + provider fallbacks (smtp/resend/sendgrid). | — | P0 | Emails queue and deliver; failures retried. | VERIFIED |
| COMMS-002 | business-communication | HTML context escaping | body_html renders escaped context values. | — | P1 | Malicious org names cannot inject markup (4.1). | VERIFIED |
| COMMS-003 | business-communication | Notification center | In-app notifications with read/read-all + type filters. | — | P1 | Real notification rows; unread counts honest. | VERIFIED |
| COMMS-004 | business-communication | Notification templates | NotificationTemplate rows override built-ins per key/locale. | — | P2 | Overrides render for matching key/locale. | VERIFIED |
| COMMS-005 | business-communication | Email provider integrations | Resend/SendGrid/SMTP via runtime config; no fabricated success. | — | P1 | Unconfigured provider → skipped status, never fake delivery. | VERIFIED |
| COMMS-006 | business-communication | SMS provider integrations | Twilio/Africa's Talking/Termii with usage tracking. | — | P2 | SmsUsage rows real; unconfigured → skipped_not_configured. | VERIFIED |
| COMMS-007 | business-communication | WhatsApp integration | WhatsApp Cloud API with signature-verified inbound + session state machine. | — | P2 | Unsigned webhooks rejected (503 without secret). | VERIFIED |
| COMMS-008 | business-communication | Novu integration | Novu fan-out when configured; graceful outbox fallback. | — | P3 | Disabled status honest when unconfigured. | VERIFIED |
| COMMS-009 | business-communication | Slack integration | OAuth + signed inbound events + channel posting. | — | P2 | Slack signing secret enforced; messages post to configured channel. | VERIFIED |
| COMMS-010 | business-communication | Nango connector hub | Connection lifecycle with fail-closed webhook signatures. | — | P2 | 4.1 fail-closed behavior; connections revoked only on verified deletion. | VERIFIED |
| COMMS-011 | business-communication | In-app team messaging (planned) | Internal team chat beyond handover notes. | STAFF-006 | P3 | Design doc; not yet implemented (honest gap). | NOT_STARTED |
| COMMS-012 | business-communication | Scheduled messages (planned) | Queued messages sent at a future time via outbox. | COMMS-001 | P3 | Design doc; scheduling through the outbox pattern. | NOT_STARTED |
| COMMS-013 | business-communication | Message templates management | Org-editable templates with preview. | — | P3 | Template CRUD where exposed. | NOT_STARTED |
| COMMS-014 | business-communication | Delivery status tracking | Outbox/Notification status reflects real provider results. | — | P1 | No fake delivered states (audited in REVIEW). | VERIFIED |
| COMMS-015 | business-communication | Communication preferences | Per-user notification preferences honored across channels. | — | P2 | Preferences gate sends. | NOT_STARTED |
| COMMS-016 | business-communication | Automated follow-ups | Consent-gated follow-up emails post-booking. | — | P2 | Follow-ups only with consent. | NOT_STARTED |
| COMMS-017 | business-communication | Communication audit | Emails/messages traceable via outbox + WorkflowRun rows. | — | P2 | Audit shows send attempts/results. | VERIFIED |
| COMMS-018 | business-communication | Attachment support (planned) | Customer↔business attachments in conversations. | COMMS-011 | P3 | Design doc; storage via the file pipeline. | NOT_STARTED |
| COMMS-019 | business-communication | Quiet hours engine | Per-org quiet hours gate notifications. | — | P3 | Quiet hours respected by connectors (MCP quiet_hours). | NOT_STARTED |
| COMMS-020 | business-communication | Broadcast announcements (planned) | Announcement broadcasts to customer segments. | CX-017 | P3 | Design doc; segment definitions pending CX work. | NOT_STARTED |

## 18. Financial management (FIN)

| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| FIN-001 | financial-management | Financial and payment-processing scope | Current API surface omits billing endpoints; usage counters remain available for operational reporting. | — | P0 | No /billing|/payments|/coupons routes or spec entries. | VERIFIED |
| FIN-002 | financial-management | PaymentRecord data model | Records for external payment references without claiming platform processing. | — | P2 | Records distinguish internal records vs verified external transactions. | NOT_STARTED |
| FIN-003 | financial-management | Paystack integration (removed path) | Payment provider fields retained but checkout disabled by entitlement. | — | P3 | payments_enabled False; no checkout surface. | VERIFIED |
| FIN-004 | financial-management | Invoice/receipt generation (planned) | Invoice/receipt records businesses can issue for their own services. | FIN-002 | P3 | Design doc; generator would use report pipeline. | NOT_STARTED |
| FIN-005 | financial-management | Revenue records (planned) | Revenue entries derived from recorded payments, clearly labeled as records. | FIN-002 | P3 | Reports separate estimates from verified transactions. | NOT_STARTED |
| FIN-006 | financial-management | Refund records (planned) | Refund references against external processors. | FIN-002 | P3 | Design doc; no raw card data ever. | NOT_STARTED |
| FIN-007 | financial-management | Financial export (planned) | CSV exports of financial records for accounting. | FIN-004 | P3 | Export via report pipeline. | NOT_STARTED |
| FIN-008 | financial-management | Expense records (planned) | Expense entries for business bookkeeping. | FIN-002 | P3 | Design doc. | NOT_STARTED |
| FIN-009 | financial-management | Reconciliation report (planned) | Compare recorded vs external transaction references. | FIN-004 | P3 | Design doc. | NOT_STARTED |
| FIN-010 | financial-management | Loyalty points ledger (planned) | Customer loyalty distinct from a2050 internal escrow units. | CX-016 | P3 | Design doc with explicit non-currency disclosure. | NOT_STARTED |
| FIN-011 | financial-management | Marketplace payout transparency | PayoutEntry derives from installs x operator-configured rate (default 0). | — | P2 | Payout math documented; no fake revenue. | VERIFIED |
| FIN-012 | financial-management | No fake payment gateway | Never simulate payment success; external PSPs only, clearly labeled. | — | P0 | No simulated success paths in code. | VERIFIED |
| FIN-013 | financial-management | Currency handling | Org currency fields used consistently in records/UI. | — | P3 | Currency rendered from org settings. | NOT_STARTED |
| FIN-014 | financial-management | Financial audit | Payment/financial record mutations audited. | FIN-002 | P3 | Audit rows for record changes. | NOT_STARTED |
| FIN-015 | financial-management | Tax handling (planned) | Tax fields on invoices for businesses to manage their own compliance. | FIN-004 | P3 | Design doc. | NOT_STARTED |
| FIN-016 | financial-management | Outstanding balances view (planned) | Per-customer outstanding balance derived from records. | FIN-002 | P3 | Design doc. | NOT_STARTED |
| FIN-017 | financial-management | Reports separation | Analytics clearly separate booking metrics from financial truth. | — | P2 | Reports label financial rows as records, not verified transactions. | VERIFIED |
| FIN-018 | financial-management | External PSP guidance | Docs explain how businesses integrate their own PSPs. | — | P3 | BUSINESS_GUIDE section. | NOT_STARTED |
| FIN-019 | financial-management | Donation/sponsorship surfaces | Optional support links without gating features. | — | P3 | No feature requires payment. | NOT_STARTED |
| FIN-020 | financial-management | Financial API scope separation | read:payments scopes removed from the active scope matrix until FIN ships. | API-003 | P3 | Scope list matches reality. | NOT_STARTED |

## 19. AI infrastructure (AI)

| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| AI-001 | ai-infrastructure | Aether X assistant | Role-aware chat (developer/business/customer/staff/admin) with permission-checked tools. | — | P2 | Chat sessions persist; tools authorize against caller scopes. | VERIFIED |
| AI-002 | ai-infrastructure | Provider abstraction | OpenAI-compatible provider incl. offline mock for dev. | — | P2 | Mock provider documented; no key required offline. | VERIFIED |
| AI-003 | ai-infrastructure | Tool-use confirmation | Destructive/financial/security actions require explicit confirmation cards. | — | P1 | Confirmation flow blocks unconfirmed execution. | VERIFIED |
| AI-004 | ai-infrastructure | Autonomous rules | AetherAutonomousRule/Action with undo payloads + audit. | — | P3 | Actions audited and undoable. | VERIFIED |
| AI-005 | ai-infrastructure | Control-plane AI console | Operator AI threads with proposed-action approval (password+TOTP). | — | P2 | Approvals demand re-auth; actions audited. | VERIFIED |
| AI-006 | ai-infrastructure | MCP server | JSON-RPC MCP endpoint with connector tokens, kill switch, quiet hours, caps. | — | P2 | Connector lifecycle enforced; audit trail present. | VERIFIED |
| AI-007 | ai-infrastructure | Natural-language slot search | nlslots parses NL to slot queries for find_slots. | — | P3 | Parsing documented + rate-limited. | NOT_STARTED |
| AI-008 | ai-infrastructure | AI data privacy | No private customer data leaves the deployment without configuration. | — | P1 | Provider calls gated by config; documentation states the stance. | VERIFIED |
| AI-009 | ai-infrastructure | Booking summaries | Business AI summarizes booking activity from persisted booking data. | — | P3 | Summaries are derived from authorized queries. | NOT_STARTED |
| AI-010 | ai-infrastructure | Feedback summaries (planned) | Summarize reviews/feedback once CX reviews ship. | CX-015 | P3 | Blocked on reviews implementation. | NOT_STARTED |
| AI-011 | ai-infrastructure | Developer AI docs helper | API/webhook explanations grounded in the served OpenAPI spec. | — | P3 | Responses cite real endpoints. | NOT_STARTED |
| AI-012 | ai-infrastructure | Staff AI summaries (planned) | Schedule/handover summaries for staff. | STAFF-009 | P3 | Design doc. | NOT_STARTED |
| AI-013 | ai-infrastructure | Admin AI health summaries | Infrastructure/security event summaries from real metrics. | — | P3 | Tool outputs from health/status data. | NOT_STARTED |
| AI-014 | ai-infrastructure | Alternative-slot suggestions | Customer AI proposes available alternatives from the engine. | — | P3 | Suggestions come from slot queries. | NOT_STARTED |
| AI-015 | ai-infrastructure | Agent trust scoring (a2050) | AgentIdentity trust tiers from a real event ledger. | — | P3 | Trust events recompute scores deterministically. | VERIFIED |
| AI-016 | ai-infrastructure | Agent wallets (internal units) | Escrow micro-units with owner-gated topups; explicitly not currency. | — | P3 | Docs + API responses disclose the internal-unit semantics. | VERIFIED |
| AI-017 | ai-infrastructure | Commit-reveal lotteries | Fail-closed seed reveal with published proof. | — | P3 | Proof verification path documented. | VERIFIED |
| AI-018 | ai-infrastructure | Attention budgets | Per-protected-human meeting limits. | — | P3 | Budgets enforced in agent booking paths. | VERIFIED |
| AI-019 | ai-infrastructure | AI audit trail | All AI tool calls recorded (McpActionLog / chat messages). | — | P2 | Tool traces inspectable. | VERIFIED |
| AI-020 | ai-infrastructure | AI rate limits | Chat/MCP endpoints rate-limited per user/connector. | — | P2 | 429s documented. | VERIFIED |

## 20. Marketplace (MKT)

| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| MKT-001 | marketplace | Public app directory | Marketplace directory listing approved apps with categories. | — | P2 | Directory serves real approved apps. | VERIFIED |
| MKT-002 | marketplace | App review workflow | Operator approve/reject with notes + reviewer tracking. | — | P2 | Review actions audited. | VERIFIED |
| MKT-003 | marketplace | One-click OAuth install | Install flow with consent + scopes. | — | P2 | Install creates MarketplaceInstall rows. | VERIFIED |
| MKT-004 | marketplace | Uninstall + data deletion | Uninstall with documented data-deletion contract. | — | P2 | Both lifecycle events recorded. | VERIFIED |
| MKT-005 | marketplace | Developer profiles in directory | DeveloperProfile displayed with apps. | — | P3 | Profile data real. | VERIFIED |
| MKT-006 | marketplace | Ratings/reviews for listings (planned) | Customer reviews of marketplace apps with moderation. | MKT-001 | P3 | Design doc; moderation via control plane. | NOT_STARTED |
| MKT-007 | marketplace | Version compatibility | Apps declare API version compatibility. | — | P3 | Compatibility honored in install flow. | NOT_STARTED |
| MKT-008 | marketplace | Security review checklist | Operator checklist before approval (redirect URIs, scopes, data deletion). | — | P2 | Checklist documented for operators. | VERIFIED |
| MKT-009 | marketplace | Install analytics | Installs/uninstalls/active orgs per app per day. | — | P3 | AppUsageDaily real. | VERIFIED |
| MKT-010 | marketplace | Payout bookkeeping | PayoutEntry ledger from install counts x configured rate. | — | P3 | Math transparent; default rate 0. | VERIFIED |
| MKT-011 | marketplace | Listing moderation queue | Control surface lists pending apps for review. | — | P2 | Operators act from the console. | VERIFIED |
| MKT-012 | marketplace | Marketplace abuse monitoring | ApiKeyAnomaly + operator review for abusive apps. | — | P2 | Anomalies surfaced to operators. | VERIFIED |
| MKT-013 | marketplace | Templates & integrations publishing (planned) | Automation templates and API connectors as publishable artifacts. | WF-010 | P3 | Design doc; depends on custom workflow framework. | NOT_STARTED |
| MKT-014 | marketplace | Listing update notifications | Installed apps notified of updates/breaking changes. | — | P3 | Changelog events dispatched to installers. | NOT_STARTED |
| MKT-015 | marketplace | Compatibility matrix docs | Documented app-platform version support. | — | P3 | DEVELOPER_GUIDE section. | NOT_STARTED |
| MKT-016 | marketplace | Uninstall data retention | Data deleted or anonymized per contract within documented window. | — | P2 | data_deleted_at tracked. | VERIFIED |
| MKT-017 | marketplace | Directory search + filters | Search apps by name/category. | — | P3 | Filters functional. | NOT_STARTED |
| MKT-018 | marketplace | Featured listings (planned) | Operator-curated featured section (no paid placement). | MKT-001 | P3 | Curated field; no payment involvement. | NOT_STARTED |
| MKT-019 | marketplace | App health badges | Uptime samples drive health badges. | — | P3 | Badges reflect UptimeSample data. | NOT_STARTED |
| MKT-020 | marketplace | Marketplace legal pages | Developer terms rendered from LegalPage rows. | — | P3 | legal_content command seeds rows. | NOT_STARTED |

## 21. Administrator control center (CTL)

| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| CTL-001 | admin-control-center | Separate control plane | Console on its own host/URLConf with typ=ctl tokens only. | — | P0 | Public token types are rejected by control-plane authentication; IP allowlist middleware is active. | VERIFIED |
| CTL-002 | admin-control-center | Mandatory operator TOTP | Login = password + confirmed TOTP with uniform failure timing. | — | P0 | Non-2FA platform admins cannot log in. | VERIFIED |
| CTL-003 | admin-control-center | Operator roles + scopes | superadmin/operator roles + 9 admin specializations mapped to endpoint scopes. | — | P1 | Scope checks 403 outside the role's map. | VERIFIED |
| CTL-004 | admin-control-center | Global overview metrics | Real counts (users/orgs/bookings/api calls/security events) from queries. | — | P1 | No hardcoded KPIs; charts query real aggregates. | VERIFIED |
| CTL-005 | admin-control-center | User administration | Search/suspend/restore/revoke sessions/bulk ops (200 cap) with per-user audit. | — | P1 | Bulk actions audited per user. | VERIFIED |
| CTL-006 | admin-control-center | Business administration | Search/verify/suspend orgs; deletion gated orgs.delete. | — | P1 | Org lifecycle actions audited. | VERIFIED |
| CTL-007 | admin-control-center | Developer administration | Search devs/apps; inspect config; suspend malicious apps; revoke keys. | — | P1 | App suspension kills tokens. | VERIFIED |
| CTL-008 | admin-control-center | Security center | Failed logins, suspicious logins, credential alerts, audit inspection. | — | P1 | Security events queryable from AuditLog + attempts. | VERIFIED |
| CTL-009 | admin-control-center | Infrastructure administration | DB/Redis/worker/engine health + failed-job inspection + safe retries. | — | P2 | Health probes reflect real service state. | VERIFIED |
| CTL-010 | admin-control-center | AI action approvals | Dangerous AI proposals require password+TOTP re-auth. | — | P2 | Approvals audited with decided_by. | VERIFIED |
| CTL-011 | admin-control-center | Audit export | Audit CSV/JSON export with row caps. | — | P2 | Exports capped and scoped. | VERIFIED |
| CTL-012 | admin-control-center | Operators management page | Create/edit operator roles; changes revoke live sessions. | — | P2 | Role changes audited + sessions killed. | VERIFIED |
| CTL-013 | admin-control-center | Saved reports | ControlSavedReport with cron + generated CSV/JSON downloads. | — | P3 | Reports execute against the configured reporting data source. | VERIFIED |
| CTL-014 | admin-control-center | Env dashboard | /ctl/env surface with masked secrets + per-provider test connection. | — | P2 | Secrets masked (last 4); writes audited. | VERIFIED |
| CTL-015 | admin-control-center | Kill switches | Master + 10 surface switches with instant propagation + isolated unlock. | — | P1 | Switches propagate via pub/sub without restart. | VERIFIED |
| CTL-016 | admin-control-center | Dormant boot | Fresh installs boot inert; only console reachable until activation. | — | P1 | Setup token flow activates the system. | VERIFIED |
| CTL-017 | admin-control-center | Console CSP/no-store | Console served with no-store + CSP (4.1) and noindex. | — | P2 | Headers present on console responses. | VERIFIED |
| CTL-018 | admin-control-center | Restricted discovery and indexing | noindex headers and restricted Nginx exposure for /ctl. | — | P2 | Indexing headers and configured access restrictions are present. | VERIFIED |
| CTL-019 | admin-control-center | Session length caps | CONTROL_SESSION_MAX_HOURS absolute cap enforced. | — | P2 | Sessions expire at the cap. | VERIFIED |
| CTL-020 | admin-control-center | Emergency unlock isolation | Isolated recovery path with rate limit + loopback logic via shared client_ip. | — | P2 | 4.1 hardening: spoofable XFF no longer satisfies gates. | VERIFIED |

## 22. Security (SEC)

| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| SEC-001 | security | Production boot guard | Refuse DEBUG=0 boots with default secrets or wildcard hosts. | — | P0 | RuntimeError raised; documented in DEPLOYMENT. | VERIFIED |
| SEC-002 | security | DEBUG default off | DEBUG defaults to 0; development flows set it explicitly. | — | P0 | Production settings reject unsafe default configuration (historical 4.1 review). | VERIFIED |
| SEC-003 | security | Debug-boot warning | DEBUG=1 with development defaults emits an explicit log warning. | SEC-002 | P1 | Warning is recorded in application logs (historical 4.1 review). | VERIFIED |
| SEC-004 | security | Argon2 password hashing | Argon2id first hasher; PBKDF2 fallbacks for legacy. | — | P0 | Hasher order in settings; new hashes are argon2. | VERIFIED |
| SEC-005 | security | Password policy everywhere | AUTH_PASSWORD_VALIDATORS + policy on API/console/commands. | — | P1 | Weak passwords rejected on all set-paths (4.1). | VERIFIED |
| SEC-006 | security | Rate limit coverage sweep | All auth-sensitive endpoints throttled (verify/reset/refresh/social/invites/ctl setup). | — | P1 | Every listed endpoint carries rate= (4.1). | VERIFIED |
| SEC-007 | security | Admin login throttling | Django admin login protected at the edge (nginx) / documented axes option. | — | P2 | Edge limit active; axes noted as an option. | VERIFIED |
| SEC-008 | security | Session-bound JWTs | sid claims verified per request against UserSession. | — | P0 | Revocation kills tokens immediately. | VERIFIED |
| SEC-009 | security | Impersonation binding | Impersonate tokens bound to admin session; silent-refresh escape closed. | — | P1 | 4.1 behavior verified. | VERIFIED |
| SEC-010 | security | Proxy-aware client IP | Shared client_ip (X-Real-IP/last XFF) used by rate limits, audit, allowlists, control plane. | — | P1 | devplatform + envcontrol use the shared helper (4.1). | VERIFIED |
| SEC-011 | security | SSRF guard library | validate_outbound_url blocks private/loopback/link-local/metadata targets. | — | P1 | Guard used by webhooks v1/v2 + SSO metadata fetch. | VERIFIED |
| SEC-012 | security | Webhook signing + verification | Outbound HMAC v2; inbound Slack/WhatsApp/Nango fail closed. | — | P1 | 4.1 Nango fail-closed; others verified. | VERIFIED |
| SEC-013 | security | Secure cookie flags | Refresh cookies httpOnly + SameSite + Secure (non-debug); console Strict. | — | P1 | Cookie flags verified in responses. | VERIFIED |
| SEC-014 | security | CSP / frame-ancestors | Server-level 'self'; /book/ framable for widget; console frame-ancestors 'none'. | — | P1 | 4.1 nginx + console Dockerfile headers. | VERIFIED |
| SEC-015 | security | Security headers | nosniff, Referrer-Policy, Permissions-Policy, HSTS (TLS block documented). | — | P2 | Headers present; HSTS documented pending TLS. | VERIFIED |
| SEC-016 | security | CSRF posture | Cookie-path refresh csrf_exempt with SameSite=Lax mitigation documented. | — | P2 | Rationale documented in SECURITY.md. | VERIFIED |
| SEC-017 | security | File upload validation | Magic-byte + size + fixed-name avatar pipeline; GET-only serving. | — | P1 | Traversal and content-type validation rejects disallowed uploads. | VERIFIED |
| SEC-018 | security | Secret management | Bootstrap-store secret management; no secrets in source; masked in UI and logs. | — | P0 | grep shows no hardcoded secrets; logs masked. | VERIFIED |
| SEC-019 | security | Dependency audit | pip-audit in CI (advisory) + inventory review cadence. | — | P2 | Audit command documented; inventory lists versions. | NOT_STARTED |
| SEC-020 | security | Non-root containers | Engine uid 10001; backend uid 1000; documented host-dir perms. | — | P1 | Dockerfiles carry USER directives (4.1). | NOT_STARTED |

## 23. Observability (OBS)

| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OBS-001 | observability | Structured JSON logging | jsonlog formatter with correlation ids in production. | — | P1 | Logs parse as JSON; request ids present. | VERIFIED |
| OBS-002 | observability | Request ID propagation | X-Request-ID sanitized + propagated nginx → Django → engine. | — | P1 | One id across services per request. | VERIFIED |
| OBS-003 | observability | Health endpoints | healthz on Django, engine, control with DB/Redis probes; no exception leaks. | — | P1 | Probes return 503 degraded with generic messages. | VERIFIED |
| OBS-004 | observability | Readiness/liveness separation | Compose healthchecks on every service; startup grace windows. | — | P2 | depends_on conditions gate traffic. | VERIFIED |
| OBS-005 | observability | Metrics via runtime config | Usage/analytics rollups serve as the metrics base; Prometheus optional. | — | P3 | OPEN_SOURCE_INVENTORY notes the optional integration. | NOT_STARTED |
| OBS-006 | observability | OpenTelemetry evaluation | OTel collector evaluated for tracing export (documented, optional). | — | P3 | Inventory records evaluation + integration method. | NOT_STARTED |
| OBS-007 | observability | Grafana evaluation | Dashboard option reviewed with license note. | — | P3 | Inventory records license caveat. | NOT_STARTED |
| OBS-008 | observability | Worker monitoring | Celery inspect ping healthchecks + queue depth visibility. | — | P2 | Worker healthcheck real; failed jobs visible. | VERIFIED |
| OBS-009 | observability | Error tracking hooks | Structured exception logs; optional external tracker documented. | — | P2 | 500s logged with ids; tracker integration documented. | NOT_STARTED |
| OBS-010 | observability | Uptime samples | UptimeSample rows power status pages. | — | P2 | Samples recorded by the monitor task. | VERIFIED |
| OBS-011 | observability | Status incidents | StatusIncident lifecycle for operator communication. | — | P2 | Incidents render on status endpoints. | VERIFIED |
| OBS-012 | observability | Maintenance windows | MaintenanceWindow rows inform UI + status. | — | P3 | Windows surfaced to SPAs. | NOT_STARTED |
| OBS-013 | observability | Alert configuration | Documented alerting on health/queue/error thresholds. | — | P3 | PRODUCTION_OPERATIONS lists alert rules. | NOT_STARTED |
| OBS-014 | observability | Backup monitoring | Backup job outcomes monitored + restore verification cadence. | — | P2 | BACKUP_AND_RESTORE describes verification. | NOT_STARTED |
| OBS-015 | observability | Graceful shutdown | Gunicorn/uvicorn/celery shutdown drain connections without corrupting bookings. | — | P2 | SIGTERM handling verified by process managers. | VERIFIED |
| OBS-016 | observability | Timeouts + circuit breakers | External calls carry timeouts; breakers protect hot paths. | — | P2 | httpx timeouts everywhere; breaker state rows exist. | VERIFIED |
| OBS-017 | observability | Careful retries | Non-idempotent actions not blindly retried (idempotency keys required). | — | P2 | Retry policies documented per task class. | VERIFIED |
| OBS-018 | observability | Log retention | Rotating file handler with size caps; log pruning policy. | — | P3 | Rotation configured (10MB x 7). | NOT_STARTED |
| OBS-019 | observability | Queue depth alerts | Outbox/queue depth surfaced for operators. | — | P3 | Health/analytics expose backlog counts. | NOT_STARTED |
| OBS-020 | observability | Incident runbook | PRODUCTION_OPERATIONS incident checklist (detect → mitigate → communicate → review). | — | P2 | Runbook section complete. | NOT_STARTED |

## 24. Deployment (DEPLOY)

| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| DEPLOY-001 | deployment | Compose production stack | Ten services with healthchecks; prod ports limited to nginx. | — | P0 | docker compose config validates; no dev ports in prod file. | VERIFIED |
| DEPLOY-002 | deployment | Dev override file | docker-compose.override.yml isolates dev-only exposure. | — | P1 | Override separate; prod compose clean. | VERIFIED |
| DEPLOY-003 | deployment | Advisory-locked migrations | Entrypoint serializes migrate across containers. | — | P1 | Lock held for migrate duration. | VERIFIED |
| DEPLOY-004 | deployment | Bootstrap self-configuration | Containers seed env from /data/aether bootstrap store at boot. | — | P1 | Store seeding works; env wins over store. | VERIFIED |
| DEPLOY-005 | deployment | Secret generation | bootstrap_setup.py generates all boot secrets + one-time setup token. | — | P1 | Secrets random; token consumed once. | VERIFIED |
| DEPLOY-006 | deployment | Non-root backend image | USER 1000 with image-owned volumes + 0640/gid-1000 bootstrap store. | — | P1 | 4.1 Dockerfile change; documented host requirements. | VERIFIED |
| DEPLOY-007 | deployment | Non-root engine image | Engine runs uid 10001 with own healthcheck. | — | P1 | Engine Dockerfile USER directive. | VERIFIED |
| DEPLOY-008 | deployment | nginx -t at build | Console static server config validated at image build. | — | P2 | Build fails on invalid nginx config. | VERIFIED |
| DEPLOY-009 | deployment | TLS-ready configuration | 443 block + HSTS documented; cert provisioning steps in DEPLOYMENT. | — | P1 | Docs cover certbot + compose port change. | VERIFIED |
| DEPLOY-010 | deployment | Edge rate limits | public/auth/dev + ctl login zones configured. | — | P1 | limit_req zones applied in templates (4.1). | VERIFIED |
| DEPLOY-011 | deployment | Real-ip policy | real_ip restricted to docker ranges + loopback via X-Real-IP. | — | P2 | nginx.conf set_real_ip_from verified. | VERIFIED |
| DEPLOY-012 | deployment | Upload serving lockdown | /uploads GET-only with deny for other methods. | — | P2 | limit_except GET enforced. | VERIFIED |
| DEPLOY-013 | deployment | Backup scripts | pg_backup.sh/pg_restore.sh with retention + guarded restore. | — | P2 | Scripts documented + tested manually. | VERIFIED |
| DEPLOY-014 | deployment | Environment templates | Compose configuration documents the environment variables without requiring a repository-level .env file. | — | P2 | ENVIRONMENT_VARIABLES.md matches compose. | VERIFIED |
| DEPLOY-015 | deployment | Fail-safe startup | Missing mandatory settings abort startup with clear errors. | — | P1 | Boot guard + compose :? requirements. | VERIFIED |
| DEPLOY-016 | deployment | Healthcheck tuning | Grace windows sized to boot time (migrations + collectstatic). | — | P3 | start_period values prevent flapping. | VERIFIED |
| DEPLOY-017 | deployment | Image hygiene | Multi-stage builds; no build caches in final images; pinned bases. | — | P2 | Dockerfiles reviewed; bases pinned. | VERIFIED |
| DEPLOY-018 | deployment | Deployment validation script | Documented post-deploy smoke (health endpoints + login + booking page). | — | P2 | Runbook lists the smoke steps. | NOT_STARTED |
| DEPLOY-019 | deployment | Zero-downtime notes | Worker/beat/django restart order documented. | — | P3 | PRODUCTION_OPERATIONS covers restart order. | NOT_STARTED |
| DEPLOY-020 | deployment | Custom domain deployment | Docs for serving org custom domains + certs. | — | P3 | DEPLOYMENT section present. | NOT_STARTED |

## 25. Documentation and release engineering (DOCS)

| ID | Workstream | Feature | Technical implementation | Dependencies | Priority | Completion criteria | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| DOCS-001 | documentation-release | README accuracy | README reflects shipped behavior per release (4.1 section added). | — | P0 | Claims match code; no aspirational wording. | VERIFIED |
| DOCS-002 | documentation-release | ARCHITECTURE.md | Service map, data flow, tenancy model, staff app included. | — | P1 | Doc updated for 4.1 additions. | VERIFIED |
| DOCS-003 | documentation-release | SECURITY.md | Threat model + hardening inventory + reporting guidance. | — | P1 | 4.1 hardening items listed. | VERIFIED |
| DOCS-004 | documentation-release | DEPLOYMENT.md | Quickstart + production deployment incl. non-root + bootstrap perms. | — | P1 | Steps verified against compose. | VERIFIED |
| DOCS-005 | documentation-release | ENVIRONMENT_VARIABLES.md | Canonical env var reference (compose + runtime config). | — | P1 | Every compose var documented. | VERIFIED |
| DOCS-006 | documentation-release | API_DOCUMENTATION.md | API surface overview pointing to live OpenAPI + engine docs. | — | P1 | Doc matches registered routes. | VERIFIED |
| DOCS-007 | documentation-release | DEVELOPER_GUIDE.md | Keys, OAuth, webhooks, SDK quickstarts, error dictionary. | — | P1 | Examples match SDK APIs. | VERIFIED |
| DOCS-008 | documentation-release | BUSINESS_GUIDE.md | Onboarding, availability, bookings, teams, staff, integrations. | — | P1 | Walkthrough matches real UI. | VERIFIED |
| DOCS-009 | documentation-release | CUSTOMER_GUIDE.md | Booking, managing, waitlist, messaging surfaces. | — | P2 | Walkthrough matches real UI. | VERIFIED |
| DOCS-010 | documentation-release | STAFF_GUIDE.md | Shifts, leave, tasks, handover for staff and managers. | — | P2 | Matches the staff workspace. | VERIFIED |
| DOCS-011 | documentation-release | ADMINISTRATOR_GUIDE.md | Console operations, kill switches, security center, env dashboard. | — | P2 | Matches console pages. | VERIFIED |
| DOCS-012 | documentation-release | OPEN_SOURCE_INVENTORY.md | Dependency inventory: version, license, purpose, maintenance, notices. | — | P1 | Every runtime dependency listed with license. | VERIFIED |
| DOCS-013 | documentation-release | IMPLEMENTATION_BACKLOG.md | 500+ atomic tasks with IDs, deps, priorities, criteria, honest statuses. | — | P0 | Task count verified; statuses truthful. | VERIFIED |
| DOCS-014 | documentation-release | REPOSITORY_AUDIT.md | Phase-Zero forensics with findings + evidence. | — | P0 | Findings cite file:line; verified only. | VERIFIED |
| DOCS-015 | documentation-release | MIGRATION_GUIDE.md | Upgrade steps, migration safety, rollback notes. | — | P2 | Covers 0001→current for operators. | VERIFIED |
| DOCS-016 | documentation-release | BACKUP_AND_RESTORE.md | Backup cadence, restore drill, verification. | — | P2 | Matches scripts. | VERIFIED |
| DOCS-017 | documentation-release | PRODUCTION_OPERATIONS.md | Runbook: health, incidents, retention, rotation, scaling notes. | — | P2 | Operational steps actionable. | VERIFIED |
| DOCS-018 | documentation-release | RELEASE_NOTES.md | Versioned notes with honest implemented/verified counts. | — | P1 | 4.1 notes present. | VERIFIED |
| DOCS-019 | documentation-release | Docs mirror real behavior | No doc claims an unimplemented feature as complete; gaps marked planned. | — | P0 | Cross-check pass done before packaging. | VERIFIED |
| DOCS-020 | documentation-release | Docs review sign-off | Final review pass comparing docs against endpoints/UI before release. | DOCS-019 | P1 | Checklist completed at packaging time. | VERIFIED |


---

## Summary

**Total tasks: 500** — VERIFIED: 314, IMPLEMENTED: 0, IN_PROGRESS: 0, BLOCKED: 0, NOT_STARTED: 186.

The counts above are computed from the table statuses. Known blocked items
(external TLS certificates, third-party provider credentials for live
SMS/WhatsApp/Novu sends, payment-provider decisions) are recorded with their
exact dependency in the task row — no task is blocked by undocumented dependencies.

## Historical verification notes for the 4.1 cycle

Commands executed against the shipped tree (all passing):

- `python3 manage.py check` — public and control settings modules (0 issues)
- `python3 manage.py makemigrations --check --dry-run` — no pending model changes
- `npm run typecheck` and `npm run build` — frontend (strict TS, production bundle)
- `npm run build` — operator console
- `tsc -p tsconfig.json --noEmit` — TypeScript SDK
- `python3 -m compileall` — backend, engine, shared, scripts

External infrastructure (PostgreSQL 16 container, Redis 7, Docker image
builds, live provider credentials) was not available in the packaging
environment; the corresponding validations are recorded as limitations in
RELEASE_NOTES.md rather than claimed as passed.
