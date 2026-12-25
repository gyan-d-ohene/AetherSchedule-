"""The cc_vault schema — an isolated PostgreSQL schema for Customer Close
sensitive data: price books, commission plans, negotiation floors and voice
biometric embeddings.

Isolation contract:
  * On PostgreSQL every vault table lives in the ``cc_vault`` schema (created
    by migration + infra/postgres/init/01-cc-vault.sql). The application role
    gets its grants from that init file; nothing else in the codebase may
    SELECT from these tables.
  * The ONLY code path that touches vault rows is
    ``apps.customer_close.services.vault_access``. Models are declared in
    ``apps.customer_close.models_vault`` with ``managed = False`` — Django's
    migrate creates the schema/tables through a dialect-aware RunSQL, and
    every value that is itself sensitive is additionally Fernet-encrypted
    (core.crypto) before it ever touches disk.
  * On the SQLite CI/test path the schema-qualified name is impossible, so
    the tables flatten to ``cc_vault_<name>`` with identical columns.
"""
from __future__ import annotations

from django.conf import settings

VAULT_SCHEMA = "cc_vault"


def is_postgres() -> bool:
    engine = ((settings.DATABASES.get("default") or {}).get("ENGINE") or "")
    return engine.endswith("postgresql")


def vault_table(name: str) -> str:
    """db_table value for a vault model.

    PostgreSQL: 'cc_vault"."vault_price_book' — Django quotes the identifier,
    producing the schema-qualified "cc_vault"."vault_price_book".
    SQLite    : flat 'cc_vault_vault_price_book' (CI/tests).
    """
    if is_postgres():
        return f'{VAULT_SCHEMA}"."{name}'
    return f"{VAULT_SCHEMA}_{name}"


def quoted(name: str) -> str:
    """The same name, for raw DDL in migrations."""
    if is_postgres():
        return f'"{VAULT_SCHEMA}"."{name}"'
    return f'"{VAULT_SCHEMA}_{name}"'
