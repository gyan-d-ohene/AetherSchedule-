# Security

## Authentication and session management

* **Passwords**: Argon2id (first hasher in `AUTH_PASSWORD_HASHERS`); policy =
  ≥10 chars, letters + digits, local breach wordlist (`core/data/common_passwords.txt`,
  1187 entries), repetition/sequence patterns, must not contain the email.
* **Sessions**: JWT access (15 min) + rotating refresh (7/30 days). Access
  tokens carry `sid` and are session-bound — logout, password change and
  suspension revoke the session immediately, and suspended users are rejected
  during token resolution (no grace period). Refresh rotation stores SHA-256
  hashes per session row; reuse of a rotated token revokes the entire family
  (reuse detection) and writes a security event. Browsers get the refresh
  token as an httpOnly `SameSite=Lax` cookie (`aether_rt`, path
  `/api/v1/auth/`); `/auth/token/refresh` accepts the cookie or a body token
  and rotates both. Single-use tokens (verify/reset) are claimed with an
  UPDATE guarded on `used_at IS NULL` — two concurrent claims cannot both win.
* **Lockout**: N failed logins (default 5) in a 15-minute window locks the
  account (visible in admin, auto-unlock, audited). Login attempts (success +
  failure with reason) are recorded. Rate limits are decided BEFORE the
  request is processed (`core.api._dispatch`), so a 429 never reaches the
  failure recorder — being rate-limited cannot lock your account.
* **2FA**: TOTP RFC 6238; secrets Fernet-encrypted at rest; QR generated
  locally; 10 single-use recovery codes stored as hashes; enrollment and
  disable/regeneration require the account password; the challenge endpoint is
  rate-limited 5/300 s per IP+email and its failures feed the SAME
  failed-login lockout counters as password login (reason `2fa_failed`), so
  TOTP/recovery brute force is bounded by the same 5-failures/15-min lockout.
