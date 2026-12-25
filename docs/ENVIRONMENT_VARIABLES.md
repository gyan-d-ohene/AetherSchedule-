# Environment and Runtime Configuration Reference

This reference documents process-level configuration and the database-backed
runtime configuration service. The operator console may label its configuration
interface **.env Dashboard**. This is a UI label; runtime settings are persisted
in the database-backed configuration service, not in a dotenv file.
Configuration is divided into:

1. **Bootstrap store** (`/data/aether/bootstrap.json`) — created by
   `scripts/bootstrap_setup.py` and excluded from version control. The file
   contains database and Redis connection details, bootstrap cryptographic
   secrets, and a one-time setup token. It is normally created with mode `0600`;
   root-created files may use group-readable mode `0640` for the application
   container's configured group. The backend entrypoint loads this store into
   the process environment. Explicit process environment variables take
   precedence.
2. **Runtime configuration** (PostgreSQL) — mutable application settings and
   provider credentials are stored in the database-backed configuration
   service and managed through the operator console at `/ctl/env` and `/env`.
   Redis pub/sub notifies active services, which also reconcile configuration
   versions. The console label **.env Dashboard** is a user-interface term;
   runtime values are not persisted in a repository `.env` file.

Compose interpolation requires `POSTGRES_PASSWORD`. Bootstrap secrets can also
be exported to the current shell when required. Print the canonical variable
names with:

```bash
python scripts/bootstrap_setup.py --export
```

## Compose-time variables (docker-compose.yml)

| Variable | Default | Purpose |
| --- | --- | --- |
| `POSTGRES_PASSWORD` | required (`:?`) | Compose interpolation + container bootstrap. |
| `SECRET_KEY` / `JWT_SECRET` / `FERNET_KEY` | (from bootstrap store) | Boot secrets; `--export` prints them. `FERNET_PREVIOUS_KEYS` extends the MultiFernet ring. |
| `DEBUG` | `0` | Do not set `DEBUG=1` in production. Development-default boots emit an explicit warning; debug-enabled instances must not be exposed to public traffic. |
| `ALLOWED_HOSTS` | `localhost,nginx,django,fastapi` | Compose default for local/single-host operation. Set the public hostnames explicitly for the deployment. |
| `SITE_URL` / `FRONTEND_URL` | `http://localhost:8080` | Canonical URLs used in emails/links/CORS. |
| `HTTP_PORT` / `CONTROL_PORT` | `8080` / `8443` | Host ports for the two nginx vhosts. |
| `DJANGO_ADMIN_URL` | `django-admin` | Non-default URL path for the Django admin (no slashes). |
| `SEED_ON_BOOT` | `1` | Seeds non-user reference data, feature switches, templates, and CMS content. Does not create users or bookings. |
| `ENGINE_DEBUG` | unset | Engine-only: `1` re-enables localhost CORS dev origins in local development. |
| `CONTROL_HOST` | `admin.aetherschedule.com` | Console vhost server_name. |
| `CONTROL_IP_ALLOWLIST` | empty | Comma-separated operator IPs; enforced app-side (anonymous 404s). |
| `CONTROL_TOKEN_TTL_MINUTES` / `CONTROL_SESSION_MAX_HOURS` | `30` / `8` | Operator token/session caps. |
| `SSO_REQUIRE_SIGNED_RESPONSES` | `1` | SAML signed-response requirement. |
| `REPLICA_DSN` | empty | Optional engine read replica used for slot reads. |
| `LOG_LEVEL` | `INFO` | Structured logging level. |

## Optional integration credentials

The variables below are optional for installations that do not enable the
corresponding integration. Depending on the deployment, values may be supplied
at process startup or stored in the runtime configuration service.

