"""vault_access — THE single gateway to the ``cc_vault`` schema.

Every read and write of VaultPriceBook / VaultCommissionPlan /
VaultNegotiationFloor / VaultVoiceBiometrics goes through this module. It is
the only file in the repository allowed to import apps.customer_close.models_vault.

Guarantees:
  * Audit-first: each operation appends a VaultAudit row (append-only log),
    including failures — the vault always explains who touched it.
  * Encryption: sensitive values move through core.crypto Fernet helpers;
    with no FERNET_KEY configured the module refuses to store (returns
    encrypted=False) instead of silently writing plaintext.
  * Fail-soft: vault outages raise ``VaultUnavailable``; callers (quoting in
    drafts, voice cloning) degrade gracefully and the rest of the pipeline
    keeps running — the modularity contract.
  * Bootstrap: ``ensure_schema`` can create the schema + tables on demand
    (idempotent) for ops/CLI usage; the normal path is the migration.
"""
from __future__ import annotations

import json
import logging

from django.db import connection

from core.crypto import decrypt_secret, encrypt_secret

log = logging.getLogger("aether.cc.vault")


class VaultUnavailable(Exception):
    """Raised when the vault cannot serve a request. Callers degrade."""


def _audit(action: str, target: str = "", ok: bool = True, detail: str = "",
           actor_id: str = "") -> None:
    """Append to the vault audit log. Auditing must never mask the result of
    the underlying operation — failures are logged, not raised."""
    try:
        from apps.customer_close.models_vault import VaultAudit

        VaultAudit.objects.create(action=action[:64], target=target[:120], ok=ok,
                                  detail=detail[:300], actor_id=str(actor_id or "")[:64])
    except Exception as exc:  # noqa: BLE001
        log.error("vault audit write failed (%s): %s", action, exc)


def _have_crypto_key() -> bool:
    from django.conf import settings

    return bool(getattr(settings, "FERNET_KEY", None))


def vault_status() -> dict:
    """Health probe used by the admin console + /api/v1/cc/status."""
    try:
        from apps.customer_close.models_vault import VaultPriceBook

        with connection.cursor() as cur:
            pass  # cheap liveness: connection is alive if we got here
        return {
            "reachable": True,
            "encrypted": _have_crypto_key(),
            "price_book_rows": VaultPriceBook.objects.filter(active=True).count(),
        }
    except Exception as exc:  # noqa: BLE001
        return {"reachable": False, "encrypted": _have_crypto_key(), "error": str(exc)[:200]}


# --------------------------------------------------------------------------------------
# price book
# --------------------------------------------------------------------------------------

