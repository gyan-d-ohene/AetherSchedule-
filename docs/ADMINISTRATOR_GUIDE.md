# Platform Administration Guide (V1 — Django administrator panel)

## Purpose and boundary

Since V1, ALL platform administration lives in the hardened Django administrator panel
(`apps.control.admin_site`, mounted at `DJANGO_ADMIN_URL`, default `django-admin/`). The
separate operator console and its `/ctl/*` JWT realm are retired: there is one admin site,
one auth realm (Django sessions), and one audit trail.

Access is granted to accounts with `is_staff` or `is_platform_admin`; the role model below
(superadmin / operator) scopes every custom view server-side. Set `ADMIN_IP_ALLOWLIST` to
restrict the panel by client IP/CIDR (defaults to loopback + private ranges — always put the
panel behind your reverse proxy and TLS). Customer API tokens are never accepted by admin
views, and admin sessions never authenticate the public API.

## 1. Authentication and authorization

Operator sign-in requires an email address, password, and confirmed TOTP enrollment. Failed attempts are rate-limited and recorded. Operators are represented by user records with the platform-administrator flag and a confirmed TOTP secret.

The supported operator roles are `superadmin` and `operator`. The role-to-scope mapping includes permissions for user, organization, environment, security, developer-platform, AI-approval, and marketplace operations. Authorization is enforced by backend endpoint guards; console navigation is not an authorization boundary.

The `CONTROL_IP_ALLOWLIST` setting restricts access by client IP or CIDR. Configure the allowlist together with the trusted-proxy policy and Nginx real-IP configuration. The control-plane routes also apply login rate limits and restrictive cache, indexing, and content-security headers.

## 2. Initial activation

A new installation starts in a dormant state. Public application surfaces remain unavailable until system activation; the operator setup interface remains available for initialization.

1. Run `scripts/bootstrap_setup.py` on the deployment host to create the bootstrap store and generate the one-time setup token.
2. Start the Compose stack and wait for the control-plane and datastore health checks.
3. Sign in to the operator console and open Setup & Bootstrap.
4. Submit the one-time setup token and complete system activation.
5. Create the required operator accounts and assign the minimum necessary roles.
6. Verify configuration propagation and service health before enabling public traffic.

Runtime configuration and kill-switch endpoints are exposed under `/ctl/config/*`. Changes are persisted and propagated to subscribed services; verify their application through health checks and representative requests.

## 3. Console areas

| Area | Administrative function |
| --- | --- |
| Overview | Platform metrics and recent operational events. |
| Users | User search, account status, session revocation, and supported bulk operations. |
| Organizations | Organization review, status changes, and deletion subject to the required scope and confirmation. |
| Teams and bookings | Cross-organization inspection within the operator's assigned scope. |
| Reports | Saved report definitions and CSV/JSON generation. |
| Audit | Platform audit search and export. |
| Security | Authentication failures, security events, and credential/session actions. |
| AI | Operator AI sessions and proposal review; approval of higher-risk proposals requires step-up authentication. |
| Developer platform | Application, API-key, webhook, connector, and incident review. |
| Health | Database, Redis, engine, and worker health probes. |
| Operators | Operator account and role management. Role changes revoke active sessions. |
| Settings and runtime configuration | Masked secret display, write-only secret replacement, provider connectivity checks, configuration controls, and kill switches. |

## 4. Privileged-operation requirements

- Confirm the target and scope before executing a destructive or cross-organization operation.
- Use the narrowest operator role that supports the required task.
- Review the audit record after sensitive account, organization, credential, or configuration changes.
- Treat impersonation as a restricted support function. It is superadmin-only, feature-flagged, time-bound, session-bound, and audited.
- Keep the emergency-unlock procedure separate from routine configuration changes. It is rate-limited and designed to remain available when the global shutdown control is active.
- Enforce the absolute session cap configured by `CONTROL_SESSION_MAX_HOURS` (default: eight hours). Refresh-token rotation and reuse detection apply to operator sessions.

## 5. Operational references

Use `PRODUCTION_OPERATIONS.md` for health checks and incident procedures, `BACKUP_AND_RESTORE.md` for recovery operations, `DEPLOYMENT.md` for deployment configuration, and `SECURITY.md` for the platform security model and known limitations.
