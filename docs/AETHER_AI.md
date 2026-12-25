# Aether AI — V1

Aether is the built-in AI of AetherSchedule V1. It runs exclusively through the DeepSeek API.

- User-facing surfaces use `deepseek-chat`.
- Internal tools (Customer Close agent, marketplace scan review) use `deepseek-reasoner`.
- There is no local model runtime and no AI API keys stored in environment files. Keys live in the encrypted RuntimeConfig store and are managed from the administrator panel.

## Surfaces

| Surface | Access | Model |
|---|---|---|
| Platform AI (web + mobile) | Authenticated users, subscription-gated | deepseek-chat |
| Customer Close agent | Platform admin only | deepseek-reasoner |
| Support bots | Platform-admin inbox + provider webhooks | deepseek-chat |
| Marketplace scan review | Submission pipeline (internal) | deepseek-chat |

## Capabilities

- Natural-language find businesses, check availability, book and cancel
- Deep DB-persisted memory per user (facts, preferences, goals)
- Conversation history with delete-one / delete-all
- Memory sheet: view, forget individual items, or forget everything
- Grounded retrieval from platform knowledge and live business data
- Deterministic intent router for booking actions so confirmations are never hallucinated

## Subscription gating

Free-tier AI calls return HTTP 402 with an upgrade payload. Configured keys that are missing return HTTP 503 with an actionable operator message.

## Endpoints

- `/api/v1/ai/*`
- `/api/v1/mobile/ai/*`

Memory and knowledge are ordinary Django tables under `apps.aetherai` — migratable, admin-visible, and auditable.
