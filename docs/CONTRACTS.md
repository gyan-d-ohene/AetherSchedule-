# AetherSchedule V4 — API Contract Reference

> **V5 NOTE — Operator console retired.** The `/ctl/*` control plane, the separate
> control server (`config.control_settings` / `config.control_wsgi`) and the React console
> were consolidated into the hardened **Django administrator panel**
> (`apps.control.admin_site`, mounted at `DJANGO_ADMIN_URL`). Any section below describing
> `/ctl/…` routes or the console host describes the pre-V5 architecture and is retained for
> historical reference only.

## Scope and conventions

Base API prefix: `/api/v1`. Unless an endpoint is explicitly marked public, requests require an authenticated user, scoped API key, or service-specific token. JSON is the default request and response format.

Errors use the envelope `{"error": {"code": string, "message": string, "details": optional}}` with an HTTP status appropriate to the failure. Paginated collection responses use `{"items": [...], "total": n, "page": p, "page_size": s, "pages": n}`.

The live OpenAPI documents and route definitions are authoritative for deployed request and response schemas. This reference records the principal application contracts; verify permission requirements and provider dependencies against the implementation before integrating.

Framework: views use `core.api.api_route(methods, auth=, perm=, staff=, rate=)`; request body dict at `request.json`;
`request.auth` = AuthContext; `request.org` set when perm given (URL kwarg `org_slug`). Raise `core.api.ApiError(status, code, msg)`.
Pagination helper: `core.api.paginate(request, queryset, serializer)`.

Auth model: JWT access (15m, carries `sid` — session-bound: logout/password
change/suspension kill it immediately) + rotating refresh w/ reuse detection.
2FA challenge token (typ=challenge). Browsers receive the refresh token as an
httpOnly `SameSite=Lax` cookie `aether_rt` (path `/api/v1/auth/`) in addition
to the JSON body (SDK/CLI clients use the body token).

## accounts.api — URLs at apps/accounts/urls.py (prefix /api/v1)

| Method/Path | auth | Notes |
|---|---|---|
| POST /auth/register | public, rate RATE_LIMIT_REGISTER | body {email,password,full_name,tos_accepted,privacy_accepted} → 201 {user:{id,email,...}, verification_sent:true}. Uses services.register_user. |
| POST /auth/verify-email | public | {token} → 200 {verified:true} |
| POST /auth/resend-verification | user | 204 |
| POST /auth/login | public, rate RATE_LIMIT_LOGIN | {email,password,remember?} → needs 2fa: 200 {challenge_required:true, challenge_token}; else {access, refresh, user} |
| POST /auth/2fa/challenge | public | {challenge_token, code? , recovery_code?} → {access, refresh, user}. Rate limit 5/300s per IP+email; failures feed the shared account lockout (reason 2fa_failed). |
| POST /auth/token/refresh | public | {refresh} OR the `aether_rt` cookie → {access, refresh} (both rotated); 401 refresh_reuse on reuse |
| POST /auth/logout | user | {refresh?} → revoke current session family; 204 |
| GET /me | user | user profile object |
| PATCH /me | user | partial profile update (services.update_profile) |
| GET /me/sessions | user | list sessions (id, device, ip, created_at, last_seen_at, revoked) |
| DELETE /me/sessions/{id} | user | revoke one; POST /me/sessions/revoke-others → {revoked:n} |
| GET /me/login-history | user | last 50 login attempts |
| POST /me/password | user | {current_password,new_password} — invalidates other sessions (pass current family) |
| POST /auth/forgot-password | public rate 10/3600 | {email} → always 200 {status:"ok"} |
| POST /auth/reset-password | public | {token,new_password} → 200; invalidates sessions |
| POST /me/2fa/enroll | user | {password} → {secret, otpauth_uri, qr_png_base64} — the account password is required |
| POST /me/2fa/activate | user | {code} → {recovery_codes:[10]} |
| POST /me/2fa/disable | user | {password} → 204 |
| POST /me/2fa/recovery-codes/regenerate | user | {password} → {recovery_codes} |
| GET /me/export | user | GDPR JSON export (services.export_user_data) |
| POST /me/delete-account | user | {password} → 204 (soft delete grace) |
| POST /me/avatar | user | multipart field `file`; magic-byte validation (PNG/JPEG/WebP), ≤2 MB, per-user rate limit → {avatar_url}; DELETE → 204 (clears) |
| GET /me/notifications → platform (see below) |
| GET /me/overview | user | dashboard payload: today's bookings, upcoming 10, checklist, unread notifications count |

