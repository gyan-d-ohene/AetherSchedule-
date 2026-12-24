# AetherSchedule — Security Hardening Change Record

This change record summarizes the security changes carried into this source package. It is based on static inspection of the supplied repository and does not certify that all defects have been found or that the application is ready for production deployment.

## Changes

1. **Method-aware developer API scopes**
   - Routes that declare a `read:<resource>` scope now require `write:<resource>` for POST, PUT, PATCH and DELETE requests.
   - Read access remains available to credentials with the corresponding write scope, consistent with the existing scope registry.

2. **Human-only lottery eligibility fails closed**
   - Unverified entrants are rejected instead of being reclassified as agents and then included in the draw.
   - Agent passport attestation is no longer treated as proof that a principal is human. The repository has no distinct verifiable human-personhood record, so the personhood helper currently returns false. Human-only rounds therefore cannot accept entrants until a real verification mechanism is implemented.

3. **Lottery ticket privacy**
   - Public ticket identifiers are now random opaque values instead of predictable hashes derived from entrant identifiers and a published commitment. This reduces dictionary-guessing exposure.

4. **Agent identity tenant isolation**
   - Booking guard identity resolution now requires the DID to belong to the authenticated organization and mode, and excludes revoked identities.

5. **Aether X destructive-action confirmation**
   - Blocking a time window now produces a confirmation card rather than immediately mutating availability.
   - Block-time-window execution is handled only by the confirmed-action executor.
   - Confirmation payloads must exactly match the latest pending confirmation stored for the same chat session, user and organization. The pending card is consumed atomically to prevent replay.

6. **Production host validation**
   - The public Django application now refuses to start in production mode when `ALLOWED_HOSTS` is empty or contains the wildcard `*`.
   - The separate control-plane settings module derives its allowed hosts from `CONTROL_HOST` and the configured extra hosts.

## Validation performed

- Python source AST parsing: passed for all Python files under backend, engine, shared, scripts and SDK.
- Python bytecode compilation: passed for those trees.
- Full Django tests, database-backed smoke tests, frontend typechecks and production builds were not run because the archive environment does not include Django, configured PostgreSQL/Redis services, or installed frontend dependencies.

## Important remaining limitation

A comprehensive guarantee that there are no remaining bugs is not possible from static inspection alone. Run the project's full test suite, migrations, integration tests, frontend builds and deployment-specific security checks before production use. The human-personhood feature requires a separately designed and audited verification system before human-only lottery functionality can be enabled.
