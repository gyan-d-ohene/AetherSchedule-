# AetherSchedule 2050 — Agent Identity and Policy Layer

AetherSchedule 2050 adds API resources and policy controls for software
agents that interact with scheduling workflows. The implementation covers
agent identity records, trust and autonomy metadata, internal accounting
records, declarative booking intents, negotiation workflows, human-priority
policy primitives, and audit-chain records. This document distinguishes
implemented code paths from controls that still require an external verifier
or operational dependency. The feature set is organized into three areas:

1. **Agent identity and governance** — agent identifiers, trust scores,
   autonomy levels, standing orders, scoped freezes, and tamper-evident audit
   records.
2. **Intent-based scheduling** — declarative booking intents, candidate-slot
   holds, negotiation workflows, wellbeing scoring, and attention budgets.
3. **Human-priority policy controls** — access policies, agent quotas,
   lottery-based allocation, and personhood-verification hooks. The current
   limitations of these controls are documented below.

The implementation is contained in the additive Django application
`apps.aether2050`. Its database changes are introduced through that
application's migrations. The `scripts/aether2050_smoke.py` script is an
end-to-end deployment smoke test, not a substitute for a maintained unit and
integration test suite. Review the script before execution because it may
provision a local PostgreSQL distribution and requires a compatible runtime.

---

## Implementation status and limitations

- **Human personhood is not currently verifiable by this repository.** The
  `has_verified_personhood()` helper in `backend/apps/aether2050/guards.py`
  fails closed because an agent passport is not evidence that a principal is
  a human. As a result, human-only lottery rounds reject entrants until a
  separately designed and audited human-verification mechanism is implemented.
- **Wallet and escrow amounts are internal accounting units.** They are not
  fiat balances, bank deposits, or an external payment settlement rail.
- **The audit chain is tamper-evident, not immutable.** A privileged database
  operator can rewrite stored events and recompute the chain unless a trusted
  external anchor is introduced.
- **Agent identity and autonomy remain policy inputs, not proof of safety.**
  Deployments should use scoped credentials, organization-bound identities,
  explicit approval for consequential actions, and independent monitoring.

## 1. Policy axioms (feature 173)

`GET /api/v1/dev/axioms` — public, no auth. Ten rank-ordered axioms plus
etiquette and hard caps, so any future agent onboards itself by reading
rather than by guessing. The ranks resolve conflicts top-down:

| # | Axiom (short form) | Enforced by |
| --- | --- | --- |
| A1 | Humans outrank agents | attention budgets (422) |
| A2 | Scarce slots should use policy-governed allocation rather than speed | lottery policy checks (403; human verification currently unavailable) |
| A3 | Value moves only through escrow | wallets (402) |
| A4 | Autonomy is earned L0→L5, lost instantly on anomaly | trust engine |
| A5 | Standing orders are law | guard pipeline (403/428) |
| A6 | Time is negotiated, not grabbed | intents/superpositions/negotiations |
| A7 | Every consequential action is chained | audit chain |
| A8 | Freeze first, investigate second | freezes (423) |
| A9 | Identity endpoints are open; read before acting | /axioms, agent cards, /error-codes |
| A10 | Idempotency is etiquette | Idempotency-Key pipeline |

---

## 2. Agent passports + trust (151/152/153/175/180)

`AgentIdentity` stores an agent identifier (`did:aether:<hex>`) together with
vendor metadata, a model fingerprint, an Ed25519 public-key fingerprint,
capabilities, status (`self_attested` → `verified` → `revoked`), autonomy
level, and trust score. A `verified` state records operator attestation; it is
not an independent certification of the agent's safety or behavior.

* **Trust** (152) is computed from an append-oriented event ledger — `completed`
  +12, `no_show` −40, `anomaly` −25, `attestation_verified` +60, … — mapped
  to tiers `unrated → bronze(350) → silver(550) → gold(750) → obsidian(900)`.
  A severe event in the last 24h also demotes autonomy one level (never below
  L0). The hourly `aether2050.trust_rescore` beat recomputes everything.
