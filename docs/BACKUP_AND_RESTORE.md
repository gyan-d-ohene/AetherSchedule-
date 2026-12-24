# Backup and Restore Procedures

> **V5 NOTE — Operator console retired.** The `/ctl/*` control plane, the separate
> control server (`config.control_settings` / `config.control_wsgi`) and the React console
> were consolidated into the hardened **Django administrator panel**
> (`apps.control.admin_site`, mounted at `DJANGO_ADMIN_URL`). Any section below describing
> `/ctl/…` routes or the console host describes the pre-V5 architecture and is retained for
> historical reference only.

## Scope

This document defines the backup and recovery procedures for an AetherSchedule deployment using the supplied Docker Compose stack. Validate the commands and storage paths against the actual deployment before scheduling them.

## 1. Data and configuration assets

| Asset | Default location | Backup requirement |
| --- | --- | --- |
| PostgreSQL data | `postgres-data` volume | Required. Use the supplied `pg_dump` custom-format script or an approved database backup service. |
| Bootstrap configuration | `/data/aether/bootstrap.json` | Required. Contains startup credentials and cryptographic material; store encrypted and restrict access. |
| Uploaded files and generated reports | `/app/var` (`var-data` volume) | Back up when the deployment requires retention of uploaded content or generated artifacts. These files are not recreated by a database restore. |
| Redis data | `redis-data` volume | Usually reconstructible from application state; include it only if the deployment's recovery objectives require preservation of transient cache, lock, or queue state. |

PostgreSQL is the authoritative store for relational application records. It is not the sole storage location for every deployment asset: the bootstrap file and any required files in `/app/var` must be backed up separately.

## 2. Create a database backup

The script `scripts/pg_backup.sh` creates a PostgreSQL custom-format dump. Its default destination is `./backups` and its default retention period is 14 days.

```bash
# Run from the Compose project directory.
# Ensure POSTGRES_PASSWORD and any connection overrides are available.
scripts/pg_backup.sh ./backups 14
```

The script uses `docker compose exec` when the PostgreSQL service is healthy. Otherwise, it attempts a direct connection using the `POSTGRES_*` environment variables. A successful command reports the output file and size. Configure monitoring to alert when the expected backup is absent or unexpectedly small.

For scheduled backups, use the deployment's secret manager or a protected environment file to provide the connection values. Do not place plaintext passwords or exported bootstrap secrets directly in a world-readable crontab, shell history, or log file.

After creation, verify the archive structure:

```bash
pg_restore --list ./backups/aether-YYYYMMDD-HHMMSS.dump | head
```

Copy completed backups to an access-controlled off-host or object-storage destination. Apply encryption at rest, retention, and deletion controls consistent with the deployment's recovery objectives.

## 3. Restore a database backup

> **Destructive operation:** `scripts/pg_restore.sh` drops and recreates the `public` schema in the target database before restoring the dump. All current objects and data in that schema are removed. Confirm the database name and backup file before proceeding.

The script requires an interactive confirmation. The `--yes` option bypasses the prompt and should only be used in an explicitly approved, automated recovery procedure.

```bash
scripts/pg_restore.sh ./backups/aether-YYYYMMDD-HHMMSS.dump
```

Recovery procedure:

1. Declare a maintenance window and prevent new booking or administrative writes. Use the approved maintenance controls or stop the application and worker services.
2. Confirm that the target PostgreSQL database is the intended recovery target.
3. Run the restore script and retain its output in the incident record.
4. Start or restart the application services. The container entrypoint runs migrations under a PostgreSQL advisory lock.
5. Verify `/healthz`, the scheduling-engine health endpoint, operator-console access, representative booking reads, and audit history.
6. Restore the `/app/var` data and bootstrap configuration from their separately protected backups where required.
7. Keep public traffic disabled until data integrity and external-provider connectivity have been checked.
8. Reopen the affected surfaces and record the recovery completion time.

The restore script does not run Django migrations or system activation. Its post-restore output lists the relevant follow-up commands.

## 4. Restore verification exercise

Perform a restore exercise at the interval required by the deployment's recovery policy. Use an isolated scratch database or staging environment rather than overwriting production data.

At minimum, verify:

- PostgreSQL archive integrity and migration compatibility;
- expected row counts for organizations, users, bookings, and related records;
- application health and operator-console authentication;
- representative booking-page and calendar-feed behavior;
- audit record availability and configured retention behavior;
- presence and readability of separately backed-up files;
- bootstrap-store access and secret decryption.

Record the backup identifier, restore target, execution time, verification results, and any corrective actions.

## 5. Bootstrap-store recovery

The bootstrap store is normally located at `/data/aether/bootstrap.json`. Protect it as a credential-bearing secret file. If it is lost, recover it from the deployment's approved secret backup or regenerate the bootstrap values through the documented provisioning process.

If the bootstrap values and the corresponding secret-manager records are both unavailable, the boot guard may prevent services from starting. Do not copy secrets from an untrusted or unknown backup. After recovery, rotate database credentials and application secrets according to the incident-response procedure, then verify that stored encrypted values remain readable through the configured MultiFernet key ring.
