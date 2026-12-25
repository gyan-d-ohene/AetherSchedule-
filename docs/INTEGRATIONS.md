# AetherSchedule V1 — Integration Reference

AetherSchedule integrates with external providers through OAuth, provider
APIs, inbound webhooks, and notification adapters. Each provider-dependent
workflow requires valid credentials, scopes, webhook configuration, and
network access. Core scheduling remains available when optional integrations
are not configured; provider-dependent actions must report the corresponding
configuration or connectivity state.

```
┌────────────┐   OAuth connect   ┌─────────┐        ┌──────────────────────┐
│ Frontend   │ ────────────────► │ Django  │ ─────► │ Nango  (credentials  │
│ (SPA)      │   session token   │ backend │  API   │  refresh, Connect UI)│
└────────────┘                   │         │        └──────────────────────┘
        │  social login          │         │  REST        │ signed webhooks
        ▼                        │         ▼              ▼
┌────────────┐                   │   ┌──────────┐   ┌──────────────┐
│ allauth    │ ── exchange ────► │   │ Google   │   │ Providers    │
│ providers  │   code → JWT      │   │ Calendar │   │ (Cal/CRM/    │
└────────────┘                   │   │ MS Graph │   │  Video/SMS)  │
                                 └───┴──────────┴───┴──────────────┘
                                        │ notifications
                                        ▼
                                 ┌──────────────┐
                                 │ Novu (email/ │  ← or SMTP + core/sms.py
                                 │ SMS engine)  │    when Novu is not set
                                 └──────────────┘
```

## 1. Calendar & app integrations — Nango

