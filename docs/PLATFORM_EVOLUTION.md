# AetherSchedule V1 — Platform Design Notes

This document records the current architectural design of AetherSchedule V1.

## AI engine

All AI traffic goes through `backend/core/deepseek_client.py`:

- `chat_completion` → deepseek-chat for every user-facing surface
- `reasoner_completion` → deepseek-reasoner for internal tools only
- Prompts are assembled from PostgreSQL retrieval (`AiKnowledge`, vault data) and pruned before sending
- Embeddings use local deterministic hashed vectors (no external embeddings API)

Secrets (DeepSeek, Paystack, messaging tokens) live in the encrypted RuntimeConfig store managed from the administrator panel. They are never read from `.env` at runtime for production secrets.

## Connector marketplace

Integrations are provided exclusively through the commission-based connector marketplace (`apps.marketplace`). Sellers register with Google Auth and domain verification. Submissions pass security scanning. Platform administrators govern the catalog.

Native third-party OAuth connectors (except Google Auth) are not part of the product.

## External API dependencies

Exactly four external API families are used:

1. Paystack (`api.paystack.co`)
2. DeepSeek (`api.deepseek.com`)
3. Google Auth / OAuth
4. Message-sender endpoints (WhatsApp / Twilio / SMTP as configured)

## Growth engine

| Module | Purpose |
|---|---|
| Self-Driving Profile | AI topic packs → approve → schedule → publish |
| Profile audits | Scored mobile + LinkedIn audits with rewrites |
| Competitor Radar | Cadence and content-gap detection |
| Predictive scheduling | Learns best engagement slots |
| Outcome AI | Tracked links from CTAs to bookings and revenue |
| One-inbox handoff | AI flags conversations for operator reply |

API surface: `/api/v1/growth/*`.

## Two-sided mobile model

Consumers publish UserPosts (video/text only). Businesses publish VideoPosts with optional CTAs, pricing, and bookable services after verification. See `docs/MOBILE_APP.md`.