* **Autonomy levels** (153): L0 observe → L1 propose → L2 commit-with-deposit
  → L3 commit-within-policy → L4 negotiate → L5 full mandate. Access policies
  can demand a minimum level per event type.
* **Attestation** (180): `POST /agents/{id}/attest` moves a passport to
  `verified` (operator-checked), pays the trust bonus, writes the audit chain,
  emits `agent.attested`.
* **Agent cards** (`GET /agents/{id}/card`): A2A-style JSON other orgs' agents
  consume before negotiating (A9).

```
Endpoints
  GET/POST   /api/v1/dev/agents                read/write:agents
  GET/PATCH  /api/v1/dev/agents/{id}           read/write:agents
  POST       /api/v1/dev/agents/{id}/attest    write:agents
  POST       /api/v1/dev/agents/{id}/revoke    write:agents
  GET        /api/v1/dev/agents/{id}/card      read:agents
  GET        /api/v1/dev/agents/{id}/trust-events  read:agents
  POST       /api/v1/dev/agents/rescore        write:agents
```

---

## 3. Wallets and machine escrow (154/155/164/176)

`AgentWallet` is an integer-micros ledger (1_000_000 = 1.00) of **INTERNAL
ESCROW UNITS — not currency**. There is no external payout rail and no fiat
leg: the ledger exists to collateralize machine deals inside the platform.
Each movement writes a `WalletTxn` with a `balance_after` snapshot and
lands in the audit chain. Escrow lifecycle: `escrow_hold` on commitment →
`escrow_release` on attendance / `forfeiture` on no-show / `refund` on
in-policy cancellation. A negotiation accept escrows the agreed deposit from
the *initiator's* wallet — machine deals have collateral; insufficient balance
returns `402 escrow_insufficient` (A3).

Self-serve topups mint internal units only and are gated: the caller must be
the **org owner** (the API key's creating user holds an active owner
membership), the request must carry a non-empty `payment_reference` (recorded
in the ledger ref and the audit chain for reconciliation — it is bookkeeping,
NOT verified against any payment provider), and minting is capped at **1000
units per org per UTC day** — enforced by a Redis counter that FAILS CLOSED
(if the cap store is unavailable the mint is refused, 503
`topup_cap_unavailable`).

```
GET  /api/v1/dev/wallet            read:wallet
POST /api/v1/dev/wallet/topup      write:wallet   (idempotent)
GET  /api/v1/dev/wallet/txns       read:wallet    (cursor page)
```

---

## 4. Standing orders — policy-as-code consent (156)

Conjunctive conditions (`event_type_ids`, `hours_utc`, `weekdays`,
`max_per_day`/`max_per_week`, `max_deposit_micros`, `attendee_emails`,
`connector_ids`, `min_trust_tier`, `min_autonomy`) decide, for agent-acted
bookings, the highest-priority (lowest `priority` number) enabled order.
`max_per_week` is enforced from DB state: a rolling `hits_last_7d` counter on
the order row (incremented on every auto-accept hit) backs it — a real,
queryable 7-day window, not an estimate.

| action | effect |
| --- | --- |
| `auto_accept` | booking proceeds; `hit_count++`, `standing_order.triggered` emitted |
| `require_human` | `428 consent_required` (surface to the human; never retry-loop) |
| `auto_reject` | `403 standing_order_rejected` |

`POST /standing-orders/evaluate` dry-runs the whole pipeline without writing
anything — agents and dashboards use it to explain a decision first.

---

## 5. Freeze (157) and the audit chain (158/178)

`POST /freeze {"scope": "org|connectors|wallets|negotiations", "reason", "expires_at"?}`
rejects covered agent write operations with `423 agent_frozen`, A8: freeze first,
investigate second). Freezes expire automatically (`freeze_expiry_sweep`) or
lift via `DELETE /freeze/{id}`; both emit `freeze.issued` / `freeze.lifted`.

