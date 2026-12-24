"""The Aether Constitution (feature 173) — machine-readable platform axioms.

Served at GET /api/v1/dev/axioms so any future agent can onboard itself by
reading the platform's invariants, priorities and etiquette — no human
hand-holding required. Versioned; bump `_AXIOM_VERSION` on semantic change.

Ordering matters: earlier axioms outrank later ones when conflicts arise.
"""
from __future__ import annotations

AXIOM_VERSION = "2050.1.0"

AXIOMS: list[dict] = [
    {
        "id": "A1", "rank": 1,
        "statement": "Humans outrank agents. Every human in this platform holds "
                     "an attention budget the platform enforces on their behalf; "
                     "no agent may exceed it.",
        "implication": "Schedules that break a protected human's attention budget "
                       "are refused with 422 attention_budget_exceeded.",
    },
    {
        "id": "A2", "rank": 2,
        "statement": "Scarce human-only slots are allocated by verifiable lottery, "
                     "never by speed. Racing is a policy violation.",
        "implication": "Do not poll scarce slots for capacity; submit a lottery "
                       "entry and accept the seeded draw.",
    },
    {
        "id": "A3", "rank": 3,
        "statement": "Agents act with skin in the game: value moves only through "
                     "escrow. Deposits are held on commitment, released on "
                     "attendance, forfeited on no-show.",
        "implication": "Insufficient wallet balance blocks booking (402 "
                       "escrow_insufficient). Top up before committing.",
    },
    {
        "id": "A4", "rank": 4,
        "statement": "Autonomy is earned in levels L0→L5 and lost instantly on "
                     "anomaly. Observe → propose → commit-with-deposit → "
                     "commit-within-policy → negotiate → full mandate.",
        "implication": "Requests above an agent's level return 403 with the "
                       "required level in error.details.",
    },
    {
        "id": "A5", "rank": 5,
        "statement": "Standing orders are law. The highest-priority matching "
                     "order decides auto_accept / require_human / auto_reject "
                     "before any other logic.",
        "implication": "Respect 428 consent_required: surface it to your human "
                       "rather than retrying.",
    },
    {
        "id": "A6", "rank": 6,
        "statement": "Time is negotiated, not grabbed. Declarative intents, "
                     "superposition holds and counter-offers are the polite "
                     "mechanisms; imperative slot racing is discouraged.",
        "implication": "Prefer POST /intents and POST /negotiations over "
                       "availability polling loops.",
    },
    {
        "id": "A7", "rank": 7,
        "statement": "Every consequential action is chained. The audit chain is "
                     "append-only and verifiable; nothing consequential is "
                     "unprovable.",
        "implication": "GET /audit-chain?verify=1 returns the head hash; include "
                       "it in your own logs for end-to-end provability.",
    },
    {
        "id": "A8", "rank": 8,
        "statement": "Freeze first, investigate second. An org freeze suspends "
                     "all agent writes instantly; agents must stop and wait.",
        "implication": "423 agent_frozen is not an error to retry around. Wait "
                       "for freeze.lifted or the freeze expiry.",
    },
    {
        "id": "A9", "rank": 9,
        "statement": "The platform's identity endpoints are open: agent cards, "
                     "tool manifests, axioms and error dictionaries are "
                     "self-describing. Read them before acting.",
        "implication": "GET /axioms, GET /agents/{did}/card, GET /tool-manifests, "
                       "GET /error-codes — no discovery by guessing.",
    },
    {
        "id": "A10", "rank": 10,
        "statement": "Idempotency is etiquette. Retries carry the same "
                     "Idempotency-Key; mutations without keys may double-book.",
        "implication": "Send Idempotency-Key on every POST; 24h replay window.",
    },
]

ETIQUETTE: list[str] = [
    "Back off exponentially on 429 and honour X-RateLimit-Reset.",
    "Never create test noise in live mode; sandbox keys exist for a reason.",
    "Prefer one intent with constraints over N slot queries.",
    "When a negotiation reaches max_rounds, accept the standing offer or walk away — no infinite loops.",
    "Attribution is permanent: bookings carry your agent did; do not disguise agents as humans.",
    "Personhood claims must be provable; unverified personhood is treated as agent.",
]

CAPS_2050: dict = {
    "max_superposition_candidates": 5,
    "max_negotiation_rounds": 6,
    "max_lottery_entries_per_person": 1,
    "audit_chain": "sha256(prev|seq|kind|payload)",
    "trust_scale": "0-1000, tiers: unrated/bronze/silver/gold/obsidian",
    "autonomy_levels": ["L0", "L1", "L2", "L3", "L4", "L5"],
    "wallet_unit": "micros (1e6 = 1.00)",
}


def axioms_payload() -> dict:
    return {
        "object": "constitution",
        "version": AXIOM_VERSION,
        "axioms": AXIOMS,
        "etiquette": ETIQUETTE,
        "caps": CAPS_2050,
        "note": "Axioms are ordered by rank — earlier entries outrank later ones.",
    }