Queue transactional email through `core.mail.queue_email(...)` rather than
sending directly from a request handler. When Novu is configured, the adapter
attempts the corresponding workflow; otherwise, or when the trigger fails, the
message is queued through the internal outbox. The `verify_email` and
`reset_password` templates require their corresponding verification or reset
URLs in the template context. Organization invitation acceptance is handled by
`orgs.services.accept_invitation`.

## orgs.api — apps/orgs/urls.py (prefix /api/v1/orgs)

| Method/Path | auth/perm | Notes |
|---|---|---|
| GET /orgs | user | orgs the user belongs to (membership list) |
| POST /orgs | user | {name, description?} → services.create_org (auto personal org exists) |
| GET /orgs/{org_slug} | perm org.view | org object incl. branding |
| PATCH /orgs/{org_slug} | perm org.edit | branding fields, settings (colors, logo path?, custom_domain, timezone, locale, week_start, currency, description, name) |
| DELETE /orgs/{org_slug} | perm org.delete (owner) | soft delete grace (status deleted + deleted_at) |
| GET /orgs/{org_slug}/members | perm org.view | membership list + user summary |
| PATCH /orgs/{org_slug}/members/{membership_id} | perm org.members.remove (role change too) | {role} via services.set_member_role; DELETE removes member (not owner) |
| POST /orgs/{org_slug}/members/{membership_id}/remove | perm org.members.remove | remove member |
| POST /orgs/{org_slug}/invitations | perm org.members.invite | {email, role} → creates invite + queue_email org_invitation {invite_url: SITE_URL/invite/accept?t=RAW, org_name, inviter_name, role}; 201 invite (no raw token in response) |
| GET /orgs/{org_slug}/invitations | perm org.view | pending list |
| POST /orgs/{org_slug}/invitations/{id}/resend | perm org.members.invite | rate-limited, new token |
| POST /orgs/{org_slug}/invitations/{id}/revoke | perm org.members.invite | delete row |
| POST /invitations/accept | user | {token} → membership (public-ish: auth user) |
| POST /invitations/decline | user | {token} |
| GET /orgs/{org_slug}/teams | perm teams.view | team list w/ member counts |
| POST /orgs/{org_slug}/teams | perm teams.manage | {name, description?, color?, manager_id?} → services.unique_team_slug |
| PATCH /orgs/{org_slug}/teams/{team_slug} | perm teams.manage | incl. round_robin_config {window_days,max_per_period,weights} |
| DELETE /orgs/{org_slug}/teams/{team_slug} | perm teams.manage | soft delete |
| POST /orgs/{org_slug}/teams/{team_slug}/members | perm teams.manage | {user_id, role} add |
| DELETE /orgs/{org_slug}/teams/{team_slug}/members/{user_id} | perm teams.manage | remove |
| GET /orgs/{org_slug}/roles | perm org.view | roles incl. system templates |
| POST /orgs/{org_slug}/roles | perm org.roles.edit | {name, permissions[]} → key="custom:<slug>" |
| PATCH/DELETE /orgs/{org_slug}/roles/{key} | perm org.roles.edit | custom roles only |
| GET /orgs/{org_slug}/audit | perm org.audit.view | paginated audit_logs w/ filters (action, actor, date range, q search in metadata) |
| GET /orgs/{org_slug}/audit/export?format=json\|csv | perm org.audit.view | streaming export of the audit trail, capped at 50,000 rows |
| GET/PATCH /orgs/{org_slug}/security | perm org.edit | org security policy: {require_2fa, ip_allowlist (CIDR list), session_max_days (1–365), audit_retention_days, data_retention_days}. PATCH returns the updated dict; enforcement: login 403 `2fa_required` until the member confirms 2FA, 403 `ip_not_allowed` outside the CIDR list, new session TTLs capped by the smallest `session_max_days` across the user's active orgs, `platform.prune_user_audit_events` prunes by retention daily 03:30 |
| GET /orgs/{org_slug}/export | perm org.export | JSON export (services.org_export) |
| POST /orgs/{org_slug}/transfer-ownership | perm org.owner_transfer | {user_id} |
| GET /orgs/{org_slug}/onboarding | user member | checklist state; POST /orgs/{org_slug}/onboarding/complete |

Org queryset isolation: ALWAYS filter by memberships of request.auth.user_id unless platform admin. If user has no membership → 404 (not 403!) to avoid org enumeration.

## scheduling.api — apps/scheduling/urls.py (prefix /api/v1)