The audit chain is per-org and append-only:

```
link_hash = sha256(prev_hash || seq || payload_kind || payload_hash)
```

`GET /audit-chain` lists links; `GET /audit-chain?verify=1` walks the whole
chain and reports the first broken link (sequence gap, prev-hash mismatch, or
payload tamper). Consequential actions of the 2050 layer — attestation,
rescore-with-demotion, escrow movement, freeze, negotiation lifecycle,
lottery draws, superposition collapse, intent commits — all append here.

---

## 6. Booking intents (159/160/179)

Agents submit constraints; the solver returns ranked options, each with
per-component scores and explanations — the inverse of slot racing (A6).

```json
POST /api/v1/dev/intents
{"event_type_id": "…", "attendee_email": "ada@example.com",
 "constraints": {"window_start": "…", "window_end": "…",
                 "durations": [30], "timezone": "Africa/Accra",
                 "priority": {"freshness": 0.3, "focus": 0.4, "morningness": 0.2,
                              "certainty": 0.1, "price": 0.1},
                 "max_price_cents": 5000, "respect_attention_budget": true}}
→ {"options": [{"start": "…", "end": "…", "score": 0.83,
                "components": {"freshness": 0.9, "focus": 1.0, …},
                "explanations": ["focus=1.00 (weight 0.50)", …]}]}
POST /api/v1/dev/intents/{id}/commit {"start": "…"}   # or {} for the best option
```

Live mode sources slots from the scheduling engine; test mode uses a
deterministic weekday grid so simulations replay. Commit runs the full guard
pipeline (freeze → access policy → standing orders → attention budget) and
then books through the standard booking paths (sandbox rows in test mode, signed
engine proxy in live). Attention budgets (166) act as a hard filter before
scoring when the attendee is protected.

Current access behavior is resolved by `core.entitlements` and the
Aether 2050 guard pipeline. The legacy plan matrix is retained for existing
records but should not be treated as an active commercial tier definition.
Authorization and policy denials are returned as `403` with a structured
error code.

---

## 7. Superposition holds (161/162)

One hold spanning up to 5 candidate futures (`candidates`), with an
`observe_before` deadline and a collapse policy:

* `manual` — `POST /superpositions/{id}/collapse {"start"}` picks one future,
  books it, releases every other engine hold;
* `auto_best` — the sweep collapses to the solver's best candidate at the
  deadline (advisory pick recorded);
* `release` — everything is released at the deadline.

Live mode holds every candidate through the engine (already-taken candidates
are dropped, not fatal). `409 superposition_expired` once the deadline
passes. Cap: 5 candidates (axioms.caps). Feature access is determined by the effective runtime entitlement profile and endpoint authorization.

---

## 8. Agent-to-agent negotiations (163/164/176)

Offer → counter → accept → settle, between two orgs' agents identified by
dids. Either party's credentials act on the negotiation (rows are visible to
both orgs); `max_rounds` (default 6) forbids infinite loops — expiry refunds
escrow automatically (`negotiation_sweep`).

```
POST   /api/v1/dev/negotiations   {"counterparty_did", "event_type_id", "start",
                                   "price_micros", "subject", "ttl_minutes"}
POST   /api/v1/dev/negotiations/{id}/counter   {"start", "price_micros", "note"}
POST   /api/v1/dev/negotiations/{id}/accept    # other side's offer; escrow holds
POST   /api/v1/dev/negotiations/{id}/reject
POST   /api/v1/dev/negotiations/{id}/settle    # {"attendee_email", "release_escrow"}
```

Settle creates the booking on the **counterparty's** calendar (host org), runs
the host's guard evaluation first, then settles escrow (release now or keep
held for the event). Every round lands in the audit chain, so machine deals
are provable afterwards (A7). Feature access is determined by the effective runtime entitlement profile and endpoint authorization.

