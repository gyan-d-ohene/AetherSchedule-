# Deployment Guide

> **V5 NOTE — Operator console retired.** The `/ctl/*` control plane, the separate
> control server (`config.control_settings` / `config.control_wsgi`) and the React console
> were consolidated into the hardened **Django administrator panel**
> (`apps.control.admin_site`, mounted at `DJANGO_ADMIN_URL`). Any section below describing
> `/ctl/…` routes or the console host describes the pre-V5 architecture and is retained for
> historical reference only.

## 1. Scope and prerequisites

This guide describes a single-host Docker Compose deployment. Multi-host, managed Kubernetes, managed database, and external secret-manager deployments require an equivalent service topology and security review.

Minimum starting resources are approximately 2 vCPU and 4 GB RAM. For sustained production traffic, begin with at least 4 vCPU and 8 GB RAM, then size from measured CPU, memory, database, and queue utilization. These figures are planning estimates, not capacity guarantees.

Required software and services:

- Linux host with Docker Engine and Docker Compose v2;
- persistent storage for PostgreSQL, the bootstrap store, and required application files;
- DNS records for the public application and operator console when using custom hostnames;
- an SMTP provider and any external integration credentials required by the deployment;
- TLS termination at Nginx or a trusted external load balancer before public production use.

## 2. Initial provisioning

The supplied Compose workflow obtains startup secrets from the bootstrap store. It does not require a repository-level `.env` file. The following commands assume Bash and a fresh deployment.

```bash
unzip AetherSchedule_V4_Professional.zip
cd AetherSchedule_V4_Professional

# Create the bootstrap store and generate a one-time setup token.
python3 scripts/bootstrap_setup.py \
  --postgres-host postgres \
  --redis-url redis://redis:6379/0 \
  --console-origin https://admin.example.com

# Export Compose-time values into the current shell.
set -a
. <(python3 scripts/bootstrap_setup.py --export)
set +a

# Build and start the application services.
docker compose up -d --build

# Complete initial activation through the operator console, or use the
# documented activation management command where an approved headless
# provisioning procedure is in place.
```

The setup token is a one-time credential. Deliver it to the authorized operator through a protected channel, consume it during activation, and do not store it in shell history, build logs, or shared documents.

After activation, create operator and Django staff accounts using the supplied management commands where required:

```bash
docker compose exec django python manage.py create_operator \
  --email ops@example.com --name "Platform Operations"

docker compose exec django python manage.py create_admin \
  --email backoffice@example.com --name "Back-office Administrator"
```

The operator and Django staff roles are separate. An operator account is used for the restricted control plane; a Django staff account is used for the Django administration surface. Assign each account only the permissions required for its operational purpose.

## 3. Compose configuration and secret precedence

`POSTGRES_PASSWORD` is required during Compose interpolation. Generate it through the bootstrap process and export it before invoking Compose. The bootstrap store also contains startup secrets and connection settings used by the application entrypoints.

Configuration precedence is:

1. Explicit process environment variables;
2. Bootstrap-store values loaded by the service entrypoint;
3. Application defaults, where a default is supported.

The database-backed runtime configuration service supplies mutable provider settings and operational controls after startup. Runtime configuration should not be confused with a dotenv file, even where the console uses the label `.env Dashboard`.

Set deployment-specific values such as `SITE_URL`, `FRONTEND_URL`, `ALLOWED_HOSTS`, SMTP settings, control-plane hostname, trusted proxy behavior, and provider credentials before exposing the system. See `ENVIRONMENT_VARIABLES.md` for the principal configuration names and `SECURITY.md` for the boot guard requirements.

## 4. Service startup and health verification

The Compose stack starts PostgreSQL and Redis first. Application entrypoints wait for dependencies, run Django migrations under a PostgreSQL advisory lock, optionally seed non-user reference data when `SEED_ON_BOOT=1`, and then start the application or worker process. The scheduling engine runs as a non-root container user; backend and control-plane containers also use non-root execution.

Check the deployment after startup:

```bash
curl -fsS http://localhost:8080/healthz
curl -fsS http://localhost:8000/api/v1/sched/healthz
curl -fsS http://localhost:8443/ctl/healthz \
  -H 'Host: admin.example.com'
docker compose ps
```

The default `HTTP_PORT` and `CONTROL_PORT` publish Nginx container port 80 on host ports 8080 and 8443 respectively. The default control port is **not HTTPS merely because the host port is 8443**. Do not expose either HTTP endpoint directly to the public internet without TLS termination and an appropriate network policy.

## 5. TLS and host routing

The supplied Nginx templates contain TLS server blocks that are disabled until certificates and key paths are provisioned. Enable TLS by configuring certificate material, mounting it read-only into the Nginx container, enabling the corresponding 443 server block and HSTS policy, and publishing port 443.

For production, use a certificate issued by a trusted certificate authority. A self-signed certificate is suitable only for controlled development or staging environments. An external load balancer may terminate TLS if it is trusted, correctly configured, and the application receives sanitized client-IP and forwarded-protocol headers.

The operator console should use a dedicated hostname, configured through `CONTROL_HOST`. Restrict access with `CONTROL_IP_ALLOWLIST` and a network policy appropriate to the administrative environment. Avoid exposing the control-plane host through public navigation or DNS wildcard rules.

For custom organization booking domains, configure the corresponding `CUSTOM_DOMAINS` value in the edge environment and point the DNS records to the deployment. Register the domain in the organization branding settings. Validate both the HTTP `Host` routing and the HTTPS certificate for each custom domain.

## 6. Production configuration checklist

Before enabling production traffic:

- Set `DEBUG=0`, a non-default `SECRET_KEY`, `JWT_SECRET`, and `FERNET_KEY`, and a non-wildcard `ALLOWED_HOSTS` value.
- Configure TLS and verify secure-cookie behavior, HSTS, proxy headers, and certificate renewal.
- Replace the development Mailpit SMTP target with a production SMTP provider and verify delivery and bounce/error handling.
- Configure a dedicated control hostname, `CONTROL_IP_ALLOWLIST`, operator TOTP enrollment, and least-privilege roles.
- Configure external providers only when their credentials and webhook secrets are available. Verify OAuth callback URLs and webhook signature validation.
- Review `SEED_ON_BOOT`; the seed command creates non-user reference data and deactivates legacy pricing-catalogue rows. It does not create customer accounts or bookings.
- Configure encrypted off-host backups and perform a restore exercise before launch. See `BACKUP_AND_RESTORE.md`.
- Centralize structured logs and correlate requests using `X-Request-ID`. Configure monitoring for database health, queue depth, webhook delivery failures, rate-limit events, and storage capacity.
- Rotate all bootstrap and provider credentials after initial provisioning when required by the deployment's security policy.

## 7. Backup and recovery

Use `scripts/pg_backup.sh` for PostgreSQL custom-format backups and `scripts/pg_restore.sh` for restore. The restore script drops and recreates the target database's `public` schema; it is destructive and requires explicit confirmation unless `--yes` is supplied. Back up the bootstrap store and required files in `/app/var` separately.

The backup script defaults to a 14-day retention period. Configure the schedule, destination, encryption, and off-host replication according to the deployment's recovery-point and recovery-time objectives. A scheduled dump is not a verified backup until a restore test has succeeded.

## 8. Version and compatibility notes

The backend entrypoint applies migrations automatically on container startup. Review `MIGRATION_GUIDE.md` and the release notes before upgrading. Confirm that any database schema changes are compatible with the intended rollback version; do not assume every migration is backward-compatible.
