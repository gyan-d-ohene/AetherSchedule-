-- AetherSchedule — fresh-volume bootstrap for the autonomous sales stack.
-- Runs ONLY on the first init of an empty postgres-data volume (the official
-- postgres image executes /docker-entrypoint-initdb.d in name order).
--
-- Creates the isolated cc_vault schema that holds Customer Close sensitive
-- data (price book, commission plans, negotiation floors, voice biometrics,
-- audit trail). The customer_close migration (0002_cc_vault_schema) is the
-- code-owned guarantee for existing databases; this file gives fresh volumes
-- the schema (plus hardened ownership) before the app ever boots.
--
-- Isolation contract: application access goes exclusively through
-- backend/apps/customer_close/services/vault_access.py.

\connect aether

CREATE SCHEMA IF NOT EXISTS cc_vault AUTHORIZATION aether;

REVOKE ALL ON SCHEMA cc_vault FROM PUBLIC;
GRANT USAGE ON SCHEMA cc_vault TO aether;
ALTER ROLE aether SET search_path = public, cc_vault;

COMMENT ON SCHEMA cc_vault IS
  'Customer Close vault: pricing, commissions, negotiation floors, voice biometrics. Code access ONLY via apps.customer_close.services.vault_access.';