---

## 9. Fair lotteries (169/171/172) + access policies (167/168/170/175)

Lottery rounds provide a commitment-based random allocation mechanism for slots configured to use this policy:

1. `POST /lotteries` — server generates 32 crypto-random bytes + a 16-byte
   salt; ONLY `seed_commitment = sha256(seed ‖ salt)` is published at creation
   (commit-reveal binding — the salt is stored in its own column, the seed is
   persisted **Fernet-encrypted**, never plaintext at rest);
2. entries are represented by ticket hashes; the published proof omits the
   entrant reference. `human_only` rounds reject agent entrants. Because the
   repository does not implement an independent human-personhood verifier,
   unverified human entrants are rejected as well (fail-closed);
3. `POST /lotteries/{id}/draw` (or the 60s beat) recovers the seed from
   encrypted storage and **verifies it against the commitment** — a round
   whose seed cannot be recovered or whose commitment does not match is
   REFUSED (fail-closed; no fresh-seed fallback) — then shuffles ticket order
   with a SHA-256-counter Fisher-Yates, takes `capacity` winners, and
   publishes the full proof `{seed, seed_salt, entries, picks, winners,
   capacity, seed_commitment, drawn_at}`;
4. `GET /lotteries/{id}/verify` re-runs the shuffle and checks the published
   result against the revealed seed and commitment (172). Verification checks
   the draw proof; it does not establish entrant eligibility or identity.

`EventAccessPolicy` per event type enforces who may book at all:
`human_only` (167), `require_personhood` (168), `agent_quota_pct` rolling
share cap (170), `min_trust_tier` (175) and `min_autonomy`. Applied by the
guard pipeline on every booking path.

Personhood is evaluated server-side through
`guards.has_verified_personhood`. The current helper returns false because
agent passport attestation and organization membership are not sufficient
proof of human identity. Client-supplied `personhood_verified` values are
ignored. Consequently, human-only lottery entry remains unavailable until an
independent human-verification mechanism is implemented and reviewed.

---

## 10. Attention budgets + wellbeing (165/166/179)

A budget per protected human: `max_meeting_minutes_per_day`,
`max_context_switches_per_day`, `focus_block_minutes`, `no_meeting_windows`
(days + HH:MM windows, org timezone), enforced on **every** booking path
regardless of actor — humans outrank agents (A1). Violations return
`422 attention_budget_exceeded` with the arithmetic in `details.reasons`
(e.g. `day_minutes:30+30>45`).

`POST /wellbeing/score` scores a proposed day: load ratio, fragmentation
(switches < 45min gaps), no-meeting window hits and focus preservation →
`score ∈ [0,1]` with verdict `healthy | strained | overloaded`.

---

## 11. Guard pipeline order

Every agent booking path — REST `POST /bookings`, MCP `create_booking`,
`intents/{id}/commit`, `superpositions/{id}/collapse`,
`negotiations/{id}/settle` — runs the same pipeline (guards.py):

```
1. FREEZE            org/connectors scope + agent actor  → 423 agent_frozen
2. ACCESS POLICY     human_only / personhood / trust tier /
                     autonomy / agent quota              → 403 standing_order_rejected
3. STANDING ORDERS   auto_reject  → 403 standing_order_rejected
                     require_human → 428 consent_required
                     auto_accept  → hit_count++, event emitted
4. ATTENTION BUDGET  minutes / switches / windows         → 422 attention_budget_exceeded
```

Default posture with zero 2050 configuration is **allow** — unconfigured
orgs see no behavioural change. Agent attribution: send
`X-Aether-Agent-DID: did:aether:…` (or `agent_did` in the body); unattributed
requests are treated as human/api-key actors for freeze/quota purposes but
still hit attention budgets.