| Group | Variables |
| --- | --- |
| AI (Aether — local open-weight model, NO external provider) | `AETHER_AI_BASE_URL` (default `http://127.0.0.1:11434`; in Docker `http://DeepSeek:11434`), `AETHER_AI_MODEL` (default `qwen2.5:0.5b-instruct`), `AETHER_AI_FALLBACK_MODELS` (default `llama3.2:1b`), `AETHER_AI_EMBED_MODEL` (default `nomic-embed-text`), `AETHER_AI_TEMPERATURE`, `AETHER_AI_TIMEOUT`, `AETHER_AI_ALLOW_REMOTE` (guard rail, default off), `AETHER_AI_KNOWLEDGE_TTL_HOURS` |
| Platform administration | `ADMIN_IP_ALLOWLIST` (comma-separated IPs/CIDRs; empty = loopback + private ranges), `DJANGO_ADMIN_URL` |
| Mobile app | `MOBILE_APP_SCHEME` (default `aether`), `MOBILE_DEEP_LINK_HOST` (App Links/Universal Links host), `MOBILE_ANDROID_PACKAGE`, `MOBILE_ANDROID_CERT_SHA256` (assetlinks.json), `MOBILE_IOS_TEAM_ID`, `MOBILE_IOS_BUNDLE_ID` (AASA), `AETHER_FCM_SERVER_KEY` (optional push delivery) |
| Calendar / video OAuth | `GOOGLE_CLIENT_ID(_SECRET)`, `MICROSOFT_CLIENT_ID(_SECRET)`, `ZOOM_CLIENT_ID(_SECRET)`, `ZOOM_WEBHOOK_SECRET` |
| CRM / chat | `HUBSPOT_*`, `SALESFORCE_*`, `SLACK_CLIENT_ID(_SECRET)`, `SLACK_DEFAULT_CHANNEL`, `CALDAV_URL/USERNAME/PASSWORD` |
| Connectors | `NANGO_HOST`, `NANGO_SECRET_KEY`, `NANGO_WEBHOOK_SECRET` (webhook returns 503 `config_required` when it is absent) |
| Notifications | `NOVU_API_KEY`, `NOVU_API_URL`, `EMAIL_PROVIDER` (smtp/resend/sendgrid), `RESEND_API_KEY`, `SENDGRID_API_KEY`, `SMTP_HOST/PORT/USER/PASSWORD/TLS` |
| SMS | `SMS_PROVIDER`, `AFRICASTALKING_*`, `TERMII_*`, `TWILIO_*` |
| Social login | `GOOGLE_OAUTH_*`, `MICROSOFT_OAUTH_*`, `GITHUB_OAUTH_*`, `APPLE_OAUTH_*`, `FACEBOOK_OAUTH_*`, `LINKEDIN_OAUTH_*`, `DISCORD_OAUTH_*`, `X_OAUTH_*`, `GITLAB_OAUTH_*`, `BITBUCKET_OAUTH_*`, `AMAZON_OAUTH_*`, `SPOTIFY_OAUTH_*`, `REDDIT_OAUTH_*`, `SLACK_OAUTH_*`, `TWITCH_OAUTH_*` |
| WhatsApp | `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_API_VERSION`, `WHATSAPP_APP_SECRET` (inbound requests are rejected when it is absent) |

`PAYSTACK_SECRET_KEY` is not a supported configuration variable in this V1
package. The current integration API does not provide a checkout or Paystack
webhook handler. Remove obsolete values from deployment secret stores unless
a separate, independently maintained payment service consumes them.

## Production boot guard

- Django defaults `DEBUG` to `0` and `ALLOWED_HOSTS` to an empty list when
  values are not supplied. The Compose file supplies development-oriented
  host defaults; operators must replace them with the deployment hostnames.
- With `DEBUG=0`, the backend refuses to start when required secrets are
  missing or use known development defaults, when `FERNET_KEY` is absent, when
  `ALLOWED_HOSTS` is empty, or when it contains the wildcard `*`.
- With `DEBUG=1` and development defaults, startup proceeds and emits an
  `aether.boot` warning. Do not expose such an instance to public traffic.
- The engine's localhost CORS origins are enabled only when
  `ENGINE_DEBUG=1`.
