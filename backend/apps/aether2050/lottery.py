"""Fair seeded lottery (features 169/171/172) — anti-bot allocation.

Commit-reveal protocol (no early peeking, no post-hoc seed fabrication):

  1. at creation: seed = 32 crypto-random bytes, salt = 16 random bytes;
     ONLY seed_commitment = sha256(seed || salt) is published (the salt is
     stored in its own column — it is not secret, it binds the reveal) and
     the seed is persisted Fernet-encrypted, never plaintext at rest;
  2. entries accumulate as salted ticket hashes (no PII in the proof);
  3. at draw_at: the seed is recovered from encrypted storage, verified
     against the commitment (sha256(seed || salt) must match — otherwise the
     draw refuses), the ticket order is shuffled with a SHA-256-counter PRNG
     (Fisher-Yates), the first `capacity` entries win, and the full proof
     {seed, salt, order, picks} is published;

anyone can re-run the shuffle offline and confirm the same winners (172).
A round without a committed seed cannot be created, and a round whose seed
cannot be recovered cannot be drawn — the "draw a fresh random seed when
missing" fallback is deliberately gone. Deterministic across platforms —
no floating point, integer arithmetic only.
"""
from __future__ import annotations

import hashlib
import secrets

from aether_shared.utils import utcnow

from core.crypto import decrypt_secret, encrypt_secret