New error codes (all documented at `/api/v1/dev/error-codes` with
remediation): `agent_frozen` (423), `standing_order_rejected` (403),
`consent_required` (428), `attention_budget_exceeded` (422),
`escrow_insufficient` (402), `intent_unresolvable` (422),
`superposition_expired` (409), `negotiation_not_open` (409),
`lottery_closed` (409), `trust_insufficient` (403).

---

## 12. MCP surface additions

`tools/list` now also exposes:

* `propose_intent` — constraints in, ranked options out (top 3 with
  explanations), resolves via the same solver;
* `create_superposition` — opens an N-candidate hold and returns it.

Both ride the connector's scopes and mode; errors surface through the
standard MCP error text with the documented envelope.

---

## 13. Webhook events

Registered into the shared event registry (idempotent, visible at
`/api/v1/dev/event-schemas`): `agent.attested`, `agent.revoked`,
`agent.trust_changed`, `standing_order.triggered`, `negotiation.opened`,
`negotiation.counter`, `negotiation.accepted`, `negotiation.settled`,
`escrow.held`, `escrow.released`, `escrow.forfeited`, `escrow.refunded`,
`superposition.created`, `superposition.collapsed`, `intent.resolved`,
`intent.committed`, `freeze.issued`, `freeze.lifted`, `lottery.drawn`,
`guard.blocked`. Signed delivery, retries and the DLQ are unchanged.

---

## 14. Entitlement and policy resolution

Aether 2050 feature availability is resolved through `core.entitlements` and
endpoint-level policy checks. Persisted legacy plan identifiers remain for
compatibility with older organization and API-key records. They are not a
reliable description of current access policy. Human-only lottery operations
also depend on the dedicated personhood verification prerequisite described
in the implementation limitations section above; that prerequisite is not
currently implemented and therefore fails closed.

---

## 15. Operations

```bash
# migrations run automatically on container boot; manual equivalent:
docker compose exec django python manage.py migrate

# new beat entries (config/celery.py):
#   aether2050.superposition_sweep    every 60s   observe_before resolution
#   aether2050.freeze_expiry_sweep    every 60s   auto-lift expired freezes
#   aether2050.lottery_draw_sweep     every 60s   draw due rounds
#   aether2050.intent_sweep           every 5min  expire stale intents
#   aether2050.negotiation_sweep      every 5min  expiry + escrow refunds
#   aether2050.trust_rescore          hourly      recompute trust/tiers

# end-to-end verification (deployment smoke test, not a substitute for CI — a zero exit status indicates that the smoke run completed successfully):
python3 scripts/aether2050_smoke.py     # A–Z checks; boots its own Postgres 16
python3 scripts/devplatform_smoke.py    # needs an external Postgres 16 + fakeredis
```

## 16. Feature coverage index (151-180)

* **Agent sovereignty 151-158**: 151 passports (`AgentIdentity`, did, card),
  152 trust score + tiers (`AgentTrustEvent`, `trust_rescore`), 153 autonomy
  levels L0-L5 with auto-demotion, 154 wallets, 155 machine escrow
  (hold/release/forfeit/refund), 156 standing orders, 157 scoped freezes,
  158 audit chain.
* **Intent-native time 159-166**: 159 intents API, 160 solver + commit,
  161 superposition holds, 162 collapse policies, 163 negotiations
  (offer/counter/accept/reject), 164 escrow settlement, 165 wellbeing
  scoring, 166 attention budgets.
* **Human-priority controls 167-172**: 167 human-only access policy, 168
  personhood-verification hook (currently fail-closed; verifier not implemented),
  169 seeded lotteries, 170 agent quota per event type, 171 published draw proof,
  172 public proof verification.
* **Platform self-description 173-180**: 173 `/axioms` constitution, 174
  capability surface (`caps` in axioms + tool manifests), 175 trust-gated
  booking, 176 escrow-backed negotiations end-to-end, 177 freeze broadcast
  events, 178 audit verification endpoint, 179 wellbeing-aware intents,
  180 attestation workflow.
