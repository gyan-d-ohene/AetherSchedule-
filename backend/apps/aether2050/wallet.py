"""Agent wallets + machine escrow (features 154/155/164/176).

HONESTY NOTE: balances are INTERNAL DEMO/ESCROW UNITS (1_000_000 micros = 1.00
unit) — not real currency, not redeemable, and no external payout rail is
integrated. Every movement writes a signed WalletTxn with a balance_after
snapshot, and every consequential movement is appended to the org audit chain.
Escrow lifecycle (all internal-ledger only):

    escrow_hold    (booking/negotiation accepted)  → balance → escrow
    escrow_release (event completed)               → escrow consumed (settled
                                                     to the host org inside
                                                     the internal ledger;
                                                     NO external payout)
    forfeiture     (no-show by the agent's guest)  → escrow returns to the org's
                                                     internal balance;
                                                     forfeited_micros_lifetime
                                                     records the penalty
    refund         (cancelled within policy)       → balance back, escrow -=

Insufficient balance raises EscrowError → API 402 escrow_insufficient.
"""
from __future__ import annotations

from django.db import transaction

from aether_shared.utils import utcnow

from apps.aether2050.audit import append_audit
from apps.aether2050.models import AgentWallet, WalletTxn


class EscrowError(Exception):
    def __init__(self, code: str, message: str, details=None):
        self.code = code
        self.message = message
        self.details = details or {}
        super().__init__(code)


def get_or_create_wallet(org) -> AgentWallet:
    wallet, _ = AgentWallet.objects.get_or_create(org=org, defaults={"balance_micros": 0})
    return wallet


def _apply(org, wallet, kind: str, amount_micros: int, escrow_delta: int, ref: dict,
           forfeited_micros: int = 0) -> WalletTxn:
    """Write one ledger movement. `forfeited_micros` is the penalty amount to
    add to forfeited_micros_lifetime (set only on forfeiture movements)."""
    new_balance = wallet.balance_micros + amount_micros
    new_escrow = wallet.escrowed_micros + escrow_delta
    if new_balance < 0 or new_escrow < 0:
        raise EscrowError("escrow_insufficient", "Wallet balance or escrow would go negative.",
                          {"kind": kind, "amount_micros": amount_micros,
                           "balance_micros": wallet.balance_micros})
    txn = WalletTxn.objects.create(
        wallet=wallet, kind=kind, amount_micros=amount_micros,
        balance_after=new_balance, escrow_after=new_escrow, ref=ref or {},
    )
    wallet.balance_micros = new_balance
    wallet.escrowed_micros = new_escrow
    if forfeited_micros:
        wallet.forfeited_micros_lifetime += forfeited_micros
    wallet.save(update_fields=["balance_micros", "escrowed_micros", "forfeited_micros_lifetime"])
    append_audit(org, f"wallet.{kind}", {"amount_micros": amount_micros, **(ref or {})})
    return txn


def topup(org, amount_micros: int, ref: dict | None = None) -> WalletTxn:
    """Mint internal escrow units into the org wallet. These are demo/escrow
    units, NOT real currency: the caller (api_2050.wallet_topup) owns the
    payment-reference/owner gating and the daily cap; no payment provider is
    verified here. The `ref` dict is what the audit chain records."""
    with transaction.atomic():
        wallet = get_or_create_wallet(org)
        wallet = AgentWallet.objects.select_for_update().get(pk=wallet.pk)
        return _apply(org, wallet, "topup", amount_micros, 0, ref or {"reason": "manual_topup"})


def escrow_hold(org, amount_micros: int, ref: dict) -> WalletTxn:
    """Move amount from balance into escrow (signed: balance out, escrow in)."""
    with transaction.atomic():
        wallet = AgentWallet.objects.select_for_update().filter(org=org).first()
        if wallet is None:
            raise EscrowError("escrow_insufficient", "No wallet for org; topup first.", {"org": str(org.id)})
        return _apply(org, wallet, "escrow_hold", -amount_micros, +amount_micros, ref)


def escrow_release(org, amount_micros: int, ref: dict) -> WalletTxn:
    """Attendance confirmed: the escrowed deposit is consumed from escrow and
    recorded as settled to the host org INSIDE the internal ledger. No external
    payout exists (no payment rail is integrated), so no payout txn is written
    — only real payout rails may ever create `payout` ledger rows."""
    with transaction.atomic():
        wallet = AgentWallet.objects.select_for_update().filter(org=org).first()
        if wallet is None:
            raise EscrowError("escrow_insufficient", "No wallet for org.")
        return _apply(org, wallet, "escrow_release", 0, -amount_micros, ref)


def escrow_forfeit(org, amount_micros: int, ref: dict) -> WalletTxn:
    """No-show: the deposit leaves escrow and returns to the org's internal
    balance; forfeited_micros_lifetime records the penalty. No external payout
    is moved (none exists yet)."""
    with transaction.atomic():
        wallet = AgentWallet.objects.select_for_update().filter(org=org).first()
        if wallet is None:
            raise EscrowError("escrow_insufficient", "No wallet for org.")
        return _apply(org, wallet, "forfeiture", amount_micros, -amount_micros, ref,
                      forfeited_micros=amount_micros)


def escrow_refund(org, amount_micros: int, ref: dict) -> WalletTxn:
    """Cancelled in time: escrow returns to balance."""
    with transaction.atomic():
        wallet = AgentWallet.objects.select_for_update().filter(org=org).first()
        if wallet is None:
            raise EscrowError("escrow_insufficient", "No wallet for org.")
        return _apply(org, wallet, "refund", +amount_micros, -amount_micros, ref)


def wallet_dict(wallet: AgentWallet) -> dict:
    return {
        "id": str(wallet.id),
        "object": "agent_wallet",
        "balance_micros": wallet.balance_micros,
        "escrowed_micros": wallet.escrowed_micros,
        "available_micros": wallet.balance_micros,
        "currency": wallet.currency,
        "forfeited_micros_lifetime": wallet.forfeited_micros_lifetime,
        "auto_topup_threshold_micros": wallet.auto_topup_threshold_micros,
        "auto_topup_amount_micros": wallet.auto_topup_amount_micros,
        "updated_at": utcnow().isoformat(),
    }