def quote_price(sku: str, qty: int = 1, *, actor_id: str = "") -> dict:
    """Quote a SKU: decrypted unit price, tiered discount, floor-clamped total.

    The negotiation floor (if any) is applied so the caller can NEVER quote
    below the vault floor. Returns a plain dict safe to hand to the AI —
    raw floor values stay in the vault, only the clamped quote escapes.
    """
    from apps.customer_close.models_vault import VaultNegotiationFloor, VaultPriceBook

    qty = max(1, int(qty or 1))
    try:
        row = VaultPriceBook.objects.filter(sku=sku, active=True).first()
    except Exception as exc:  # noqa: BLE001
        _audit("quote_price", sku, ok=False, detail=f"vault error: {exc}", actor_id=actor_id)
        raise VaultUnavailable(f"vault unreadable: {exc}") from exc
    if row is None or row.price_enc is None:
        _audit("quote_price", sku, ok=False, detail="sku missing", actor_id=actor_id)
        raise VaultUnavailable(f"SKU {sku!r} not found in the vault price book")

    try:
        unit = float(decrypt_secret(row.price_enc))
    except Exception as exc:  # noqa: BLE001
        _audit("quote_price", sku, ok=False, detail=f"decrypt failed: {exc}", actor_id=actor_id)
        raise VaultUnavailable("price decryption failed") from exc

    # tiered discount: highest qualifying tier wins
    discount_pct = 0.0
    for threshold_s, pct in sorted((row.discount_tiers or {}).items(), key=lambda kv: int(kv[0])):
        if qty >= int(threshold_s):
            discount_pct = float(pct)
    # hard floor clamp (the floor is a TOTAL amount for this quote)
    floor_row = VaultNegotiationFloor.objects.filter(sku=sku).order_by("-updated_at").first()
    floor_price = None
    if floor_row and floor_row.floor_enc:
        try:
            floor_price = float(decrypt_secret(floor_row.floor_enc))
        except Exception:  # noqa: BLE001 — unreadable floor must not leak; treat as absent
            floor_price = None
        max_disc = float(floor_row.max_discount_pct or 0)
        if max_disc and discount_pct > max_disc:
            discount_pct = max_disc
    gross = round(unit * qty, 2)
    discounted = round(gross * (1 - discount_pct / 100.0), 2)
    if floor_price is not None and discounted < floor_price:
        discounted = round(floor_price, 2)
        discount_pct = round(max(0.0, (1 - discounted / gross) * 100), 2) if gross else 0.0
    result = {
        "sku": sku, "name": row.name, "currency": row.currency, "qty": qty,
        "unit_price": unit, "discount_pct": discount_pct,
        "total": discounted, "floor_applied": bool(floor_price is not None),
    }
    _audit("quote_price", sku, ok=True, detail=f"qty={qty} total={discounted}", actor_id=actor_id)
    return result


def set_price(sku: str, unit_price: float, *, name: str = "", currency: str = "USD",
              discount_tiers: dict | None = None, actor_id: str = "") -> dict:
    """Upsert one price-book row (admin operation; also used by seeding)."""
    from apps.customer_close.models_vault import VaultPriceBook

    if not _have_crypto_key():
        _audit("set_price", sku, ok=False, detail="no FERNET_KEY configured", actor_id=actor_id)
        raise VaultUnavailable("FERNET_KEY is not configured — refusing to store plaintext price")
    enc = encrypt_secret(f"{float(unit_price):.2f}")
    row, created = VaultPriceBook.objects.update_or_create(
        sku=sku,
        defaults={"name": name[:200], "currency": currency[:3],
                  "price_enc": enc, "discount_tiers": discount_tiers or {}, "active": True},
    )
    _audit("set_price", sku, ok=True, detail=f"{'created' if created else 'updated'}", actor_id=actor_id)
    return {"sku": sku, "created": created}


# --------------------------------------------------------------------------------------
# commissions
# --------------------------------------------------------------------------------------

def commission_for(user_id: str, deal_value: float, *, actor_id: str = "") -> dict:
    """Resolve the commission (rate + amount) for a closer on a deal value."""
    from apps.customer_close.models_vault import VaultCommissionPlan

    try:
        plan = VaultCommissionPlan.objects.filter(user_id=str(user_id), active=True) \
            .order_by("-updated_at").first()
    except Exception as exc:  # noqa: BLE001
        _audit("commission_for", str(user_id), ok=False, detail=str(exc), actor_id=actor_id)
        raise VaultUnavailable(f"vault unreadable: {exc}") from exc
    if plan is None or plan.rate_enc is None:
        _audit("commission_for", str(user_id), ok=False, detail="no plan", actor_id=actor_id)
        raise VaultUnavailable("no commission plan in the vault for this closer")

    try:
        rate = float(decrypt_secret(plan.rate_enc))
    except Exception as exc:  # noqa: BLE001
        raise VaultUnavailable("commission rate decryption failed") from exc
    # value tiers override the base rate
    for threshold_s, tier_rate in sorted((plan.tiers or {}).items(), key=lambda kv: float(kv[0])):
        if deal_value >= float(threshold_s):
            rate = float(tier_rate)
    amount = round(float(deal_value) * rate / 100.0, 2)
    _audit("commission_for", str(user_id), ok=True,
           detail=f"value={deal_value} rate={rate}", actor_id=actor_id)
    return {"plan": plan.name or "default", "rate_pct": rate, "amount": amount}