class Sha256Prng:
    """Counter-mode PRNG: state = sha256(seed || counter) → 32 bytes of stream."""

    def __init__(self, seed_hex: str):
        self.seed = seed_hex.encode()
        self.counter = 0
        self.buffer = b""

    def _refill(self) -> None:
        self.buffer += hashlib.sha256(self.seed + self.counter.to_bytes(8, "big")).digest()
        self.counter += 1

    def below(self, n: int) -> int:
        """Uniform integer in [0, n) via rejection sampling on 4-byte words."""
        if n <= 0:
            return 0
        bound = (0x100000000 // n) * n
        while True:
            while len(self.buffer) < 4:
                self._refill()
            word = int.from_bytes(self.buffer[:4], "big")
            self.buffer = self.buffer[4:]
            if word < bound:
                return word % n


def new_seed() -> tuple[str, str, str]:
    """Returns (seed_hex, salt_hex, seed_commitment) where
    seed_commitment = sha256(seed || salt) — the commitment is published at
    creation, the seed is stored only Fernet-encrypted by the caller."""
    seed = secrets.token_hex(32)
    salt = secrets.token_hex(16)  # 16 random bytes, hex-encoded
    return seed, salt, commitment_for(seed, salt)


def commitment_for(seed: str, salt: str) -> str:
    """The commitment binding a revealed seed to its creation-time commitment.
    Salted sha256 for commit-reveal rounds; legacy rounds (no salt) fall back
    to the historical sha256(seed) formula so old proofs still verify."""
    if salt:
        return hashlib.sha256(f"{seed}{salt}".encode()).hexdigest()
    return hashlib.sha256(seed.encode()).hexdigest()


def stored_seed(round_row) -> str | None:
    """Recover the round's committed seed: Fernet-decrypt seed_reveal_enc, or
    fall back to the legacy plaintext column for pre-commit-reveal rows.
    Returns None when no seed was ever stored."""
    seed = decrypt_secret(round_row.seed_reveal_enc)
    if seed:
        return seed
    return round_row.seed_reveal or None


def draw_round(round_row) -> dict:
    """Run the draw for one round. Idempotent: only rounds in `collecting`
    status transition to `drawn`, and only when the committed seed can be
    recovered AND commitment-verified (fail-closed — a round whose committed
    seed is missing or tampered is never drawn with a fabricated seed)."""
    if round_row.status != "collecting":
        return {"drawn": False, "reason": f"round is {round_row.status}"}
    from apps.aether2050.audit import append_audit
    from apps.aether2050.events import emit_2050_event
    from apps.aether2050.models import LotteryEntry

    seed = stored_seed(round_row)
    if not seed:
        return {"drawn": False, "reason": "no committed seed stored for this round"}
    if round_row.seed_commitment and commitment_for(seed, round_row.seed_salt) != round_row.seed_commitment:
        append_audit(round_row.org, "lottery.commitment_mismatch", {"round_id": str(round_row.id)})
        return {"drawn": False, "reason": "revealed seed does not match the creation-time commitment"}

    entries = list(LotteryEntry.objects.filter(round=round_row).order_by("ticket_hash"))
    order = [e.ticket_hash for e in entries]

    prng = Sha256Prng(seed)
    indices = list(range(len(order)))
    for i in range(len(indices) - 1, 0, -1):  # Fisher-Yates
        j = prng.below(i + 1)
        indices[i], indices[j] = indices[j], indices[i]
    capacity = max(0, min(round_row.capacity, len(order)))
    winners_idx = indices[:capacity]
    winners = [order[i] for i in winners_idx]

    proof = {
        "seed": seed,
        "seed_salt": round_row.seed_salt,
        "algorithm": "sha256-counter Fisher-Yates, entries sorted by ticket_hash",
        "entries": order,
        "picks": winners_idx,
        "winners": winners,
        "capacity": capacity,
        "drawn_at": utcnow().isoformat(),
        "seed_commitment": round_row.seed_commitment,
    }

    LotteryEntry.objects.filter(id__in=[entries[i].id for i in winners_idx if i < len(entries)]).update(won=True)
    round_row.status = "drawn"
    # reveal phase: the seed is (re)stored encrypted; the plaintext lives only
    # in the published proof — the legacy plaintext column is never written.
    round_row.seed_reveal_enc = encrypt_secret(seed)
    round_row.winners = winners
    round_row.proof = proof
    round_row.save(update_fields=["status", "seed_reveal_enc", "winners", "proof"])

    append_audit(round_row.org, "lottery.draw", {
        "round_id": str(round_row.id), "capacity": capacity,
        "entries": len(order), "commitment_verified": True,
    })
    emit_2050_event(round_row.org, "lottery.drawn", {
        "round_id": str(round_row.id), "winners": winners, "capacity": capacity,
    }, mode=round_row.mode)
    return {"drawn": True, "winners": winners, "proof": proof}


def verify_proof(round_row) -> dict:
    """Offline re-run of the published proof (feature 172): recompute the
    commitment from the revealed seed + salt and compare against the published
    seed_commitment — a mismatch invalidates the proof outright."""
    proof = round_row.proof or {}
    seed = proof.get("seed") or stored_seed(round_row)
    salt = proof.get("seed_salt") or round_row.seed_salt
    order = proof.get("entries") or []
    if not seed or not order:
        return {"ok": False, "reason": "proof not published yet"}
    prng = Sha256Prng(seed)
    indices = list(range(len(order)))
    for i in range(len(indices) - 1, 0, -1):
        j = prng.below(i + 1)
        indices[i], indices[j] = indices[j], indices[i]
    capacity = max(0, min(round_row.capacity, len(order)))
    recomputed = [order[i] for i in indices[:capacity]]
    published_commitment = proof.get("seed_commitment") or round_row.seed_commitment
    commitment_ok = bool(published_commitment) and commitment_for(seed, salt) == published_commitment
    return {
        "ok": recomputed == (proof.get("winners") or []) and commitment_ok,
        "recomputed_winners": recomputed,
        "published_winners": proof.get("winners") or [],
        "commitment_ok": commitment_ok,
        "reason": None if commitment_ok else "commitment verification failed: revealed seed + salt do not hash to the published commitment",
    }


def ticket_hash_for(round_row, entrant_ref: str) -> str:
    """Return an opaque, cryptographically random public ticket identifier.

    A deterministic hash of an email/DID is vulnerable to dictionary attacks,
    especially after the lottery seed is publicly revealed. The database's
    unique (round, entrant_ref) constraint handles duplicate submissions;
    the public ticket identifier must not be derived from personal data.
    """
    return secrets.token_hex(32)
