# AetherSchedule V4 — Repository Engineering Review

## 1. Purpose and scope

This document records source-level observations for the V4 package. It is an
engineering review, not a penetration-test report, certification, or statement
that the repository contains no defects. Findings describe code paths visible in
the repository at the time of review; behavior that depends on PostgreSQL,
Redis, external providers, container networking, or browser execution requires
runtime validation.

The review covers the Django application, FastAPI scheduling engine, shared
Python modules, React applications, SDKs, CLI, infrastructure templates,
management commands, and operational scripts. The repository does not include
Git history in this delivery archive, so commit provenance and change authorship
cannot be independently assessed from this package.

## 2. System structure

| Component | Primary responsibility |
|---|---|
| `backend/` | Django system of record, identity, organizations, authorization, booking metadata, audit, integrations, operator APIs, and migrations. |
| `engine/` | FastAPI scheduling service, availability calculation, slot selection, booking execution, holds, and concurrency coordination. |
| `shared/` | Cross-service contracts, SQLAlchemy table metadata, JWT utilities, runtime configuration, network helpers, timezone resolution, and secret rotation. |
| `frontend/` | Customer-facing React application and organization workspaces. |
| `console/` | Separate operator-console frontend. |
| `sdk/`, `cli/` | Python and TypeScript client libraries and command-line interface. |
| `infra/`, `scripts/` | Nginx templates, Compose configuration, bootstrap, database backup/restore, smoke tests, and operational utilities. |
| `docs/` | Architecture, security, deployment, API, integration, user, and operations documentation. |

Django owns schema migrations. The scheduling engine accesses shared tables
through SQLAlchemy metadata and uses the same PostgreSQL database. Redis is
used for caching, distributed coordination, rate-limit state, pub/sub, and
Celery transport.

## 3. Security-relevant controls observed in source

The following controls are implemented in the reviewed source. Their presence
does not replace deployment-specific testing:

- **Booking concurrency:** Redis locks coordinate booking attempts, while
  PostgreSQL exclusion constraints provide a database-level conflict check.
  Idempotency handling is present on the booking path.
- **Session management:** access and refresh credentials are associated with
  session records; refresh rotation and reuse detection are implemented.
- **Operator isolation:** the control plane uses a separate URL configuration
  and token type. Operator authentication includes TOTP and configurable IP
  restrictions.
- **Outbound webhook validation:** URLs are checked during configuration and
  before delivery; private and special-use network targets are rejected by the
  shared validation path.
- **Developer credential authorization:** read and write scope checks are
  method-aware on the hardened developer API paths. The V4 package also
  rejects the internal wildcard scope when customer-managed API keys or OAuth
  applications submit scope lists.
- **Agent identity binding:** agent identity resolution is constrained by
  organization and active-state checks on the reviewed booking guard path.
- **Human-only lottery policy:** the current personhood helper fails closed;
  unverified entrants are rejected because the repository does not provide an
  independent human-verification mechanism.
- **Aether X confirmations:** consequential actions require server-side
  confirmation state; a client-supplied confirmation flag alone is not treated
  as sufficient evidence of approval.
- **Runtime configuration:** configuration mutations are versioned and
  published through the shared runtime-config mechanism. Services and clients
  must still be checked for propagation in the target deployment.

## 4. V4 source and documentation changes

This package includes the following compatibility and documentation changes:

1. The developer API uses the canonical `Standard` access-profile label.
   Historical organization and API-key identifiers are resolved at the
   application boundary; existing database rows are not rewritten.
2. New organization records default to `standard`. Migration
   `orgs.0006_standard_access_profile_default` updates the model default and
   choices without altering existing organization values.
3. Externally registered API credentials cannot request the internal `*`
   wildcard scope. Internal authorization code can still recognize a wildcard
   grant if a trusted credential is assigned one through a controlled path.
4. Error responses and API documentation describe feature availability and
   configured limits without commercial upgrade instructions.
5. Product documentation no longer makes perpetual or universal pricing
   claims. The legacy pricing-catalogue model is retained for compatibility
   and deactivated by the seed command; it is not the current entitlement
   source.
6. Aether 2050 documentation distinguishes implemented mechanisms from
   external dependencies and explicitly describes personhood, escrow, and
   audit-chain limitations.

## 5. Known limitations and operational dependencies

- **Human verification:** no independent provider currently establishes
  human personhood. Human-only lottery rounds therefore fail closed.
- **Wallets and escrow:** Aether 2050 balances are internal accounting units;
  the wallet does not itself integrate with a bank or fiat settlement rail.
- **Audit chain:** hash chaining provides tamper evidence, not protection
  against a privileged database operator who can rewrite and recompute the
  chain. Independent anchoring is not implemented here.
- **Payments:** payment-related fields and records exist, but the current
  booking engine does not initiate payment collection from `requires_payment`.
  Checkout, payment-ledger routes, and the Paystack webhook are not exposed by
  the current integration API. Do not enable payment-required event types until
  the end-to-end workflow is implemented and tested.
- **TLS and infrastructure:** certificates, reverse-proxy trust boundaries,
  DNS, SMTP, monitoring, and backup storage must be configured and validated
  by the deployment operator.
- **Provider integrations:** calendar, messaging, video, CRM, identity, and AI
  features depend on valid provider credentials, scopes, quotas, and provider
  availability.
- **Legacy entitlement data:** older `free`, `pro`, `business`, `scale`,
  `power`, and `enterprise` identifiers remain in selected compatibility
  paths. They are not published pricing tiers in this V4 package.

## 6. Validation requirements

A syntax compilation pass is not an application test. A release candidate
should be validated with:

- Django system checks and migration-state checks against the configured
  settings modules;
- database-backed unit and integration tests for authorization, tenant
  isolation, booking conflicts, idempotency, and transaction rollback;
- Redis-backed tests for rate limits, locks, pub/sub, expiry, and task retry;
- FastAPI tests against the configured PostgreSQL schema;
- frontend, console, and SDK type checks and production builds;
- browser end-to-end tests for customer, organization, and operator workflows;
- container image, dependency, TLS, backup/restore, and deployment security
  checks.

The delivery summary must state which checks were actually executed. Do not
interpret this document as a claim that all vulnerabilities or defects have
been eliminated.