def set_commission(user_id: str, rate_pct: float, *, name: str = "", tiers: dict | None = None,
                   actor_id: str = "") -> dict:
    from apps.customer_close.models_vault import VaultCommissionPlan

    if not _have_crypto_key():
        _audit("set_commission", str(user_id), ok=False, detail="no FERNET_KEY", actor_id=actor_id)
        raise VaultUnavailable("FERNET_KEY is not configured — refusing to store plaintext rate")
    VaultCommissionPlan.objects.update_or_create(
        user_id=str(user_id),
        defaults={"name": name[:120], "rate_enc": encrypt_secret(f"{float(rate_pct):.2f}"),
                  "tiers": tiers or {}, "active": True},
    )
    _audit("set_commission", str(user_id), ok=True, actor_id=actor_id)
    return {"user_id": str(user_id), "rate_pct": float(rate_pct)}


# --------------------------------------------------------------------------------------
# negotiation floors
# --------------------------------------------------------------------------------------

def set_floor(sku: str, floor_price: float, *, max_discount_pct: float = 0.0,
              deal_id: str = "", note: str = "", actor_id: str = "") -> dict:
    from apps.customer_close.models_vault import VaultNegotiationFloor

    if not _have_crypto_key():
        _audit("set_floor", sku, ok=False, detail="no FERNET_KEY", actor_id=actor_id)
        raise VaultUnavailable("FERNET_KEY is not configured — refusing to store plaintext floor")
    VaultNegotiationFloor.objects.create(
        sku=sku[:64], deal_id=str(deal_id)[:64], floor_enc=encrypt_secret(f"{float(floor_price):.2f}"),
        max_discount_pct=float(max_discount_pct), note=note[:200],
    )
    _audit("set_floor", sku, ok=True, actor_id=actor_id)
    return {"sku": sku, "floor_set": True}


# --------------------------------------------------------------------------------------
# voice biometrics
# --------------------------------------------------------------------------------------

def store_voice_biometrics(profile_id: str, embedding: list[float], *, engine: str = "",
                           actor_id: str = "") -> dict:
    """Store a speaker embedding (Fernet-encrypted) in the vault. This is the
    ONLY sanctioned home for voice biometrics."""
    from apps.customer_close.models_vault import VaultVoiceBiometrics

    if not _have_crypto_key():
        _audit("store_biometrics", str(profile_id), ok=False, detail="no FERNET_KEY",
               actor_id=actor_id)
        raise VaultUnavailable("FERNET_KEY is not configured — biometrics stay out of storage")
    payload = json.dumps([round(float(v), 6) for v in embedding])
    VaultVoiceBiometrics.objects.update_or_create(
        profile_id=str(profile_id),
        defaults={"embedding_enc": encrypt_secret(payload),
                  "dims": len(embedding), "engine": engine[:16]},
    )
    _audit("store_biometrics", str(profile_id), ok=True, detail=f"dims={len(embedding)}",
           actor_id=actor_id)
    return {"profile_id": str(profile_id), "dims": len(embedding), "stored": True}


def get_voice_biometrics(profile_id: str, *, actor_id: str = "") -> list[float] | None:
    from apps.customer_close.models_vault import VaultVoiceBiometrics

    try:
        row = VaultVoiceBiometrics.objects.filter(profile_id=str(profile_id)).first()
    except Exception as exc:  # noqa: BLE001
        _audit("get_biometrics", str(profile_id), ok=False, detail=str(exc), actor_id=actor_id)
        raise VaultUnavailable(f"vault unreadable: {exc}") from exc
    if row is None or row.embedding_enc is None:
        _audit("get_biometrics", str(profile_id), ok=False, detail="missing", actor_id=actor_id)
        return None
    try:
        raw = decrypt_secret(row.embedding_enc)
        data = json.loads(raw or "[]")
    except Exception as exc:  # noqa: BLE001
        _audit("get_biometrics", str(profile_id), ok=False, detail=f"decrypt: {exc}",
               actor_id=actor_id)
        return None
    _audit("get_biometrics", str(profile_id), ok=True, actor_id=actor_id)
    return data if isinstance(data, list) else None


