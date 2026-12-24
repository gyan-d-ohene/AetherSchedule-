"""Aether 2050 — the AI-proofing layer (v3.3, features 151-180).

Design invariants, inherited from devplatform:
  * purely additive: new tables only, no existing column changes, no row rewrites;
  * every mutable object carries `mode` (live|test) so test keys can never
    touch production state and live keys can never touch the sandbox;
  * hashes only in indexes/ledgers; raw secrets never stored.

The wave is organised around three pillars:
  1. AGENT SOVEREIGNTY    — verified agent passports, trust scores, autonomy
     levels, wallets with machine escrow, standing orders, global freeze,
     tamper-evident audit chain.
  2. INTENT-NATIVE TIME   — agents speak constraints, not imperative calls:
     booking intents resolved by a multi-objective solver, superposition
     holds across N candidate futures, agent-to-agent negotiations settled
     through escrow, wellbeing scoring and attention budgets.
  3. HUMAN SOVEREIGNTY    — humans always outrank agents: priority lanes,
     proof-of-personhood gating, fair seeded lotteries for scarce slots,
     per-event-type agent quotas.
"""
from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models

from aether_shared.utils import utcnow

# autonomy levels — an agent is promoted step by step and demoted instantly
AUTONOMY_LEVELS = ("L0", "L1", "L2", "L3", "L4", "L5")
AUTONOMY_POLICY = {
    "L0": "observe_only",          # read-only; every write needs a human token
    "L1": "propose_only",          # can draft intents/holds, never commit
    "L2": "commit_with_deposit",   # commits allowed when escrow covers the slot
    "L3": "commit_within_policy",  # standing orders may auto-accept
    "L4": "negotiate_autonomous",  # may open/accept negotiations under caps
    "L5": "full_mandate",          # org-granted full mandate (audited hard)
}

# trust tiers — score thresholds; higher tiers unlock higher-value booking
TRUST_TIERS = ("unrated", "bronze", "silver", "gold", "obsidian")
TRUST_TIER_THRESHOLDS = {"unrated": 0, "bronze": 350, "silver": 550, "gold": 750, "obsidian": 900}

TRUST_EVENT_WEIGHTS = {
    "completed": +12,
    "confirmed_on_time": +6,
    "rescheduled_early": +2,
    "late_cancel": -8,
    "no_show": -40,
    "anomaly": -25,
    "dispute_lost": -30,
    "attestation_verified": +60,
    "policy_violation": -20,
}


class TimeStamped(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        abstract = True


# ----------------------------------------------------------------------------------
# 1. agent sovereignty (151-158, 175)
# ----------------------------------------------------------------------------------


class AgentIdentity(TimeStamped):
    """Agent Passport (151): a verifiable, portable identity for an AI agent.

    did — did:aether:<12hex> — is the stable handle other orgs' agents negotiate
    with. public_key_fp is the fingerprint of the agent's Ed25519 signing key so
    that requests can later be verified end-to-end without shared secrets.
    """

    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="a2050_agents")
    did = models.CharField(max_length=64, unique=True)                    # did:aether:<hex>
    name = models.CharField(max_length=160)
    vendor = models.CharField(max_length=160, blank=True, default="")
    model_fingerprint = models.CharField(max_length=160, blank=True, default="")  # model+version hash
    public_key_fp = models.CharField(max_length=128, blank=True, default="")      # sha256:…
    capabilities = models.JSONField(default=list)     # ["book", "negotiate", "delegate", …]
    status = models.CharField(max_length=16, default="self_attested")  # self_attested|verified|revoked
    autonomy_level = models.CharField(max_length=2, choices=[(a, a) for a in AUTONOMY_LEVELS], default="L0")
    trust_score = models.IntegerField(default=500)    # 0-1000
    trust_tier = models.CharField(max_length=12, choices=[(t, t) for t in TRUST_TIERS], default="unrated")
    bookings_created = models.IntegerField(default=0)
    no_shows = models.IntegerField(default=0)
    verified_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    mode = models.CharField(max_length=8, default="live")
    meta = models.JSONField(default=dict)             # vendor-specific card extension

    class Meta:
        db_table = "a2050_agents"
        indexes = [models.Index(fields=["org", "created_at"], name="a2050_agents_org_ts_idx")]

    def tier_at_least(self, tier: str) -> bool:
        order = {t: i for i, t in enumerate(TRUST_TIERS)}
        return order.get(self.trust_tier, 0) >= order.get(tier, 0)


