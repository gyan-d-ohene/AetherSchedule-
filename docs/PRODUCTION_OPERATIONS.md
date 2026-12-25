# Production Operations Runbook

> **V1 NOTE — Operator console retired.** The `/ctl/*` control plane, the separate
> control server (`config.control_settings` / `config.control_wsgi`) and the React console
> were consolidated into the hardened **Django administrator panel**
> (`apps.control.admin_site`, mounted at `DJANGO_ADMIN_URL`). Any section below describing
> `/ctl/…` routes or the console host describes the pre-V1 architecture and is retained for
> historical reference only.

## Service map

| Service | Role | Probe |
| --- | --- | --- |
| nginx | Edge proxy for public and control-plane virtual hosts, rate limits, and client-IP handling | `GET /` (public vhost) |
| django | System of record API + admin | `GET /healthz` |
| fastapi | Scheduling engine (slots/holds/bookings/SSE) | `GET /api/v1/sched/healthz` |
| control | Operator console backend | `GET /ctl/healthz` |
| celery-worker | Outbox, reminders, waitlist, webhooks, retention, reports | `celery -A config inspect ping` (compose healthcheck) |
| celery-beat | Schedules the sweeps | process check |
| postgres / redis | Datastore / cache-locks-broker | image healthchecks |

The supplied application containers are configured to run as non-root
users (engine UID 10001; Django, control-plane, and Celery UID 1000). Compose
health checks include startup grace periods; verify the effective container
UIDs and health state in the target environment.

## Routine operational checks

1. **Service health**: review the control-plane Health and Overview views
   for database, Redis, engine, worker, API-volume, authentication-failure,
   and security-event indicators.
2. **Backups**: confirm that the scheduled database backup completed,
   validate its archive, and verify off-host replication according to the
   recovery policy (see `BACKUP_AND_RESTORE.md`).
3. **Webhook delivery failures**: inspect dead-letter deliveries in the
   developer-platform console. Retry only after correcting the endpoint or
   destination configuration; disable endpoints that should no longer receive
   events.
4. **API-key anomalies**: review `ApiKeyAnomaly` records for request-volume
   changes, unexpected source locations, and elevated error rates.

## Runtime controls and service isolation

- Master kill + KILL_ALL + 10 per-surface switches (public, host app, API,
  console, admin, webhooks, workers, payments, notifications, registration).
- Propagation: configuration changes are persisted in PostgreSQL, advance a
  version, and publish a Redis `config:changed` notification. Consumers
  reconcile the configuration version; verify propagation in the target
  deployment.
- `emergency-unlock` is a separate, rate-limited recovery path that uses the
  shared client-IP extraction logic. Confirm its behavior during a staging
  recovery exercise before relying on it operationally.

## Scheduled jobs (Celery beat)

| Job | Purpose |
| --- | --- |
| outbox consumer | Delivers emails/notifications from the transactional outbox |
| booking reminders + workflow sweep | reminder_24h/1h, follow-ups, no-show recovery (WorkflowRun rows) |
| waitlist sweep | promotes entries with signed, expiring offers |
| hold expiry sweep | cancels expired holds/pending_payment |
| series expand | RRULE expansion (bounded at 1000 occurrences) |
| webhook delivery + retries | HMAC-signed deliveries with backoff + DLQ |
| scheduled reports | croniter-parsed schedule produces CSV or JSON output |
| anomaly scan | API key abuse detection |
| retention prune (03:30) | org-configurable audit/data retention |
| JWT key rotation | retire 30d / revoke 90d |
| midnight secret rotation | per-user rotation based on the configured local-time boundary, with a grace window |

## Incident checklist

1. **Detect**: health endpoints, worker pings, error-rate in Overview,
   status incidents.
2. **Mitigate**: close affected surfaces via kill switches (instant);
   investigate logs with `X-Request-ID` correlation (structured JSON logs,
   10MB×7 rotation).
3. **Service-specific response**: for database failures, inspect PostgreSQL
   health, storage, and connection limits. For Redis failures, assess the
   impact on caching, locks, and rate limiting; use the relevant maintenance
   controls where booking coordination is degraded. For worker failures,
   inspect `celery inspect ping`, queue depth, and task retry state before
   restarting workers.
4. **Communicate**: record a `StatusIncident` (severity, components) — it
   surfaces on the public status endpoints; add a `MaintenanceWindow` for
   planned work.
5. **Recover**: restore services in order (postgres → redis → django/fastapi
   → workers → nginx); verify `healthz` everywhere before reopening surfaces.
6. **Review**: export the audit trail for the window; file follow-ups in the
   backlog (docs/IMPLEMENTATION_BACKLOG.md).

## Retention & rotation

- Org-configurable audit/data retention enforced by the daily prune task.
- Log rotation: 10MB × 7 files (structured JSON in production).
- JWT signing keys: new key per rotation, retire after 30 days, revoke after
  90 (legacy static-secret tokens verify until the operator rotates them off).

## Scaling notes

- Django/gunicorn: scale `--workers/--threads` to CPU; CONN_MAX_AGE=60 keeps
  per-worker connections bounded.
- Engine: uvicorn workers × 2 default; slot reads can move to an optional
  read replica (`REPLICA_DSN`) — writes and all other routes stay on primary.
- PostgreSQL: exclusion constraints enforce booking conflicts. Evaluate
  vertical scaling and read replicas before considering a sharded booking
  model.
- Redis: `maxmemory 256mb allkeys-lru` default; rate-limit and lock keys are
  short-lived by design.

## Query performance baseline

Run `EXPLAIN (ANALYZE, BUFFERS)` for the ten hottest queries
(bookings-by-host range, org calendar range, slots-by-event-type, waitlist
lookup, ApiRequestLog rollups, audit export, customers aggregation,
devplatform usage hour, webhook delivery pending, staff shifts range) after
schema changes and record timings here. Alert on access-profile or entitlement regressions.