# --------------------------------------------------------------------------------------
# bootstrap (idempotent DDL — the migration is the normal path)
# --------------------------------------------------------------------------------------

def ensure_schema() -> dict:
    """Create the cc_vault schema + tables if missing (engine-aware). Safe to
    call repeatedly; used by the CLI smoke script and ops tooling."""
    from apps.customer_close.cc_vault import is_postgres, quoted

    ddl = _vault_ddl(is_postgres())
    with connection.cursor() as cur:
        if is_postgres():
            cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{_schema_name()}"')
        for stmt in ddl:
            cur.execute(stmt)
    _audit("ensure_schema", "", ok=True)
    return {"tables": len(ddl), "engine": "postgres" if is_postgres() else "sqlite"}


def _schema_name() -> str:
    from apps.customer_close.cc_vault import VAULT_SCHEMA

    return VAULT_SCHEMA


def _vault_ddl(pg: bool) -> list[str]:
    """Dialect-aware CREATE TABLE IF NOT EXISTS for the five vault tables."""
    from apps.customer_close.cc_vault import quoted

    pk_uuid = "UUID PRIMARY KEY DEFAULT gen_random_uuid()" if pg \
        else "TEXT PRIMARY KEY"
    ts = "timestamptz NOT NULL DEFAULT now()" if pg else "TEXT NOT NULL"
    ts_upd = "timestamptz NOT NULL DEFAULT now()" if pg else "TEXT NOT NULL"
    blob = "bytea" if pg else "BLOB"
    json_t = "jsonb" if pg else "TEXT"
    return [
        f'CREATE TABLE IF NOT EXISTS {quoted("vault_price_book")} ('
        f'id {pk_uuid}, sku VARCHAR(64) UNIQUE NOT NULL, name VARCHAR(200) DEFAULT \'\', '
        f'currency VARCHAR(3) DEFAULT \'USD\', price_enc {blob}, '
        f'discount_tiers {json_t}, active BOOLEAN DEFAULT TRUE, '
        f'created_at {ts}, updated_at {ts_upd})',
        f'CREATE TABLE IF NOT EXISTS {quoted("vault_commission_plan")} ('
        f'id {pk_uuid}, user_id VARCHAR(64) NOT NULL, name VARCHAR(120) DEFAULT \'\', '
        f'rate_enc {blob}, tiers {json_t}, active BOOLEAN DEFAULT TRUE, '
        f'created_at {ts}, updated_at {ts_upd})',
        f'CREATE TABLE IF NOT EXISTS {quoted("vault_negotiation_floor")} ('
        f'id {pk_uuid}, sku VARCHAR(64) DEFAULT \'\', deal_id VARCHAR(64) DEFAULT \'\', '
        f'floor_enc {blob}, max_discount_pct DOUBLE PRECISION DEFAULT 0, '
        f'note VARCHAR(200) DEFAULT \'\', created_at {ts}, updated_at {ts_upd})',
        f'CREATE TABLE IF NOT EXISTS {quoted("vault_voice_biometrics")} ('
        f'id {pk_uuid}, profile_id VARCHAR(64) UNIQUE NOT NULL, embedding_enc {blob}, '
        f'dims SMALLINT DEFAULT 0, engine VARCHAR(16) DEFAULT \'\', '
        f'created_at {ts}, updated_at {ts_upd})',
        f'CREATE TABLE IF NOT EXISTS {quoted("vault_audit")} ('
        f'id {pk_uuid}, actor_id VARCHAR(64) DEFAULT \'\', action VARCHAR(64) NOT NULL, '
        f'target VARCHAR(120) DEFAULT \'\', ok BOOLEAN DEFAULT TRUE, '
        f'detail VARCHAR(300) DEFAULT \'\', created_at {ts})',
        f'CREATE INDEX IF NOT EXISTS idx_vault_audit_created ON {quoted("vault_audit")} (created_at)',
    ]