class AgentTrustEvent(models.Model):
    """Trust ledger (152): every observed behaviour that moves the score.

    Immutable by convention — rescore recomputes from these rows; the audit
    chain records the recomputation so scores cannot be silently rewritten.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    identity = models.ForeignKey(AgentIdentity, on_delete=models.CASCADE, related_name="trust_events")
    kind = models.CharField(max_length=32)            # keys of TRUST_EVENT_WEIGHTS
    weight = models.IntegerField(default=0)           # snapshot of weight applied
    detail = models.JSONField(default=dict)
    scored_at = models.DateTimeField(default=utcnow, db_index=True)

    class Meta:
        db_table = "a2050_trust_events"
        indexes = [models.Index(fields=["identity", "scored_at"], name="a2050_trust_id_ts_idx")]


class StandingOrder(TimeStamped):
    """Standing Orders (156): policy-as-code auto-consent.

    A connector booking that matches every condition of the highest-priority
    enabled order is auto-accepted (no human token needed); `require_human`
    orders force the 428 confirmation flow even for L3+ agents; `auto_reject`
    orders hard-block. Conditions are conjunctive; empty list = match-all.

    Weekly caps are enforced from DB state: `hits_last_7d` counts the bookings
    this order allowed inside its rolling 7-day window (reset lazily by
    mark_order_hit), so `max_per_week` is a real, queryable limit.
    """

    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="a2050_standing_orders")
    name = models.CharField(max_length=160)
    priority = models.IntegerField(default=100)       # lower number wins
    action = models.CharField(max_length=16, default="auto_accept")  # auto_accept|require_human|auto_reject
    conditions = models.JSONField(default=dict)
    # conditions shape:
    # {
    #   "event_type_ids": [],            # [] = all
    #   "max_deposit_micros": 0,         # 0 = unlimited
    #   "min_trust_tier": "bronze",      # unrated|bronze|silver|gold|obsidian
    #   "max_per_day": 0, "max_per_week": 0,
    #   "hours_utc": [[9, 17]],          # allowed UTC hour windows
    #   "weekdays": [0, 1, 2, 3, 4],     # 0=Mon
    #   "attendee_emails": [],           # [] = all
    #   "connector_ids": [],             # [] = all
    #   "min_autonomy": "L2",
    # }
    enabled = models.BooleanField(default=True)
    hit_count = models.IntegerField(default=0)
    last_hit_at = models.DateTimeField(null=True, blank=True)
    # rolling 7-day hit window backing the max_per_week condition (0 = unset)
    hits_last_7d = models.IntegerField(default=0)
    hits_window_started_at = models.DateTimeField(null=True, blank=True)
    mode = models.CharField(max_length=8, default="live")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        db_table = "a2050_standing_orders"
        indexes = [models.Index(fields=["org", "enabled", "priority"], name="a2050_so_org_prio_idx")]


class AgentWallet(TimeStamped):
    """Agent Wallet (154) + machine escrow (155/164).

    Balances are INTERNAL DEMO/ESCROW UNITS (integer micros, 1_000_000 = 1.00
    unit) — NOT real currency and not redeemable; no external payout rail is
    integrated. Every movement is a ledger row: deposits are escrowed at
    commit, released (settled inside the internal ledger) on completion,
    forfeited on no-show (the forfeited escrow returns to the org's internal
    balance and forfeited_micros_lifetime records the penalty), refunded on
    cancel-in-time.
    """

    org = models.OneToOneField("orgs.Organization", on_delete=models.CASCADE, related_name="a2050_wallet")
    balance_micros = models.BigIntegerField(default=0)
    escrowed_micros = models.BigIntegerField(default=0)
    currency = models.CharField(max_length=8, default="USD")
    forfeited_micros_lifetime = models.BigIntegerField(default=0)
    auto_topup_threshold_micros = models.BigIntegerField(default=0)   # 0 = off
    auto_topup_amount_micros = models.BigIntegerField(default=0)

    class Meta:
        db_table = "a2050_wallets"


class WalletTxn(models.Model):
    """Wallet ledger — append-only; balance_after snapshots make reconciliation
    verifiable. Signed amounts: positive in, negative out."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    wallet = models.ForeignKey(AgentWallet, on_delete=models.CASCADE, related_name="txns")
    kind = models.CharField(max_length=20)  # topup|escrow_hold|escrow_release|forfeiture|refund|payout
    amount_micros = models.BigIntegerField()
    balance_after = models.BigIntegerField()
    escrow_after = models.BigIntegerField(default=0)
    ref = models.JSONField(default=dict)    # {"negotiation_id": …, "booking_id": …, "reason": …}
    created_at = models.DateTimeField(default=utcnow, editable=False, db_index=True)

    class Meta:
        db_table = "a2050_wallet_txns"
        indexes = [models.Index(fields=["wallet", "created_at"], name="a2050_txn_wallet_ts_idx")]
        ordering = ["-created_at"]


