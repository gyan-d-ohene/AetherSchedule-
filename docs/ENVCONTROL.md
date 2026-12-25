# Runtime Configuration Control Plane

> **V1 NOTE — Operator console retired.** The `/ctl/*` control plane, the separate
> control server (`config.control_settings` / `config.control_wsgi`) and the React console
> were consolidated into the hardened **Django administrator panel**
> (`apps.control.admin_site`, mounted at `DJANGO_ADMIN_URL`). Any section below describing
> `/ctl/…` routes or the console host describes the pre-V1 architecture and is retained for
> historical reference only.

The operator console exposes a configuration interface labelled **.env Dashboard**.
This is a user-interface name; runtime settings are stored in the database-backed
configuration service rather than in an application `.env` file. Configuration
is divided into bootstrap values, process environment overrides, and mutable
runtime settings. Values that initialize infrastructure or cryptographic state
remain bootstrap/process-level settings and may require a controlled restart.

## 1. Two-layer configuration model

| Layer | Storage | Contents | Rotation |
| --- | --- | --- | --- |
| **Bootstrap store** | `/data/aether/bootstrap.json` (gitignored, chmod 600, atomic writes) | `DATABASE_URL` / `POSTGRES_*`, `REDIS_URL`, `BOOTSTRAP_SECRET_KEY`, `BOOTSTRAP_JWT_SECRET`, `BOOTSTRAP_FERNET_KEY` (MultiFernet ring), `CONTROL_HOST`, `CONSOLE_ORIGIN`, one-time `SETUP_TOKEN` | Only via the dashboard *Setup & Bootstrap* screen |
| **Runtime config** | Postgres (`aether_runtime_config`, `aether_system_state`, `aether_surface_switch`, `aether_secret_envelopes`) | runtime-managed provider credentials, TTLs, limits, kill switches, feature flags, and secret envelopes | Updated through the operator console; propagation is asynchronous and must be verified |

The bootstrap store is created once by the first-run wizard:

```bash
python scripts/bootstrap_setup.py            # generate + write (0600), prints setup token
python scripts/bootstrap_setup.py --status   # show store status
python scripts/bootstrap_setup.py --export   # export values for `docker compose` interpolation
python scripts/bootstrap_setup.py --print-token
```

Docker compose only interpolates `POSTGRES_PASSWORD` (needed at container
creation): `set -a; . <(python scripts/bootstrap_setup.py --export); set +a`.
The application entrypoint loads the mounted bootstrap store during startup.
Explicit process environment variables take precedence over bootstrap values.

## 2. Dormant boot

A fresh install boots **inert**: `SYSTEM_ACTIVE` (master kill) is ON, every
surface switch is OFF except `operator_console` (reachable only with the
setup token / TOTP operator login). Public site and APIs return `503` with
`Retry-After: 60` and the maintenance message; workers no-op; webhooks and
payments are gated. Activation happens in the dashboard
(*Setup & Bootstrap → Activate system*) or:

```bash
curl -X POST https://<console>/ctl/config/setup/complete \
  -H "X-Setup-Token: <one-time token>" -d '{}'
```

## 3. Kill switches

* **Master kill** (`SYSTEM_ACTIVE=false`): guarded application surfaces return 503 after the updated state is observed, except
  the dormant-boot health endpoints (`/healthz` on Django,
  `/api/v1/sched/healthz` + `/healthz` on the engine, `/ctl/healthz` on the
  control server) and the setup/emergency paths on the console — orchestrators
  health probes remain available for orchestrator monitoring.
  Changes are evaluated on subsequent requests after the relevant service
refreshes its configuration state. Confirm propagation in service health and logs.
* **Full shutdown** (`KILL_ALL=true`): additionally closes the operator
  console. The **isolated emergency unlock** path is the only way back:
  * POST `/ctl/config/emergency-unlock` with the one-time setup token, or
  * loopback call with `X-Emergency-Key: $AETHER_EMERGENCY_UNLOCK`.
* **Granular surfaces** (independent, live): `public_site`, `host_app`,
  `api`, `operator_console`, `admin`, `webhooks`, `workers`, `payments`,
  `notifications`, `registration`.

Enforcement points: Django `KillSwitchMiddleware` (public server), engine
kill-switch middleware (FastAPI, same shared store), Celery `@guarded`
task decorator + beat schedule, and nginx 503 page as a last-resort edge.

## 4. Runtime configuration propagation

Writes update PostgreSQL state and increment `config_version`; the cache is
refreshed and a Redis pub/sub notification is published on `config:changed`.
Django, the engine and Celery subscribe
(`aether_shared.runtime_config.start_watcher`) **and** self-heal via a
per-request version check, so a missed pub/sub message cannot leave stale
state. Frontends subscribe to SSE (`/api/v1/config/stream` public,
`/ctl/config/stream` console). The public stream checks for configuration-version
changes on a polling interval; UI updates therefore follow stream delivery and
client processing rather than being synchronous with the configuration write.

## 5. Per-user midnight secret rotation