Event types:
| POST/GET /event-types?org_slug= | perm event_types.manage (list: view) | body {name,slug?,duration_minutes?,duration_options?,location_type,location_value?,color?,visibility,questions?,confirmation_message?,redirect_url?,reminders?,buffer_*,minimum_notice_minutes,booking_horizon_days,capacity,requires_approval,requires_payment,team_slug?} → validate questions via shared validator |
| GET /event-types/{id} | member (org view) | full config + usage stats (bookings count 30d, conversion) |
| PATCH /event-types/{id} | perm event_types.manage | |
| DELETE /event-types/{id} | perm | soft delete; POST .../restore |
| POST /event-types/{id}/archive | perm | status archived |
| POST /event-types/{id}/duplicate | perm | deep copy slug+"-copy" |
| POST /event-types/{id}/transfer | perm org.edit | {team_slug? or owner_user_id?} ownership transfer |

Availability:
| GET /availability | user | schedules list w/ rules (both `start_time`/`end_time` and dashboard `start`/`end` aliases), `overrides`, and `blocked_ranges` |
| POST /availability | user | {name?, timezone, rules:[{day_of_week,start_time,end_time}], is_default?} for request user |
| GET/PATCH /availability/{schedule_id} | user (own) | GET returns rules + overrides + blocked_ranges; PATCH transactionally replaces rules / overrides / blocked_ranges when those keys are present (absent keys untouched) |
| POST /availability/{schedule_id}/default | user | set default |
| POST /availability/{schedule_id}/overrides | user | {date, start_time?, end_time?, is_unavailable, reason?} (dashboard aliases {date, start, end, is_off?} accepted) |
| DELETE /availability/overrides/{id} | user | |
| GET/POST /blocked-dates | user | {start_at,end_at,reason} (multi-day ok) |
| DELETE /blocked-dates/{id} | user | |

Bookings (host side). Lifecycle split: **Django proxies reschedule/cancel to
the FastAPI engine** through `core.engine_client.engine_request` (which
forwards the caller's `Authorization`/`X-API-Key` headers to the engine, the
same constraint-guarded code path as public booking); **complete, no-show and
approve are ORM-local** in Django (direct status update + `booking_events`
row + outbox webhook dispatch, which is safe because completed/no-show rows no
longer hold slots). Everything else below is Django ORM.
| GET /bookings | user/org perms | filters: status, event_type, host, date range, attendee q, org_slug for org-wide (perm bookings.view_all) — paginate |
| GET /bookings/{id} | host or org bookings.view_all | detail + events trail |
| POST /bookings/{id}/notes | host | {internal_notes} + booking_events note_added |
| POST /bookings/{id}/complete | host | ORM-local: mark completed + booking_events + outbox webhook (completed rows no longer hold slots) |
| POST /bookings/{id}/no-show | host | same (marks no_show) |
| POST /bookings/{id}/approve | host | same (pending_approval → confirmed) |
| POST /bookings/{id}/reschedule | host | PROXY to engine POST /api/v1/sched/bookings/{id}/reschedule (via core.engine_client) |
| POST /bookings/{id}/cancel | host | PROXY to engine |
| POST /bookings/{id}/reassign | host/org | {host_user_id} → ORM host update (overlap guarded) + booking_events reassigned |
| POST /bookings/{id}/resend-confirmation | host | queue_email booking_confirmation (reuse scheduling.services.send_booking_confirmation_email) |
| POST /bookings/{id}/remove-attendee | host (group) | remove ONE seat of a group booking (alias: `POST /bookings/{id}/attendees/remove`); body {attendee_email} or {attendee_id}; removing the last remaining seat → 400 cannot_remove_last_attendee (cancel the booking instead) |
| GET /bookings/export | host/org | ?format=csv|json streamed (filters like list) — permission-checked |
| GET /bookings/{id}/ics | host | ics file response |

Calendar:
| GET /calendar?org_slug=&team_slug=&month=YYYY-MM | member | month/week/day views data: bookings + blocked dates + event type colors |

Waitlist (host view):
| GET /waitlist?event_type_id= | host/org | entries |
| DELETE /waitlist/{id} | host | remove |
| POST /waitlist/{id}/promote | host | manual promote → services.promote_waitlist |

Series:
| POST /bookings/{id}/make-series | host | {rrule, count?} → BookingSeries + instances (respect conflicts) |
| GET /series?org_slug= | member | list |
| DELETE /series/{id} | host | cancel series (future instances cancelled) |