* **Organization-level authentication policy**: an organization can set
  `require_2fa` — members whose org requires it get `403 2fa_required` at
  login until they have a CONFIRMED 2FA enrollment. The same policy object
  carries `ip_allowlist` (CIDR list → `403 ip_not_allowed`),
  `session_max_days` (caps new session TTLs; the smallest value across the
  user's active orgs wins) and the retention knobs below. Manage it via
  `GET/PATCH /api/v1/orgs/<slug>/security` (perm org.edit).
* **Password reset**: single-use hashed expiring tokens, enumeration-safe
  generic responses, reset invalidates all sessions; password change
  invalidates all other sessions.
* **JWT signing keys**: access/refresh tokens carry a `kid` header and are
  signed by keys in `dev_jwt_keys` (private half Fernet-encrypted at rest); a
  beat task rotates them daily 03:10 (retire after 30 d, revoke after 90 d).
  Django and the engine resolve kids through the shared/mirrored table
  (cached); an unknown or revoked kid fails verification closed. Legacy
  static-secret tokens still verify.
* **Production boot guard**: with `DEBUG=0`, the backend refuses to start when
  `SECRET_KEY` or `JWT_SECRET` is missing or uses the known development
  default, when `FERNET_KEY` is missing, or when public `ALLOWED_HOSTS` is
  empty or contains the wildcard `*`. The separate control-plane settings
  derive their host list from `CONTROL_HOST` and configured extra hosts.

## Authorization & isolation

* RBAC: owner > org_admin > team_manager > member > guest + custom roles
  (permission matrix in `aether_shared.constants`, editable per org, cached 60 s).
* Organization scope is applied at the queryset layer as well as at the view
  boundary. Cross-organization resource lookups return 404 to reduce resource
  enumeration. Enforcement remains endpoint-specific; the repository includes
  deployment smoke scripts but does not include a comprehensive automated
  tenant-isolation test suite. Validate tenant isolation with dedicated
  integration tests before release.
* Guest booking management uses HMAC-signed single-scope tokens bound to one
  booking with expiry.
* Impersonation is feature-flagged, audit-logged, time-boxed, non-nestable,
  and blocks admin endpoints while active.
* Operators get bulk user actions (suspend/unsuspend/revoke_sessions,
  200 users per call, per-user audit rows) and a per-user `revoke_sessions`
  action (UI alias `force_logout`); suspension kills tokens immediately (see
  Sessions).

## Input & transport

* All API bodies are JSON-parsed + schema-validated (pydantic on the engine,
  explicit validators in Django); ORM-only persistence (parameterized SQL via
  Django ORM / SQLAlchemy Core).
* File uploads: avatar upload (POST /api/v1/me/avatar, multipart field `file`;
  DELETE clears) validates **magic bytes** (PNG/JPEG/WebP via
  `core.validators.detect_image_type`), size (≤2 MB), is rate limited per
  user, stored outside the webroot and served through a safe route that
  rejects path traversal.
* **Client IP trust model** (`shared/aether_shared/net.py`): the extractor uses
  a valid `X-Real-IP` value first. The Nginx edge overwrites this header with
  `$remote_addr`; the Nginx real-IP module trusts only the configured Docker
  network and loopback ranges. If `X-Real-IP` is absent or invalid, the
  extractor considers the last valid `X-Forwarded-For` entry when
  `AETHER_TRUST_XFF=1` (the default). Set `AETHER_TRUST_XFF=0` to disable that
  fallback. Invalid values fall back to `REMOTE_ADDR`. The resolved address is
  used for rate limiting, audit records, control-plane access, and developer
  API-key IP allowlists.
* **Edge rate limiting (nginx)**: `limit_req` zones on `/api/v1/public/` and
  `/api/v1/captcha/` (30 r/s, burst 60) and `/api/v1/auth/` (5 r/s, burst 10);
  `/uploads/` is GET/HEAD-only (`limit_except GET { deny all; }`).
* Rate limiting (Redis): register, login, forgot-password, resend
  verification, 2FA challenge, booking endpoints, analytics capture,
  per-API-key. The limiter's decision is made before the view runs, so a 429
  never counts as a login failure (no self-lockout).
* CORS restricted to configured origins; CSRF middleware protects the Django
  admin; JWT/API-key endpoints are token-authenticated (no ambient cookies
  except the scoped refresh cookie above).

## Headers & output

Nginx applies: CSP (`default-src 'self'` + needed img/style allowances),
`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`,
`Permissions-Policy`, HSTS once TLS is enabled. Django sets
`SECURE_CONTENT_TYPE_NOSNIFF`, `SECURE_REFERRER_POLICY`, `X_FRAME_OPTIONS=DENY`,
secure cookies when `DEBUG=0`. Production error pages never leak stack traces
(DEBUG=0). Sensitive fields (password hashes, TOTP secrets, recovery hashes,
API-key secrets, webhook secrets) are never logged and never serialized into
API responses.

## Auditability

* `audit_logs` — one audit record per privileged action (actor, target, IP
  from the proxy-aware extractor, user agent, and JSONB metadata). Records are
  organization-scoped and exportable (`GET /orgs/<slug>/audit/export?format=json|csv`,
  50,000-row cap). Retention is policy-driven: `audit_retention_days` per org
  feeds the daily `platform.prune_user_audit_events` beat (03:30), and
  `data_retention_days` prunes analytics/user-audit events when non-zero.
* `booking_events` — per-booking event history (created/rescheduled/
  cancelled/completed/no-show/notes/reassigned/reminder).
* `user_audit_events` + `user_login_attempts` — per-user security history
  surfaced on the Security page and admin inspect drawer.
* `security_events` (audit action) — lockouts, 2FA changes, refresh reuse,
  impersonation, suspensions.

## Secrets & ops

* Secrets come from the gitignored, chmod-600 bootstrap store
  (`backend/var/bootstrap.json` or `/data/aether/bootstrap.json`; created by
  `scripts/bootstrap_setup.py` — the supplied Compose workflow uses the bootstrap store rather than requiring a repository-level `.env` file).
  Containers seed their environment from the store at boot; explicit
  environment variables override the store; the Postgres runtime-config table
  (the runtime configuration interface) holds provider credentials and overrides both at
  runtime and encrypted with the key ring described below.
* Tokens stored hashed (SHA-256); TOTP secrets + webhook signing secrets +
  API-key raw secrets + JWT private key halves Fernet-encrypted via a
  **MultiFernet ring**: `FERNET_KEY` is primary, `FERNET_PREVIOUS_KEYS`
  (comma-separated, seeded by the bootstrap store) stay readable — rotating
  the key ring can continue to decrypt values encrypted with configured previous keys. With
  `DEBUG=0` a missing `FERNET_KEY` refuses to boot; if encryption is somehow
  unavailable at request time, rotation endpoints return
  `400 encryption_unavailable` instead of silently storing plaintext.
* The documented CI validation set includes dependency scanning (`pip-audit`),
  Django system checks for both settings modules, migration consistency, a
  PostgreSQL 16 migration run, seed and activation steps, both SPA builds, the
  TypeScript SDK type check, and an Nginx template render with `nginx -t`. The
  repository's `scripts/devplatform_smoke.py` and
  `scripts/aether2050_smoke.py` are deployment smoke tests, not substitutes for
  the CI test suite. This V1 packaging pass did not execute those CI jobs.
* Backups: `pg_dump` custom format with retention; restore drill documented in
  DEPLOYMENT.md (`pg_restore.sh --yes` + post-restore migrate + healthz).

## The operator control plane (admin.aetherschedule.com)

The platform-administration surface is a SEPARATE application, not a page on
the public website. It consists of a dedicated Django server (port 8100,
hardened Django administrator panel (apps.control.admin_site, session auth + IP allowlist)
(`console/`), both reachable only through their own nginx vhost
(`admin.aetherschedule.com`, template `infra/nginx/conf.d/control.conf.template`).

Control layers:

1. **Application and route separation.** The operator console is built as a
   separate SPA and served through a dedicated control-plane application and
   Nginx virtual host. The public API does not mount the legacy
   `/api/v1/platform/*` administration routes. The console response includes
   indexing restrictions; these headers reduce crawler discovery but are not
   an access-control mechanism.
2. **Network access policy.** `CONTROL_IP_ALLOWLIST` accepts CIDR ranges.
   Requests outside the configured ranges are rejected by the control-plane
   access middleware. In the supplied Compose topology, the control service
   is not published directly; Nginx is the intended ingress point. Confirm
   the actual host firewall and proxy topology during deployment.
3. **Separate credentials.** Operator login requires a password and
   confirmed TOTP enrollment. The control plane issues `typ="ctl"` and
   `aud="ctl"` JWTs (default 30-minute access-token lifetime) associated
   with a `UserSession` row (default eight-hour absolute session limit).
4. **Cross-plane token isolation.** The public and control-plane
   authentication configurations validate different token types and
   audiences. A token issued for one application is rejected by the other
   application.
5. **Refresh rotation with reuse detection** on the console too: rotating
   the admin session cookie; replaying an
   old cookie revokes the session and raises `ctl.refresh_reuse_detected`.
6. **Response protections.** The control plane applies generic authentication
   errors, a restrictive content-security policy, frame restrictions,
   `Referrer-Policy: no-referrer`, `Cache-Control: no-store`, and
   `X-Robots-Tag: noindex`. These controls complement, but do not replace,
   authentication and network access restrictions.
7. **Rate limits and lockouts.** Login 10/300s per IP (rate limit decided
   before any failure is recorded); every failure audited (`ctl.login_failed`
   with reason). AI chat 20/5min, approvals 30/min.
8. **Step-up re-authentication.** Approving AI actions with risk ≥ 2 requires
   the operator's password and a fresh TOTP code in the same request.
9. **Audit recording.** Console login outcomes, settings changes, and AI
   action lifecycle events (proposed, executed, rejected, or failed) are
   recorded in the application audit log. Database-level immutability and
   independent external anchoring are not provided by this repository.
10. **AI action controls.** The copilot accesses platform data through
    bounded application tools rather than direct ORM access. Mutations are
    persisted as proposals in `control_ai_actions`. Autonomous execution is
    limited by the configured risk threshold (0-3) and records the AI actor.
    Operator-account disablement is not an available AI action.

Env knobs: `AETHER_AI_BASE_URL` (must be a local/private inference host; remote
hosts are rejected unless `AETHER_AI_ALLOW_REMOTE=true`), `AETHER_AI_MODEL`,
`CONTROL_IP_ALLOWLIST`, `CONTROL_TOKEN_TTL_MINUTES`, `CONTROL_SESSION_MAX_HOURS`,
`CONTROL_COOKIE_SECURE` (set in production TLS), `CONTROL_HOST`.
The AI runs on the platform's own local open-weight weights (DeepSeek) — there is
no external AI provider credential anywhere in the stack, and no conversation
data ever leaves the host.

## Scheduling-engine security controls (FastAPI)

* Per-IP fixed-window rate limits (Redis) on holds, bookings, waitlist
  join/claim and SSE; Redis outages **fail open** with a server-side warning —
  the PostgreSQL exclusion constraint remains the final booking-conflict check. Client IPs
  come from the shared proxy-aware extractor.
* ALTCHA proofs are **single-use**: the challenge hash is claimed via Redis
  SETNX (a proof replays into a rejection); the dev escape hatch is
  `AETHER_ALLOW_INSECURE_ALTCHA=1` and there is no insecure-dev-key fallback
  when no HMAC secret is configured.
* `hold→confirm` re-validates that the hold matches the payload (event type +
  start) and writes `starts_at`/`time_range`, so the exclusion constraint
  covers the real window; idempotency keys are scoped per event type and a
  race rolls back before retrying.
* `/recommendations` and `/solver/schedule-multi` require calendar
  authorization (self / shared-org / platform-admin; API keys need
  `read:availability` + org match) and clamp the window to 31 days; slot
  listings clamp to 62 days; `private` event types require authenticated
  access; waitlist priority is server-computed (priority, then FIFO by
  created_at — client-supplied ordering is not honored) and claims require a
  signed offer token (`k=waitlist_offer`, HMAC `SECRET_KEY`) plus single-use
  ALTCHA. The SSE endpoint is capped at 5 concurrent connections per IP; the
  health endpoint reports component status without leaking exception strings.
* A configured `REPLICA_DSN` is used only for slot reads — every write and
  authorization check hits the primary.

## Developer-platform webhook controls

* Endpoint URLs are validated against SSRF at create/update and at every
  delivery attempt (`validate_outbound_url`): http(s) only, resolvable
  hostnames, never private/loopback/link-local/CGNAT/cloud-metadata targets;
  delivery never follows redirects. Deliveries run through Celery
  (`deliver_webhook_v2`; inline only when `CELERY_TASK_ALWAYS_EAGER` is set).
* Inbound listeners **fail closed**: Slack (v0 HMAC over `v0:ts:body`, ±5 min
  replay window; with a signing secret configured a missing header is a 401),
  WhatsApp (`X-Hub-Signature-256` over the raw body; without
  `WHATSAPP_APP_SECRET` the endpoint answers 503 `config_required` instead of
  accepting unsigned pushes), Nango (401 when the signature header is
  missing), Google calendar pushes (channel token + id must match the stored
  channel; 30/60 rate limit per channel id), Microsoft delta syncs (scoped to
  the subscription-owning account, rate limited).

## Historical 4.1 security changes

The following items summarize controls recorded during the earlier 4.1
development cycle. They are historical implementation notes, not a fresh
verification of the current deployment or a comprehensive security
assessment:

* **Fail-safe defaults**: `DEBUG` defaults to 0, `ALLOWED_HOSTS` to empty;
  the boot guard refuses production boots with weak secrets; debug boots
  with development defaults emit an explicit warning to the application log.
* **Impersonation**: tokens now carry the admin's `sid`; the resolver
  validates that session (admin logout / revoke / password change ends
  impersonation instantly). The silent-refresh escape hatch that minted
  session families from sid-less tokens is closed (401 `reauth_required`).
* **Client IP**: devplatform API-key allowlists and envcontrol
  loopback/emergency-unlock gates use the shared proxy-aware `client_ip`
  (X-Real-IP from the socket peer; last trusted XFF hop only) — the
  spoofable first-XFF implementations were removed.
* **Webhook SSRF**: v1 platform webhooks validate targets at create and
  update, and every delivery re-checks DNS before posting (blocked targets
  mark the delivery `dead`, never retried).
* **Password policy**: `AUTH_PASSWORD_VALIDATORS` populated
  (user-similarity, min-length, breach-list policy adapter); operator
  console creation and `create_admin`/`create_operator` run the same
  policy instead of length-only checks.
* **Rate limits**: verify-email, token refresh, reset-password, social
  exchange, invitation accept/decline, ctl setup/emergency/bootstrap and the
  Django admin login path are throttled; the
  `/api/v1/dev/` are limited at the edge.
* **Nango fail-closed**: a configured Nango deployment without the webhook
  secret answers 503 `config_required` — forged deletion events cannot
  revoke accounts.
* **Data boundaries**: org calendars require `bookings.view_all`; team
  managers must be members; public booking pages render only org members;
  engine no-show scoring counts prior no-shows within the org only; OIDC/
  SAML metadata fetches are SSRF-guarded; email HTML escapes context.
* **Account hygiene**: `POST /api/v1/me/calendar-feed/rotate` revokes leaked
  ICS subscription URLs.
* **Container/edge posture**: backend images run as uid 1000; console served
  with a restrictive CSP; `frame-ancestors 'self'` at server level (public
  `/book/` pages framable for the widget only); `gzip_vary on`.

The historical source review did not identify SQL statements with
unparameterized user input, insecure deserialization paths, open-redirect
handlers, wildcard CORS configuration, or embedded production credentials.
These observations are based on source review and do not establish that no
other issues exist. Test the deployed configuration and every externally
reachable path.

## Release validation and known limitations

Static inspection, Python compilation, and framework system checks are useful
pre-release gates, but they do not establish that the application is secure
or evidence that all defects have been identified. Validate authorization
for every HTTP method, tenant-bound resource lookup, session invalidation,
webhook destination handling, booking concurrency, and confirmation replay
protection with automated tests against configured PostgreSQL and Redis
services.

The current Aether 2050 personhood helper fails closed because the repository
does not implement an independently verifiable human identity mechanism.
Human-only lottery workflows therefore remain unavailable until that control
is implemented and reviewed. The audit-chain implementation provides
tamper-evidence but does not protect against a privileged database operator
who can rewrite all records and recompute the chain.
