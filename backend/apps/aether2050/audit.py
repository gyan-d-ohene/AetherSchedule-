"""Tamper-evident audit chain (features 158/178).

Every consequential 2050 action (agent attestation, trust rescore with demotion,
escrow movement, freeze, negotiation settlement, lottery draw, superposition
collapse, booking commit by agent) is appended as a hash-chained link:

    link_hash = sha256(prev_hash || seq || payload_kind || payload_hash)

A rewritten or deleted row breaks every subsequent hash, and `verify_chain`
reports the first break. The chain is per-org: one org's ledger cannot
influence another's. Genesis prev_hash is 64 zeros.
"""
from __future__ import annotations

import hashlib
import json

from django.db import transaction

from aether_shared.utils import sha256_hex

GENESIS = "0" * 64


def canonical_hash(payload) -> str:
    return sha256_hex(json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str))


def append_audit(org, kind: str, payload) -> dict:
    """Append one link synchronously (row-lock per org keeps seq monotonic)."""
    from apps.aether2050.models import AuditChainLink

    with transaction.atomic():
        last = (
            AuditChainLink.objects.select_for_update()
            .filter(org=org).order_by("-seq").first()
        )
        seq = (last.seq + 1) if last else 1
        prev_hash = last.link_hash if last else GENESIS
        payload_hash = canonical_hash(payload)
        link_hash = hashlib.sha256(
            f"{prev_hash}|{seq}|{kind}|{payload_hash}".encode()
        ).hexdigest()
        link = AuditChainLink.objects.create(
            org=org, seq=seq, prev_hash=prev_hash, payload_kind=kind,
            payload_hash=payload_hash, link_hash=link_hash,
        )
    return {"seq": seq, "link_hash": link_hash, "payload_kind": kind}


def verify_chain(org) -> dict:
    """Walk the whole chain; return ok=False with the first broken link."""
    from apps.aether2050.models import AuditChainLink

    prev_hash = GENESIS
    expected_seq = 1
    count = 0
    for link in AuditChainLink.objects.filter(org=org).order_by("seq"):
        if link.seq != expected_seq:
            return {"ok": False, "broken_at_seq": link.seq,
                    "reason": f"sequence gap: expected {expected_seq}, found {link.seq}", "links": count}
        if link.prev_hash != prev_hash:
            return {"ok": False, "broken_at_seq": link.seq,
                    "reason": "prev_hash mismatch (row deleted or rewritten)", "links": count}
        recomputed = hashlib.sha256(
            f"{link.prev_hash}|{link.seq}|{link.payload_kind}|{link.payload_hash}".encode()
        ).hexdigest()
        if recomputed != link.link_hash:
            return {"ok": False, "broken_at_seq": link.seq,
                    "reason": "link hash mismatch (payload tampered)", "links": count}
        prev_hash = link.link_hash
        expected_seq += 1
        count += 1
    return {"ok": True, "links": count, "head": prev_hash}