Routing forms:
| GET/POST /routing-forms?org_slug= | perm event_types.manage | {name, slug, questions, rules:[{when:{qid,op,value},then:event_type_id}], default_event_type_id} |
| PATCH/DELETE /routing-forms/{id} | perm | |

Customers:
| GET /customers?org_slug= | perm bookings.view_all | derived: attendee_email distinct w/ counts, first/last booking, no_shows; search q; paginate |
| GET /customers/{email} | perm | booking history for that email (org-scoped) |
| POST /customers/{email}/notes | — | (store in booking internal notes? keep simple: skip) — implement only GET |

Resources:
| GET/POST /resources?org_slug= | perm resources.view/manage | {name,type,description,capacity,timezone} |
| PATCH/DELETE /resources/{id} | perm resources.manage | soft delete |
| GET/PUT /resources/{id}/availability | perm resources.manage | rules [{day_of_week,start_time,end_time}] |
| POST /resources/{id}/overrides | perm | {date,is_unavailable,start_time?,end_time?} |
| GET /resources/{id}/reservations | perm resources.view | upcoming bookings w/ this resource |

## control.api — apps/control/urls.py (SEPARATE control server :8100)

The operator surface MOVED here from the public API (the public server no
longer mounts `/api/v1/platform/*`). Served only by
hardened Django administrator panel (apps.control.admin_site, session-auth) behind the
admin.aetherschedule.com vhost. Auth = `ctl` tokens only (password + mandatory
TOTP login, 30-min access / 8-h session, IP allowlist at the edge). Every
mutation is audited with `ctl.*` / `ai.*` actions.

Auth:
| POST /ctl/auth/login | public (rate 10/300 per IP) | {email, password, totp_code} → {token(30m), operator} + refresh cookie (httpOnly, /ctl/auth/, SameSite=Strict) |
| POST /ctl/auth/refresh | cookie | rotate refresh (reuse ⇒ session revoked) → new token |
| POST /ctl/auth/logout | ctl | revoke session, clear cookie |
| GET  /ctl/auth/session | ctl | {operator, ai status} |

BI & operators:
| GET  /ctl/overview | ctl | Platform usage metrics, security events, system health, and recent operational activity |
| GET  /ctl/users / orgs / teams / bookings / event-types / resources | ctl | same filters + pagination as before |
| POST /ctl/users/{id}/action / orgs/{id}/action / bookings/{id}/action | ctl | Audited operator actions. User actions include `revoke_sessions`; suspended users are rejected during token authentication. Payment-administration routes are not exposed. |
| POST /ctl/users/bulk | ctl | {user_ids[], action: suspend\|unsuspend\|revoke_sessions, reason?} — capped at 200 users per call, per-user audit rows, per-id failure reporting |
| GET  /ctl/audit | ctl | filter action, format=csv export |
| GET  /ctl/security-events | ctl | audit action=security.event |
| GET  /ctl/system-health | ctl | components + celery depth + outbox |
| GET  /ctl/analytics/overview, /ctl/analytics/charts?name=…, /ctl/search | ctl | BI chart registry |
| GET  /ctl/entitlements/{org_slug} | ctl | effective access profile and usage snapshot |

The operator entitlement endpoint returns the organization-level effective access profile and current usage snapshot. Persisted legacy identifiers are retained for compatibility and do not define a public pricing catalogue.
| GET /ctl/operators, POST /ctl/operators, PATCH /ctl/operators/{id} | ctl (superadmin) | manage platform staff and their console role (superadmin/operator); role changes revoke live sessions |

BI report builder:
| GET  /ctl/reports/types | ctl | metric registry (10 metrics) |
| POST /ctl/reports/run | ctl | {report_type, range_days, filters, format} → rows | csv |
| GET/POST /ctl/reports/saved · DELETE /ctl/reports/saved/{id} · POST /ctl/reports/saved/{id}/run | ctl | persisted report definitions |

AI copilot:
| GET  /ctl/ai/status | ctl | {configured, provider, model, mode, auto_approve_max_risk} |
| POST /ctl/ai/mode | ctl | {mode: chat|autonomous, auto_approve_max_risk 0-3} — audited |
| GET/POST /ctl/ai/threads · GET /ctl/ai/threads/{id}/messages · POST /ctl/ai/threads/{id}/chat | ctl | OpenAI chat-completions with tool-calling; read tools run inline, mutations become proposals |
| GET  /ctl/ai/actions?status= | ctl | proposal queue |
| POST /ctl/ai/actions/{id}/approve | ctl | risk ≥ 2 ⇒ {password, totp_code} re-auth required; executes + audits |
| POST /ctl/ai/actions/{id}/reject | ctl | records decision |

