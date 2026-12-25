"""Vault models (unmanaged) — tables in the isolated ``cc_vault`` schema.

These models are declared for state/query convenience ONLY. Rules:

  * ``managed = False`` — table DDL comes from the dialect-aware migration
    (0002_cc_vault_schema), not from Django's table builder.
  * No ForeignKey columns — the vault is intentionally decoupled from the
    public schema; relations are plain UUID references.
  * Sensitive values (unit prices, commission rates, floors, embeddings) are
    Fernet-encrypted ``*_enc`` blobs; plaintext columns hold only metadata.
  * DO NOT import these models anywhere outside
    ``apps.customer_close.services.vault_access``. That module is the single
    gateway (it also writes the audit trail on every read/write).
"""
from __future__ import annotations

import uuid

from django.db import models

from aether_shared.utils import utcnow

from apps.customer_close.cc_vault import vault_table


class VaultPriceBook(models.Model):
    """SKU price list with optional discount tiers. ``price_enc`` is the
    Fernet ciphertext of the unit price (decimal string)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sku = models.CharField(max_length=64, unique=True)
    name = models.CharField(max_length=200, blank=True, default="")
    currency = models.CharField(max_length=3, default="USD")
    price_enc = models.BinaryField(null=True, blank=True)
    discount_tiers = models.JSONField(default=dict, blank=True,
                                      help_text='{"10": 5.0, "50": 12.5} — percent off by qty.')
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=utcnow)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        managed = False
        db_table = vault_table("vault_price_book")
        verbose_name = "vault price book row"

    def __str__(self) -> str:
        return f"vault:{self.sku}"


class VaultCommissionPlan(models.Model):
    """Commission rules per admin/operator. ``rate_enc`` = Fernet ciphertext of
    the commission percentage (decimal string); tiers are unencrypted shape."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user_id = models.CharField(max_length=64, db_index=True)  # accounts.User UUID (no FK)
    name = models.CharField(max_length=120, blank=True, default="")
    rate_enc = models.BinaryField(null=True, blank=True)
    tiers = models.JSONField(default=dict, blank=True,
                             help_text='{"50000": 8.0} — rate override above deal value.')
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=utcnow)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        managed = False
        db_table = vault_table("vault_commission_plan")
        verbose_name = "vault commission plan"

    def __str__(self) -> str:
        return f"vault:commission:{self.user_id}"


class VaultNegotiationFloor(models.Model):
    """Per-SKU (or per-deal) minimum acceptable price/discount. ``floor_enc``
    = Fernet ciphertext of the floor price the AI may never undercut."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sku = models.CharField(max_length=64, blank=True, default="", db_index=True)
    deal_id = models.CharField(max_length=64, blank=True, default="", db_index=True)
    floor_enc = models.BinaryField(null=True, blank=True)
    max_discount_pct = models.FloatField(default=0.0)
    note = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(default=utcnow)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        managed = False
        db_table = vault_table("vault_negotiation_floor")
        verbose_name = "vault negotiation floor"

    def __str__(self) -> str:
        return f"vault:floor:{self.sku or self.deal_id}"


class VaultVoiceBiometrics(models.Model):
    """Speaker embedding extracted from a voice profile's reference samples.
    ``embedding_enc`` = Fernet ciphertext of the float vector JSON."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    profile_id = models.CharField(max_length=64, unique=True, db_index=True)  # CC_VoiceProfile UUID
    embedding_enc = models.BinaryField(null=True, blank=True)
    dims = models.PositiveSmallIntegerField(default=0)
    engine = models.CharField(max_length=16, blank=True, default="")
    created_at = models.DateTimeField(default=utcnow)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        managed = False
        db_table = vault_table("vault_voice_biometrics")
        verbose_name = "vault voice biometric"

    def __str__(self) -> str:
        return f"vault:biometrics:{self.profile_id}"


class VaultAudit(models.Model):
    """Append-only access log — every vault read/write lands here first, so
    vault usage is reviewable in the Django admin (vault_access writes it)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    actor_id = models.CharField(max_length=64, blank=True, default="")
    action = models.CharField(max_length=64, db_index=True)
    target = models.CharField(max_length=120, blank=True, default="")
    ok = models.BooleanField(default=True)
    detail = models.CharField(max_length=300, blank=True, default="")
    created_at = models.DateTimeField(default=utcnow, db_index=True)

    class Meta:
        managed = False
        db_table = vault_table("vault_audit")
        verbose_name = "vault audit row"
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.action}:{self.target}:{'ok' if self.ok else 'denied'}"