`core/integrations/nango.py` wraps the [Nango](https://github.com/NangoHQ/nango)
REST API. Nango is optional: when `NANGO_HOST` + `NANGO_SECRET_KEY` are set,
users connect providers through the Nango Connect UI and Nango manages token
refresh; otherwise the direct OAuth flow in `core/integrations/providers.py`
is used. Both paths store tokens encrypted (Fernet) in the same
`ConnectedAccount` columns — the calendar sync engine (`core/integrations/calendar_sync.py`)
works unchanged with either.

Activation steps:

1. Deploy Nango (self-hosted Docker or Nango Cloud).
2. In the Nango dashboard create integrations for the providers you want
   (`google`, `microsoft`, `zoom`, `hubspot`, `salesforce`, `slack`, and
   `notion`)
   with the same OAuth client id/secret used by AetherSchedule.
3. Set `NANGO_HOST` (e.g. `https://api.nango.dev`), `NANGO_SECRET_KEY`.
4. Set the Nango dashboard webhook URL to
   `{SITE_URL}/api/v1/public/integrations/nango/webhook` and copy the signing
   secret into `NANGO_WEBHOOK_SECRET`. Webhook bodies are HMAC-SHA256
   verified; secrets are always re-fetched from the Nango API, never taken
   from webhook payloads.
5. The dashboard "Integrations" page then shows **More apps via Nango** —
   it mints a per-user session token (`POST /api/v1/integrations/nango/session`)
   so every connection is owned by that user.

Connection lifecycle: create (webhook → local account + calendar discovery),
refresh (Celery `integrations_token_refresh` pulls current credentials from
Nango), disconnect (Nango connection deleted + local tombstone), revocation
(webhook `connection.deletion` → account revoked).

## 2. Calendar sync (Google / Microsoft / CalDAV)

Supported synchronization operations are provider-specific:

* Google Calendar API: `freeBusy`, push `watch` channels, delta sync via
  `nextSyncToken`; bookings mirror onto the primary write calendar
  (create/update/delete, Meet conference data).
* Microsoft Graph: `getSchedule`, delta subscriptions, Outlook write-back,
  Teams online meetings.
* CalDAV (Apple iCloud & generic): free-busy REPORTs, basic auth via
  `CALDAV_URL` + username/app-specific password.

Busy detection, duplicate prevention and incremental sync behave identically
for direct and Nango-sourced accounts (`account_access_token()` abstracts the
token source). Bidirectional synchronization claims match what each provider actually
supports; CalDAV is busy-read + write-back, not full two-way delta sync.

## 3. Social authentication — django-allauth

[django-allauth](https://github.com/pennersr/django-allauth) (65.x) handles
the OAuth handshake for social login. The SPA keeps its JWT contract:

1. `GET /api/v1/auth/social/providers` lists **only providers whose
   credentials exist in the environment** — the login page renders nothing
   for providers without configured credentials.
2. The provider button links to `{SITE_URL}/api/v1/auth/social/<provider>/login`
   (allauth consent redirect).
3. After the handshake, the adapter issues a single-use, 5-minute,
   SHA-256-hashed exchange code and redirects to
   `{FRONTEND_URL}/auth/social/callback?code=…`.
4. The SPA POSTs the code to `/api/v1/auth/social/exchange`, which returns the
   standard `{access, refresh, user}` session payload (same as password
   login, with reuse of the existing session-rotation machinery).

Supported providers (bundled with allauth, enabled per environment variables):

| Provider | Env vars |
| --- | --- |
| Google | `GOOGLE_OAUTH_CLIENT_ID` / `_SECRET` |
| Microsoft | `MICROSOFT_OAUTH_CLIENT_ID` / `_SECRET` |
| GitHub | `GITHUB_OAUTH_CLIENT_ID` / `_SECRET` |
| Apple | `APPLE_OAUTH_CLIENT_ID`, `_SECRET`, `APPLE_OAUTH_TEAM_ID`, `APPLE_OAUTH_KEY_ID` |
| Facebook | `FACEBOOK_OAUTH_CLIENT_ID`, `_SECRET`, `_APP_VERSION` |
| LinkedIn | `LINKEDIN_OAUTH_CLIENT_ID` / `_SECRET` |
| Discord | `DISCORD_OAUTH_CLIENT_ID` / `_SECRET` |
| X (Twitter) | `X_OAUTH_CLIENT_ID` / `_SECRET` |
| GitLab | `GITLAB_OAUTH_CLIENT_ID` / `_SECRET` |
| Bitbucket | `BITBUCKET_OAUTH_CLIENT_ID` / `_SECRET` |
| Amazon | `AMAZON_OAUTH_CLIENT_ID` / `_SECRET` |
| Spotify | `SPOTIFY_OAUTH_CLIENT_ID` / `_SECRET` |
| Reddit | `REDDIT_OAUTH_CLIENT_ID` / `_SECRET` |
| Slack | `SLACK_OAUTH_CLIENT_ID` / `_SECRET` |
| Twitch | `TWITCH_OAUTH_CLIENT_ID` / `_SECRET` |

Redirect URIs per provider: `{SITE_URL}/accounts/<provider>/login/` (login) and
`{SITE_URL}/accounts/<provider>/login/callback/` (OAuth callback); e.g. Google
authorized redirect URI is `{SITE_URL}/accounts/google/login/callback/`.

Duplicate-account prevention: provider emails are trusted only when the
provider reports them verified; a verified email matching an existing account
authenticates that account instead of creating a second one
(`SOCIALACCOUNT_EMAIL_AUTHENTICATION(_AUTO_CONNECT)`). Users can list and
unlink social accounts via `/api/v1/auth/social/accounts` (the last auth
method cannot be removed until a password is set). Social login and calendar
access remain separate permissions — signing in with Google never grants
Google Calendar scopes; users explicitly connect calendars in the hub.

Email/password registration, verification, reset, logout and the existing
JWT/session behavior are untouched.

## 4. Notifications — Novu + direct email/SMS providers

`core/notifications.py` wraps the [Novu](https://github.com/novuhq/novu) REST
API (v2). The adapter defines workflow identifiers for internal notification keys,
including `booking-confirmation`, `booking-reminder`,
`booking-cancellation`, `booking-rescheduled`, `team-invitation`,
`account-security`, `welcome`, `email-verification`, `password-reset`, and
`organisation-notification`. The `booking-payment-link` and `payment-succeeded`
identifiers remain in the mapping for compatibility; the current V1 package does
not implement an end-to-end payment workflow.

* With `NOVU_API_KEY`, `queue_email()` attempts to trigger the matching Novu
  workflow. The request includes a deterministic `transactionId` derived from
  the notification key, recipient, and booking context when available. Novu
  channel providers (for example, Resend, SendGrid, SES, SMTP, Twilio, or
  Termii) are configured in the Novu dashboard. If the trigger fails, the
  application records an integration error and queues the internal email
  outbox path as a fallback.
* Without Novu: `EMAIL_PROVIDER` selects the direct sender —
  `smtp` (default), `resend` (`RESEND_API_KEY`) or `sendgrid`
  (`SENDGRID_API_KEY`).

SMS delivery is implemented in `core/sms.py`. `SMS_PROVIDER` selects
`twilio`, `africastalking`, or `termii`; the provider is auto-detected when the
variable is unset. Provider availability, regional delivery quality,
sender-ID registration, and pricing vary by account and destination. Confirm
these details with the selected provider before production use.

In-app notifications, reminder workflows (24h/1h/follow-up), configured SMS
quotas and WhatsApp booking flows are unchanged.

## 5. Payment-related metadata and current limitations

The schema retains event-type fields such as `price_cents`, `currency`,
`payment_provider`, and `requires_payment`, together with a `PaymentRecord`
model. These are compatibility fields and do not constitute an active payment
integration. The current booking engine does not initiate payment collection
or transition a booking based on `requires_payment`; the integration API does
not expose checkout or payment-ledger endpoints, and no Paystack webhook route
is registered. The outbox consumer has no active handler for
`payment.required` events. Do not use these fields to represent a payment
obligation or enable payment-required bookings in production until checkout,
provider verification, transaction reconciliation, refunds, and recovery are
implemented and tested as one end-to-end workflow.

`PAYSTACK_SECRET_KEY` is not supported by this V1 package. Remove obsolete
values from deployment secret stores unless a separate service consumes them.

## 6. Integration catalog in the application

`frontend/src/features/integrations/pages.tsx` — search + category filters
(calendar / video / CRM / chat), provider icons from the Simple Icons collection and connection states per
provider:
Available, Connected, Configuration required, Reconnect required, or
Sync error. Cards for unconfigured providers show exactly which env vars the
operator must set.

## 7. Database models added/changed

* `ConnectedAccount.source` (`direct` | `nango`) + `nango_connection_id`
  (indexed).
* `IntegrationErrorLog` — per-provider error log for integration health.
* `AuthToken` gains the `social_exchange` purpose (single-use hashed code).

Migrations: `apps/platform/migrations/0007_*` (Nango fields),
`apps/platform/migrations/0008_integrationerrorlog`,
`apps/scheduling/migrations/0007_alter_eventtype_payment_provider`,
`apps/accounts/migrations/0003_alter_authtoken_purpose`.

## 8. Inbound webhook signature requirements (fail-closed)

The inbound listeners listed below validate provider credentials or request
signatures before applying associated state changes. Missing or invalid
credentials are handled according to the provider-specific behavior shown:

| Listener | Verification | When unconfigured |
| --- | --- | --- |
| WhatsApp Cloud API (`/api/v1/public/webhooks/whatsapp`) | `X-Hub-Signature-256` (sha256=<hex>, HMAC over the **raw** body) against `WHATSAPP_APP_SECRET` (runtime setting or env var) | **503 `config_required`** — unsigned pushes are never accepted; a bad signature is 401 `invalid_signature` |
| Nango (`/api/v1/public/integrations/nango/webhook`) | `x-nango-signature` HMAC-SHA256 against `NANGO_WEBHOOK_SECRET` | **401** when the header is missing or wrong; secrets are re-fetched from the Nango API, never trusted from payloads |
| Google / Microsoft calendar pushes | channel token + channel id must match the stored `CalendarSyncState`; per-channel rate limit (30/60) | 400 `invalid_channel_token` on mismatch |
| Slack connector (devplatform `/api/v1/dev/integrations/slack`) | Slack **signing secret** enforced: `v0=` HMAC-SHA256 over `v0:{timestamp}:{body}`, timestamp within ±5 minutes (replay protection), constant-time compare; per-connector secret stored Fernet-encrypted | with a signing secret configured, a **missing header is a 401** |

Provider HTTP calls are implemented in the modules under
`backend/core/integrations/`, including `providers.py`, `calendar_sync.py`,
`nango.py`, `whatsapp.py`, `video.py`, and `crm.py`. Each wrapper should be
reviewed together with its caller and the corresponding webhook handler.