Entitlement resolution is centralized in `core/entitlements.py`. The current resolver returns the `Standard` feature profile and usage counters. Validate deployment-specific configuration against the running service; do not infer access or commercial terms from historical database fields.
* POST /invitations → max_members · POST /api-keys → api_access feature
* POST /webhooks → webhooks feature · PATCH org custom_domain → custom_domain feature

## User and organization platform API — `apps/platform/urls.py`

These routes are mounted under `/api/v1`. Platform-administration routes are not mounted by the public application.

User-level (auth user):
| GET /notifications | user | list (unread first) |
| POST /notifications/{id}/read | user | ; POST /notifications/read-all |
| GET /api-keys?org_slug= | perm api_keys.manage | |
| POST /api-keys | perm | {name, scopes[], expires_at?} → 201 {id, key: "aeth_<prefix>.<secret>", prefix} raw shown ONCE; secret_enc via Fernet; key_hash=sha256(raw) |
| DELETE /api-keys/{id} | perm | revoke (revoked_at) |
| GET /webhooks?org_slug= | perm webhooks.manage | |
| POST /webhooks | perm | {url, events[]} → 201 {webhook, secret: raw once} (Fernet enc) |
| PATCH /webhooks/{id} | perm | {url?, events?, is_active?} |
| DELETE /webhooks/{id} | perm | |
| GET /webhooks/{id}/deliveries | perm | delivery log paginate |
| POST /webhooks/{id}/test | perm | send test event |
| GET /feature-flags | user member of org | effective flags for org |
| GET /reports/scheduled?org_slug= | perm reports.manage | |
| POST /reports/scheduled | perm | {report_type, format, filters, schedule_cron?} |
| DELETE /reports/scheduled/{id} | perm | |
| GET /reports/generated?org_slug= | perm reports.manage | download center list |
| GET /reports/generated/{id}/download | perm reports.manage | FileResponse (permission: own org / own user) |
| POST /reports/generate | perm | one-shot {report_type, format, filters} → generates now (streamed or saved) |

Public endpoints (no authentication):
| GET /public/site | public | {site_name, logo, favicon, support_email, testimonials(published), banner, registration_open, default_locale, locales:["en","zh-hans","es","fr","de","ja"]}; an optional `org` object is returned for a matching active custom domain |
| GET /public/legal/{slug} | public | legal page |
| POST /public/analytics/events | public rate 120/60 | {event_type, org_slug?, event_type_id?, properties?} → insert analytics_events |
| GET /public/booking-page/{org_slug} | public | org-level booking page: org profile + org-wide public/active event types, host fields from the org owner (first active member fallback), `members[]` list — used by the SPA and widget.js default mode |
| GET /public/booking-page/{org_slug}/{user_slug} | public | {org branding, host {name, avatar, timezone, bio}, event types public list w/ duration_options, questions only for detail via engine slots} |
| GET /public/booking-page/{org_slug}/team/{team_slug} | public | same for team |
| GET /public/bookings/{id}/ics?t= | public (mgmt token) | ICS file (verify via core.securetokens) |
| GET /uploads/avatars/{filename} | public | Serves avatar files resolved within `UPLOADS_DIR/avatars`; path traversal is rejected. |
| GET /feeds/{token}.ics | public | user ICS feed via calendar_feed_token |
| POST /public/routing/{org_slug}/{slug}/evaluate | public | {answers} → rules engine (first matching rule; ops: eq, neq, in, contains, gt, lt) → {event_type_id, event_type:{slug,...}} |

Organization analytics (authenticated):
| GET /analytics/user?from=&to= | user | own bookings counts/trend/heatmap/event perf/customers retention |
| GET /analytics/org/{org_slug}?from=&to= | perm analytics.view | all org charts (uses services.analytics) |

## Operator control plane (`/ctl/*`)

Platform-administration routes are mounted only by the separate control-plane Django application. The public application does not mount the legacy `/api/v1/platform/*` administration routes; requests to those paths are not supported. Control-plane authentication, IP restrictions, role scopes, and the primary operator workflows are described in `ADMINISTRATOR_GUIDE.md` and `SECURITY.md`.

The control-plane route table is defined in `backend/config/control_urls.py`. Principal route groups include authentication and session management, operator accounts, runtime configuration, reports, entitlements, AI proposals, user and organization administration, audit and security events, feature flags, legal pages, CMS testimonials, analytics, system health, data export, and developer-platform operations.