class FreezeOrder(TimeStamped):
    """Global Freeze (157): scoped, revocable stop-everything switch.

    scope: org (all agent writes) | connectors (MCP/agent actors) | wallets
    (no escrow movement) | negotiations. 2050 semantics: when an anomaly is
    detected anywhere, humans freeze first and investigate second.
    """

    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="a2050_freezes")
    scope = models.CharField(max_length=16, default="org")  # org|connectors|wallets|negotiations
    reason = models.CharField(max_length=300, blank=True, default="")
    active = models.BooleanField(default=True)
    issued_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    expires_at = models.DateTimeField(null=True, blank=True)
    lifted_at = models.DateTimeField(null=True, blank=True)
    lifted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="a2050_freeze_lifts")

    class Meta:
        db_table = "a2050_freezes"
        indexes = [models.Index(fields=["org", "active"], name="a2050_freeze_org_active_idx")]


class AuditChainLink(models.Model):
    """Tamper-evident audit chain (158/178).

    hash = sha256(prev_hash || seq || payload_kind || payload_hash). Genesis
    link prev_hash = "0"*64. `verify` walks the chain and reports the first
    broken link — a rewritten row cannot re-hash without detection.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="a2050_audit_links")
    seq = models.BigIntegerField()
    prev_hash = models.CharField(max_length=64)
    payload_kind = models.CharField(max_length=64)    # booking.commit | agent.attest | freeze.issued | …
    payload_hash = models.CharField(max_length=64)    # sha256 of canonical JSON
    link_hash = models.CharField(max_length=64)
    sealed_at = models.DateTimeField(default=utcnow)

    class Meta:
        db_table = "a2050_audit_chain"
        constraints = [models.UniqueConstraint(fields=["org", "seq"], name="a2050_audit_org_seq_uq")]


# ----------------------------------------------------------------------------------
# 2. intent-native time (159-166)
# ----------------------------------------------------------------------------------


class BookingIntent(TimeStamped):
    """Booking Intent (159/160/179): declarative scheduling.

    The agent submits *constraints and priorities*, the platform returns
    ranked options each with a machine-readable explanation — the inverse of
    imperative slot search. Committed options go through the same guards as
    ordinary bookings (freeze, standing orders, attention budgets).
    """

    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="a2050_intents")
    event_type = models.ForeignKey("scheduling.EventType", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    event_type_name = models.CharField(max_length=160, blank=True, default="")
    constraints = models.JSONField(default=dict)
    # constraints shape:
    # {
    #   "window_start": iso, "window_end": iso,
    #   "durations": [30], "timezone": "UTC",
    #   "priority": {"freshness": 0.3, "focus": 0.4, "morningness": 0.2, "certainty": 0.1},
    #   "attendee_email": "…", "attendee_email_human": true,
    #   "max_price_cents": 0, "respect_attention_budget": true,
    #   "must_not_overlap_user_emails": [],
    # }
    status = models.CharField(max_length=12, default="open")  # open|resolved|committed|expired
    options = models.JSONField(default=list)   # ranked [{start,end,score,components,explanations}]
    committed_start = models.DateTimeField(null=True, blank=True)
    committed_booking_id = models.CharField(max_length=64, blank=True, default="")
    expires_at = models.DateTimeField(null=True, blank=True)
    mode = models.CharField(max_length=8, default="live")
    created_by_key = models.ForeignKey("platform.ApiKey", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_by_connector = models.ForeignKey("devplatform.McpConnector", null=True, blank=True, on_delete=models.SET_NULL, related_name="a2050_intents")

    class Meta:
        db_table = "a2050_intents"
        indexes = [models.Index(fields=["org", "status", "created_at"], name="a2050_intent_org_st_ts_idx")]


class SuperpositionHold(TimeStamped):
    """Superposition Hold (161/162): one hold across N candidate futures.

    Booking under uncertainty: hold up to 5 candidate slots under a single
    object, keep exploring, then *collapse* to one before `observe_before`.
    Live mode holds every candidate through the engine; collapsing releases
    the non-chosen engine holds in one call.
    """

    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="a2050_superpositions")
    event_type = models.ForeignKey("scheduling.EventType", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    label = models.CharField(max_length=160, blank=True, default="")
    candidates = models.JSONField(default=list)   # [{start, end, engine_hold_id, score}]
    observe_before = models.DateTimeField()
    collapse_policy = models.CharField(max_length=12, default="manual")  # manual|auto_best|release
    status = models.CharField(max_length=16, default="open")  # open|collapsed|released|expired
    collapsed_start = models.DateTimeField(null=True, blank=True)
    collapsed_booking_id = models.CharField(max_length=64, blank=True, default="")
    mode = models.CharField(max_length=8, default="live")
    created_by_key = models.ForeignKey("platform.ApiKey", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        db_table = "a2050_superpositions"
        indexes = [models.Index(fields=["org", "status", "observe_before"], name="a2050_sup_org_st_obs_idx")]


class Negotiation(TimeStamped):
    """Agent-to-Agent Negotiation (163/164/176): Offer → Counter → Accept.

    Two orgs' agents agree on time + price without humans in the loop; the
    initiator's wallet escrows the agreed deposit at accept (feature 176),
    settlement follows the ordinary escrow lifecycle. Every round is appended
    to the audit chain, so machine deals are provable afterwards.
    """

    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="a2050_negotiations_out")
    counterparty_org = models.ForeignKey("orgs.Organization", null=True, blank=True, on_delete=models.SET_NULL, related_name="a2050_negotiations_in")
    initiator_agent = models.ForeignKey(AgentIdentity, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    counterparty_did = models.CharField(max_length=64, blank=True, default="")
    subject = models.JSONField(default=dict)   # {event_type_id, duration_minutes, window_start, window_end, currency, deposit_micros}
    current_offer = models.JSONField(default=dict)  # {from:"initiator|counterparty", start, price_micros, ttl_minutes, terms}
    history = models.JSONField(default=list)   # [{from, offer, at, note}]
    rounds = models.IntegerField(default=0)
    max_rounds = models.IntegerField(default=6)
    status = models.CharField(max_length=16, default="open")  # open|countered|accepted|rejected|expired|settled
    settled_booking_id = models.CharField(max_length=64, blank=True, default="")
    escrow_txn_id = models.CharField(max_length=64, blank=True, default="")
    expires_at = models.DateTimeField()
    mode = models.CharField(max_length=8, default="live")

    class Meta:
        db_table = "a2050_negotiations"
        indexes = [models.Index(fields=["org", "status", "expires_at"], name="a2050_neg_org_st_exp_idx")]


class AttentionBudget(TimeStamped):
    """Attention Budget (166): cognitive calories for humans.

    The platform refuses to over-book a human: max meeting minutes/day, max
    context switches, protected no-meeting windows and focus blocks. Agents
    proposing schedules that would exceed the budget get 422 before booking.
    """

    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="a2050_attention_budgets")
    subject_email = models.EmailField()               # the protected human
    max_meeting_minutes_per_day = models.IntegerField(default=240)
    max_context_switches_per_day = models.IntegerField(default=6)
    focus_block_minutes = models.IntegerField(default=120)
    no_meeting_windows = models.JSONField(default=list)  # [{"days":[0..6], "start":"12:00", "end":"13:00"}]
    timezone = models.CharField(max_length=64, default="UTC")
    enabled = models.BooleanField(default=True)
    usage_daily = models.JSONField(default=dict)      # {"2027-03-01": {"minutes": 150, "switches": 3}}

    class Meta:
        db_table = "a2050_attention_budgets"
        constraints = [models.UniqueConstraint(fields=["org", "subject_email"], name="a2050_attention_org_email_uq")]


# ----------------------------------------------------------------------------------
# 3. human sovereignty (167-172)
# ----------------------------------------------------------------------------------


class LotteryRound(TimeStamped):
    """Fair Lottery (169/171/172): anti-bot allocation for scarce slots.

    Commit-reveal (verifiable, no early peeking):
      * at creation a crypto-random seed and a 16-byte salt are generated; ONLY
        seed_commitment = sha256(seed || salt) and the (public) salt are stored,
        plus the seed itself Fernet-encrypted (seed_reveal_enc) — never at rest
        in plaintext;
      * the plaintext seed is revealed only at draw time (proof publication);
        a round whose seed cannot be recovered and commitment-verified refuses
        to draw — no fresh seed is ever fabricated after the fact;
      * entries are salted-hashed (no PII in the proof) and the proof (seed,
        salt, permutation walk) lets anyone re-run the draw offline (172).
    """

    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="a2050_lotteries")
    event_type = models.ForeignKey("scheduling.EventType", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    slot_start = models.DateTimeField()
    slot_end = models.DateTimeField()
    capacity = models.IntegerField(default=1)
    human_only = models.BooleanField(default=True)    # 167: humans outrank agents
    max_entries_per_person = models.IntegerField(default=1)
    draw_at = models.DateTimeField()
    status = models.CharField(max_length=12, default="collecting")  # collecting|drawn|cancelled
    seed_commitment = models.CharField(max_length=64, blank=True, default="")  # sha256(seed||salt) published at creation
    seed_salt = models.CharField(max_length=64, blank=True, default="")        # 16-byte hex salt, stored separately (public)
    # Fernet-encrypted revealed seed (written at creation, plaintext only ever
    # leaves it at draw). Legacy rows may carry a plaintext seed in the
    # seed_reveal column below, which new rounds never write.
    seed_reveal_enc = models.BinaryField(null=True, blank=True)
    seed_reveal = models.CharField(max_length=64, blank=True, default="")      # legacy plaintext reveal (pre-commit-reveal rounds only)
    winners = models.JSONField(default=list)          # [ticket_hash, …]
    proof = models.JSONField(default=dict)            # {seed, salt, entries_order, walk, chosen}
    mode = models.CharField(max_length=8, default="live")

    class Meta:
        db_table = "a2050_lotteries"
        indexes = [models.Index(fields=["org", "status", "draw_at"], name="a2050_lot_org_st_draw_idx")]


class LotteryEntry(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    round = models.ForeignKey(LotteryRound, on_delete=models.CASCADE, related_name="entries")
    entrant_kind = models.CharField(max_length=8, default="human")  # human|agent
    entrant_ref = models.CharField(max_length=255)     # email (human) or did (agent)
    ticket_hash = models.CharField(max_length=64, unique=True)  # salted; published in proof
    personhood_verified = models.BooleanField(default=False)    # 168: proof-of-personhood gate
    won = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "a2050_lottery_entries"
        constraints = [
            models.UniqueConstraint(fields=["round", "entrant_ref"], name="a2050_lot_entry_round_ref_uq"),
        ]


class EventAccessPolicy(TimeStamped):
    """Per-event-type access policy (167/168/170): who may book this scarce
    resource and in what proportion — the platform-level answer to agent
    swarms. Applied by guards.pipeline_check on every booking path."""

    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="a2050_access_policies")
    event_type = models.OneToOneField("scheduling.EventType", on_delete=models.CASCADE, related_name="a2050_access_policy")
    human_only = models.BooleanField(default=False)              # 168: reject agent actors
    require_personhood = models.BooleanField(default=False)      # 168: personhood proof required
    agent_quota_pct = models.IntegerField(default=100)           # 170: max % of slots agents may hold
    min_trust_tier = models.CharField(max_length=12, default="unrated")  # 175: trust gate
    min_autonomy = models.CharField(max_length=2, default="L0")
    lottery_enabled = models.BooleanField(default=False)         # 169: scarce slots via lottery
    mode = models.CharField(max_length=8, default="live")

    class Meta:
        db_table = "a2050_access_policies"
