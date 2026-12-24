# Documentation Index

This directory contains the technical, operational, API, security, and user documentation for AetherSchedule V4. The repository source and the live OpenAPI documents are authoritative for implementation details. Provider behavior, network exposure, entitlements, and enabled features can vary by deployment configuration.

## Documentation conventions

- **Implemented** describes behavior present in the source tree; validate runtime-dependent behavior in the target deployment.
- **Planned** or **not started** describes work that is not part of the delivered implementation.
- **Historical** refers to prior release behavior and is not a statement about the current package's test status.
- A command is an example unless it explicitly identifies a required deployment procedure. Replace example hostnames, account names, and paths before execution.
- A security control described here is not a substitute for deployment-specific testing, monitoring, and operational review.

## Engineering and operations

- [Architecture](ARCHITECTURE.md) — service responsibilities, persistence model, and repository structure.
- [Security](SECURITY.md) — identity, session management, authorization, tenant isolation, and security controls.
- [Deployment](DEPLOYMENT.md) — initial deployment and runtime configuration.
- [Environment variables](ENVIRONMENT_VARIABLES.md) — bootstrap, Compose, and runtime settings.
- [Environment control plane](ENVCONTROL.md) — configuration storage, propagation, and emergency controls.
- [Production operations](PRODUCTION_OPERATIONS.md) — service checks, routine operations, and incident handling.
- [Backup and restore](BACKUP_AND_RESTORE.md) — database backup and recovery procedures.
- [Migration guide](MIGRATION_GUIDE.md) — schema migration and release upgrade procedures.
- [Release notes](RELEASE_NOTES.md) — release changes and compatibility considerations.
- [Repository audit](REPOSITORY_AUDIT.md) — static review findings and tracked follow-up.
- [Implementation backlog](IMPLEMENTATION_BACKLOG.md) — implementation status and acceptance criteria.

## APIs and integrations

- [API documentation](API_DOCUMENTATION.md) — API surfaces and protocol conventions.
- [API contracts](CONTRACTS.md) — endpoint-level request and response contracts.
- [Developer guide](DEVELOPER_GUIDE.md) — first API calls and SDK examples.
- [Developer platform](DEVELOPER_PLATFORM.md) — credentials, OAuth, webhooks, MCP, and usage metering.
- [Integrations](INTEGRATIONS.md) — calendar, identity, messaging, and external provider configuration.
- [Open-source inventory](OPEN_SOURCE_INVENTORY.md) — runtime dependencies and licensing information.

## Product and administration

- [Customer guide](CUSTOMER_GUIDE.md) — booking and customer account workflows.
- [Business guide](BUSINESS_GUIDE.md) — organization setup and scheduling operations.
- [Staff guide](STAFF_GUIDE.md) — shifts, leave, tasks, and handover workflows.
- [Administrator guide](ADMINISTRATOR_GUIDE.md) — operator console and administrative access.
- [Aether 2050](AIPROOF_2050.md) — agent identity and policy features, including implementation limitations.
