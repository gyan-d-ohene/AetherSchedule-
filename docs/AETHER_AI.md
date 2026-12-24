# Aether AI — the platform's own intelligence

Aether is the built-in AI of AetherSchedule. It runs **entirely on the
platform's own hardware** against open-weight models served by Ollama — there
is **no external AI provider and no AI API key anywhere in the stack**. Every
AI surface (user assistant, Aether X, operator copilot, concierge) goes through
one client module: `backend/core/local_ai.py`.

## Why this design

| Property | How it is achieved |
| --- | --- |
| Our own model | Open weights (Apache-2.0) pulled on the operator's host: `qwen2.5:0.5b-instruct` (default, fast), `llama3.2:1b` (fallback), `nomic-embed-text` (embeddings) |
| No external keys | `chat_completion`/`embed` only ever call the local endpoint; remote hosts are rejected by a guard rail unless `AETHER_AI_ALLOW_REMOTE=true` |
| Deep in the DB | Memory + knowledge are ordinary Django tables (apps.aetherai) — migratable, admin-visible, auditable |
| Deep memory | Per-user `AiMemory` rows (facts, preferences, goals) distilled from conversations, embedded, recalled semantically every turn; survives across conversations; rolling per-thread summaries |
| Knows the whole app | `AiKnowledge` indexes platform capabilities AND every live business/service from the DB (TTL-guarded auto-sync); retrieval is visibility-scoped |
| Fast | 0.5B weights ≈ 30+ tok/s on 2 CPU cores; deterministic intent router answers booking actions in ~200 ms without a model round-trip |

## Chat turn pipeline (apps/aetherai/service.py)

1. Persist user message → recall memories → retrieve knowledge (auto-sync when stale).
2. **Deterministic intent router**: find business / availability / book / cancel /
   my bookings / who-am-i intents execute the right DB tools directly and hand
   grounded results to the model for phrasing (booking confirmations are always
   deterministic — a small model never "hallucinates" a confirmation).
3. Free-form queries run the model tool loop (search, business info, slots,
   book, cancel) with strict ownership checks; every execution lands in
   `AiActionLog` + the platform audit log.
4. Memory write-back distills new facts (model-first with a regex fallback so
   memory never silently fails) and refreshes the rolling summary.

## User data control (in the app, Inbox → "Aether AI")

- Chat history sheet: open / delete one conversation / **delete all history**.
- Memory sheet: see exactly what Aether remembers, forget one memory, or
  **forget everything**.
- Deleting chat history removes conversations, messages and thread summaries;
  long-term memories are managed separately (privacy-by-explicit-control).

## API surface (`/api/v1/ai/*`, platform JWT)

```
GET    /api/v1/ai/status
POST   /api/v1/ai/chat                        {message, conversation_id?}
GET    /api/v1/ai/conversations
GET    /api/v1/ai/conversations/<id>/messages
PATCH  /api/v1/ai/conversations/<id>          {title?, archive?}
DELETE /api/v1/ai/conversations/<id>
DELETE /api/v1/ai/history                     (delete ALL chat history)
GET    /api/v1/ai/memories
DELETE /api/v1/ai/memories/<id>
POST   /api/v1/ai/memories/forget-all
POST   /api/v1/ai/knowledge/sync
```

## Deployment

Docker Compose ships an `ollama` service with a persistent model volume:

```bash
docker compose up -d ollama
docker compose exec ollama ollama pull qwen2.5:0.5b-instruct
docker compose exec ollama ollama pull nomic-embed-text
docker compose up -d          # backend already points at http://ollama:11434
```

Bare-metal / VM:

```bash
curl -fsSL https://ollama.com/install.sh | sh    # or the official tarball
ollama pull qwen2.5:0.5b-instruct && ollama pull nomic-embed-text
# backend env: AETHER_AI_BASE_URL=http://127.0.0.1:11434
```

The index refreshes on boot (`SEED_ON_BOOT=1` runs `manage.py ai_sync_knowledge`)
and automatically during chat whenever it is older than
`AETHER_AI_KNOWLEDGE_TTL_HOURS`.

## Administration (Django administrator panel)

AI console (`ops_ai`) shows the live provider status (`aether-local`, model
installed, mode). Admin modules: conversations, messages, memories, knowledge
(with a re-embed action), and the AI action audit trail. Mode (`chat` /
`autonomous`) and the auto-approve risk threshold apply to the operator
copilot exactly as before.

## Testing

- Offline unit/API tests: `python manage.py test apps.aetherai.tests`
  (21 tests — memory, knowledge, intents, REST flows, guard rails).
- Live model smoke: `scripts/ai_live_smoke.py` against a running Ollama
  (health, knowledge sync, chat turns with tools, booking journey, memory
  persistence/recall). A stub scheduling engine for sandbox use lives in
  `scripts/stub_engine.py`.