* Every user has an isolated envelope holding a **36-character
  cryptographically secure secret** (letters + digits + symbols, CSPRNG via
  `secrets`, class-coverage self-check; the 84-character alphabet gives
  ≈230 bits — log₂ 84 ≈ 6.4 per character × 36).
* Rotation happens at each user's **real local midnight (00:00)**, computed
  from the server clock and the user's **server-verified timezone**.
* Timezone resolution is strictly server-side (`aether_shared.tz_truth`),
  in priority order: verified profile timezone → server-side IP geo →
  organization timezone → UTC. The device clock and the browser-reported
  zone are hints only; mismatches are logged to rotation telemetry.
* Celery beat sweeps every 60s (`envcontrol.midnight_rotation_sweep`) and
  rotates only users whose verified local midnight has just passed — users in
  different timezones rotate independently.
* **Grace window**: the previous key stays valid for 10 minutes
  (`GRACE_SECONDS`) so in-flight requests, SSE connections and pending
  booking holds survive.
* Fail-safe: any error aborts BEFORE the swap; old keys stay active, an
  alert is audited and published.
* Manual "Rotate now", per-user schedule toggle and silent-re-auth toggle
  live in the dashboard's *Secret Rotation* panel.

## 6. Session refresh and UI-state restoration

When the frontend saves a UI snapshot before a session transition, the snapshot contains
(`POST /api/v1/ui/snapshot`: route, scroll, open modal/drawer, non-sensitive
form drafts, calendar view + date range, active org, filters/tabs,
in-progress booking/waitlist step) into Redis (TTL 15 min) with a durable
Postgres copy. After rotation:

1. SSE / `GET /api/v1/auth/rotation-notice` tells the client.
2. `POST /api/v1/auth/silent-refresh` rotates a session-bound token pair when
   the authenticated session remains valid. If the session cannot be refreshed,
   the client must re-authenticate.
3. The response may include the saved snapshot for the client to restore.
   Restoration is limited to the state accepted by the snapshot service; it is
   not a guarantee that every transient UI state or pending request is resumed.
4. The client can display a session-refresh notification after successful
   restoration.

## 7. API contract (`/ctl/config/*`)

Protected by ctl-token + mandatory TOTP 2FA + IP allowlist + rate limits;
dangerous actions require `confirm: true`; every mutation is audited
(`aether_config_audit_log`) with masked old/new values.

| Method | Path | Purpose |
| --- | --- | --- |
| GET/PATCH | `/ctl/config/state` | state + master/granular switches |
| GET | `/ctl/config/items` | config items (secrets masked, last 4) |
| PUT / DELETE | `/ctl/config/items/{key}` | upsert / delete a key |
| POST | `/ctl/config/test/{provider}` | per-provider "Test Connection" |
| POST | `/ctl/config/bootstrap/generate-secrets` | regenerate bootstrap secrets |
| POST | `/ctl/config/kill/master`, `/kill/all` | kill switches |
| POST | `/ctl/config/emergency-unlock` | isolated recovery |
| POST | `/ctl/config/secrets/rotate` | rotate target user/org |
| PATCH | `/ctl/config/secrets/schedule` | schedule / silent-re-auth toggles |
| GET | `/ctl/config/secrets/rotation-status` | per-user countdowns + sources |
| GET | `/ctl/config/audit` | audit log |
| GET | `/ctl/config/health`, `/ctl/config/stream` | health + SSE |
| POST | `/api/v1/auth/silent-refresh` | silent re-auth (public server) |
| GET | `/api/v1/auth/rotation-notice` | pending-rotation probe |
| GET/POST | `/api/v1/ui/snapshot(/restore)` | UI state snapshot / restore |
| GET | `/api/v1/config/bootstrap-status`, `/stream` | public feature gating + SSE |

The public API never exposes config values or secrets — booleans only.

## 8. Secrets at rest & in transit

* RuntimeConfig secrets are encrypted with a **MultiFernet ring**
  (`BOOTSTRAP_FERNET_KEY` first key; previous keys appended via
  `FERNET_PREVIOUS_KEYS`), stored in `value_enc`, never returned to clients —
  only `…last4` masks.
* Bootstrap file: 0600, atomic `tmp + fsync + os.replace` writes, gitignored.
* Per-user envelopes: encrypted at rest, `sha256[:12]` fingerprints only in
  logs, audit and UI.

## 9. Operational acceptance checklist

The following items are validation criteria. They are not a record of tests
executed for this package.

* dormant boot → setup wizard → activation
* every toggle changes live behaviour (503 bodies, Retry-After)
* master kill / full shutdown / emergency unlock / granular isolation
  (each surface switch — including `registration` — flips its enforcement
  point in the middleware chain on the next request)
* rotation at verified local 00:00; spoofed device clock ignored;
  independent timezones; grace-window verification
* silent refresh + snapshot save/restore; drafts and holds survive
* audit rows for toggles, keys, kills, rotations; Celery guards respect
  switches; Redis invalidation heals across all services
