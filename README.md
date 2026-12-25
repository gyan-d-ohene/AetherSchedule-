# AetherSchedule V1

**PROPRIETARY SOFTWARE** — Private property. No rights to use, copy, modify, distribute, or sublicense without prior written permission. See `LICENSE`.

AetherSchedule V1 is a two-sided appointment scheduling and discovery platform. It includes a web application, a consumer mobile app with a vertical video feed, a dedicated scheduling engine, developer APIs, an AI assistant, a connector marketplace, and an agent identity layer.

## Platform architecture

| Layer | Implementation | Responsibilities |
|---|---|---|
| System-of-record API | Django 5.2 | Authentication, organizations, membership, RBAC, booking records, audit events, notifications, webhooks, developer resources, mobile backend, platform administrator panel |
| Scheduling engine | FastAPI + SQLAlchemy 2.x | Availability calculation, slot generation, booking operations, concurrency controls, waitlists, server-sent events |
| Persistence | PostgreSQL 16 | Relational system of record, transactional writes, exclusion-constraint no-overlap guards |
| Cache and coordination | Redis 7 | Rate limiting, distributed locks, pub/sub, Celery broker |
| Background processing | Celery worker and beat | Outbox processing, reminders, webhook delivery, waitlist operations, story expiry, feed maintenance |
| Customer application | React 18, TypeScript, Vite | Public booking flows, customer accounts, organization workspaces, staff workflows, developer screens |
| Mobile app | Flutter (Dart) | Two-sided consumer/business app: video feed, stories, discovery, chat, booking, business console |
| Billing | Paystack | Subscriptions and AI usage |
| AI | DeepSeek API | User-facing assistant (deepseek-chat) and internal tools (deepseek-reasoner) |
| Marketplace | Commission-based connector marketplace | Third-party integrations |

## Two-sided product model

- **Consumers** create accounts, publish video/text posts (UserPost), discover businesses through a TikTok-style feed, chat, and book appointments. Consumer posts contain video or text only — no external links, CTAs, or pricing.
- **Businesses** (organizations) publish video posts and stories, attach bookable services, run ad posts with CTAs and pricing, manage appointments, and use growth tools. Business publishing requires a verified business account and active organization membership.

## Core API surfaces

| Surface | Path | Purpose |
|---|---|---|
| Scheduling | `/api/v1/sched/*` | Holds, bookings, availability, SSE streams |
| Mobile | `/api/v1/mobile/*` | Feed, posts, stories, chat, booking, business console |
| AI | `/api/v1/ai/*`, `/api/v1/mobile/ai/*` | DeepSeek assistant (subscription-gated) |
| Billing | `/api/v1/billing/*` | Plans, subscriptions, usage, Paystack webhook |
| Marketplace | `/api/v1/marketplace/*` | Catalog, seller onboarding, submissions |
| Growth | `/api/v1/growth/*` | Content tools, competitor radar, outcome tracking |
| Agent layer | `/api/v1/dev/agents/*`, intents, negotiations | Agent identity, trust, escrow, negotiation |
| Platform admin | `/django-admin/` | Session-authenticated platform operations |

## Documentation

| Document | Scope |
|---|---|
| `docs/ARCHITECTURE.md` | Service boundaries and runtime interactions |
| `docs/MOBILE_APP.md` | Mobile app and backend contract |
| `docs/AETHER_AI.md` | AI design and surfaces |
| `docs/AIPROOF_2050.md` | Agent identity and policy layer |
| `docs/SECURITY.md` | Threat model and controls |
| `docs/DEPLOYMENT.md` | Deployment and activation |
| `docs/ENVIRONMENT_VARIABLES.md` | Runtime variables |
| `docs/DEVELOPER_PLATFORM.md` | API keys, webhooks, SDKs |
| `docs/ADMINISTRATOR_GUIDE.md` | Platform administrator panel |

## Testing

```bash
cd backend && DB_ENGINE=sqlite python manage.py test
python scripts/smoke_mobile.py
cd engine && uvicorn app.main:app --port 8001
cd frontend && npm run build
```

## License

See `LICENSE`. Proprietary — all rights reserved.