The following administrative API is not exposed: legacy pricing-plan CRUD. The current public-site response does not include `pricing_plans`, the seed command deactivates legacy pricing-catalogue rows, and effective access-profile resolution is handled by `backend/core/entitlements.py`. Historical plan identifiers remain in selected database fields for compatibility only.

CSV export helper: `apps.platform.services.reports.stream_csv(rows, filename)`; generated report files are written to the configured reports directory.

Serializer conventions: response dictionaries are constructed by endpoint-specific serializer helpers. Datetimes are serialized with ISO 8601 formatting; UUID values are serialized as strings.


## Integration API — `apps/platform/integrations_api.py` (prefix `/api/v1`)

Org scope travels via `?org_slug=` / body `org_slug`. Error envelope unchanged
(`{"error": {code, message, details}}`). New structured denial:

```
403 {"error": {"code": "entitlement_required", "message": ...,
      "details": {"feature": "...", "access_profile": "standard"}}}
```

| Method + path | Auth | Purpose |
| --- | --- | --- |
| GET `/integrations` | user | Provider catalog + personal/org ConnectedAccounts (secrets never returned) |
| POST `/integrations/{provider}/authorize` | user | OAuth authorize URL (signed single-use state, 10 min TTL) |
| GET `/public/integrations/callback/{provider}` | public | OAuth redirect target → encrypted account + calendar discovery + push watch |
| POST `/integrations/caldav` | user | CalDAV username + app-password (Fernet-encrypted) |
| POST `/integrations/{id}/disconnect` / `refresh` / `primary` / `conflicts` / `sync` / `busy` | user | Account lifecycle |
| POST `/public/webhooks/{google,microsoft,zoom,whatsapp}` | public | Calendar, video, and messaging provider callbacks; behavior is provider-specific |
| GET `/aether-x/status` · `GET/POST/PATCH/DELETE /aether-x/sessions...` · `POST /aether-x/chat` (SSE) · `GET/POST /aether-x/autonomous/...` | user | Aether X chat + autonomous rules/actions (subject to organization policy and configured usage limits) |
| POST `/public/aether-x/concierge` | public | Widget concierge NL → event type + ranked slots |
| GET/POST `/polls` · GET `/public/polls/{token}` · POST `/public/polls/{token}/vote` | user / public | Group polls; consensus auto-books + invites |
| POST `/migrations/import` · GET `/migrations` | user | Calendly / Cal.com importer + receipts |
| GET/PUT `/orgs/{slug}/sso` · POST `/orgs/{slug}/sso/verify-domain` | org admin | SAML/OIDC config, SP metadata, DNS TXT verification |
| GET `/public/sso/{slug}/metadata` · `login` · `acs` | public | SP metadata export, SSO start, Assertion/Token consumer (JIT provisioning) |
| POST `/orgs/{slug}/erasure` · GET `/orgs/{slug}/export` | org admin | GDPR right-to-erasure + data portability |
| GET `/workflows` | org member | Reminder/follow-up runs + SMS quota |

## Scheduling engine API — `/api/v1/sched`

| Method + path | Change |
| --- | --- |
| POST `/recommendations` | `mode: "focus"` → Batch-My-Meetings ranking (adjacency scoring, `max_meeting_hours_per_day`, `max_consecutive_calls` caps, human-readable reasons). **Current contract: requires calendar authorization** (self / shared-org / platform-admin; API keys need `read:availability` + org match) and clamps the requested window to 31 days — also enforced on `POST /solver/schedule-multi`. |
| waitlist claims | Claiming a promoted slot requires the signed offer token from the promotion email (`k=waitlist_offer` HMAC over SECRET_KEY, single-use) **and** a fresh ALTCHA solution; per-IP rate limits apply. |
| availability internals | `user_busy()` now unions `external_busy_blocks` (mirrored Google/Outlook/CalDAV busy) — external meetings block slots engine-wide. |
| event_types | Additional fields include `mode` (single/round_robin/collective), `video_provider`, `price_cents`, `currency`, `payment_provider`, `requires_payment`, and `cancellation_policy`. Payment-related fields are retained as schema metadata; a complete checkout lifecycle is not exposed by the current integration API. |
| booking lifecycle | `pending_payment` remains in the booking status vocabulary for compatibility. The current booking engine does not initiate a payment transition from `requires_payment`, and the outbox consumer does not implement a `payment.required` handler. Do not use payment-related event-type fields as an active payment workflow. |
