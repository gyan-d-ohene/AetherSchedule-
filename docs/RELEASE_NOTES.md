# AetherSchedule V1 — Release Notes

## V1.0

AetherSchedule V1 ships as a complete two-sided scheduling and discovery platform.

### Core

- Multi-tenant scheduling engine with Redis distributed locks and PostgreSQL exclusion constraints
- Web application (React) for public booking and organization workspaces
- Flutter mobile app with vertical video feed, stories, chat, booking, and business console
- Two-sided posting: consumers publish UserPosts; verified businesses publish VideoPosts with CTAs and bookable services
- DeepSeek-powered AI assistant with subscription gating and persistent memory
- Paystack billing for subscriptions and AI usage
- Commission-based connector marketplace
- Growth tools (self-driving profile, competitor radar, outcome tracking)
- Agent identity layer (passports, trust scores, autonomy levels, internal escrow, negotiation)
- Hardened Django administrator panel for all platform operations
- Developer platform with API keys, webhooks, and SDKs (Python, TypeScript, Dart)

### Known boundaries

- Booking payment collection from `requires_payment` is not fully wired to checkout, reconciliation, and refunds. Do not enable payment-required event types until that path is complete.
- Agent personhood verification is not implemented; human-only lottery rounds remain unavailable.
- Agent wallets are internal escrow units only; no external fiat settlement rail.
- Audit chain is tamper-evident, not independently immutable against a privileged database operator.
- TLS, DNS, SMTP, monitoring, and backup storage require deployment-specific configuration.

### Validation

Run the test suite and smoke scripts against a configured environment before production use:

```bash
cd backend && DB_ENGINE=sqlite python manage.py test
python scripts/smoke_mobile.py
python scripts/smoke_admin.py
```
