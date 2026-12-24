# Migration and Upgrade Guide

## Scope

This guide covers upgrades of an existing AetherSchedule deployment to the V4 source package, database-migration policy, and recovery considerations. Back up the database, bootstrap store, and required file volumes before applying any release.

## 1. V4 compatibility changes

The V4 package standardizes the application-facing organization and developer access-profile name as `Standard`. Historical values remain in existing database records for backward compatibility and are normalized by the entitlement resolver at the application boundary.

The package includes migration `orgs.0006_standard_access_profile_default`, which updates the organization model's choices and default for newly created rows. It does not rewrite existing organization plan values. The application does not expose a public pricing catalogue through the current public-site API; legacy pricing records are deactivated by the seed command.

No database-wide rewrite of legacy plan identifiers is required for this compatibility change. Review the current behavior in `backend/core/entitlements.py` and `backend/apps/devplatform/plans.py` before introducing additional entitlement or commercial logic.

## 2. Upgrade procedure

1. **Review the target release.** Read `RELEASE_NOTES.md`, `SECURITY.md`, `ENVIRONMENT_VARIABLES.md`, and the release-specific change record.
2. **Create backups.** Back up PostgreSQL, `/data/aether/bootstrap.json`, and any required files in the `/app/var` volume. See `BACKUP_AND_RESTORE.md`.
3. **Record the current deployment.** Capture the Compose configuration, image tags, migration state, runtime configuration version, and provider connectivity status.
4. **Deploy the source.** Pull or unpack the target source package and rebuild the application images:

   ```bash
   docker compose build
   docker compose up -d
   ```

5. **Monitor migrations.** Backend entrypoints execute Django migrations under a PostgreSQL advisory lock. Review service logs and confirm that migrations complete without errors.
6. **Verify application health.** Check the Django, scheduling-engine, control-plane, PostgreSQL, Redis, and worker health indicators.
7. **Verify operational flows.** Exercise authentication, organization access, availability reads, booking creation, cancellation or rescheduling, notifications, and operator-console access in a controlled environment.
8. **Reopen traffic.** Resume public traffic only after the deployment checks and the release-specific acceptance criteria pass.

## 3. Historical 4.0-to-4.1 migration notes

The earlier 4.1 release introduced the Staff workspace and its additive database tables: `staff_shifts`, `staff_leave_requests`, `staff_tasks`, and `staff_handover_notes`. It also introduced non-root backend container execution and stricter production boot guards.

Deployments upgrading from a release predating those changes must account for the following:

- Ensure the `/data/aether` directory is accessible to the backend container user (UID 1000) when it is bind-mounted from the host.
- A bootstrap file created by a privileged host user should retain restrictive permissions and group access appropriate to UID/GID 1000.
- `DEBUG` must be explicitly configured for development; production boots must use `DEBUG=0`, non-default secrets, a valid `FERNET_KEY`, and a non-wildcard `ALLOWED_HOSTS` value.
- Clients must use the supported refresh-token flow. Session-less legacy access tokens are not sufficient for silent refresh.
- Configure `NANGO_WEBHOOK_SECRET` before enabling the Nango webhook receiver; unsigned webhook requests are rejected.

These are historical migration notes. Confirm the actual source and database state of the deployment before applying them.

## 4. Migration policy

- Treat migrations as additive by default. Destructive schema changes require an explicitly documented multi-release migration plan.
- Never edit a migration that has been applied to a shared or production database. Create a new migration instead.
- Review generated migrations for data-loss operations, table locks, indexes, nullability changes, and default-value behavior.
- Run `python manage.py makemigrations --check --dry-run` and `python manage.py migrate --plan` against the intended settings module before release.
- The public and control-plane settings modules must be checked independently where they use separate Django configurations.
- Validate migrations against the supported PostgreSQL version and a restored copy of representative data.

## 5. Rollback considerations

A code rollback is safe only when the older application version is compatible with the database schema and persisted data written by the newer version. The V4 standard-profile migration is additive and does not rewrite existing organization identifiers, but this does not imply that every future migration is backward-compatible.

Before rolling back:

1. Stop writes or place the deployment in maintenance mode.
2. Review the target version's migration compatibility.
3. Restore the database from the pre-upgrade backup if a schema or data rollback is required.
4. Restore corresponding file-volume and bootstrap assets where necessary.
5. Start the previous application version and validate health, authentication, and booking operations.

Runtime configuration changes are audited. Use the operator console's configuration history to identify changes that may need to be reverted; do not assume that restoring the database automatically restores external provider state.
