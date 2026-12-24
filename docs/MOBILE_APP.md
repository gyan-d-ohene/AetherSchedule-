# Aether Mobile App — documentation

**Version:** V5.0 · **Stack:** Flutter (Dart) app + Django backend (`apps.mobile`) + scheduling engine

The Aether mobile app is a consumer booking super-app with a TikTok-style discovery feed.
Registered businesses (organizations created on the website back-office) get an app-native
profile automatically; **only businesses can publish** video posts and stories. Users search,
chat and book inside the app — no website visit required.

---

## 1. Product surfaces

### 1.1 For customers

| Feature | Details |
| --- | --- |
| For You / Following feed | Full-screen vertical video pager; like (optimistic + server resync), comments, share (deep link), follow, Book |
| Discover | Search businesses (name, tagline, tags, city), category chips, featured businesses, story ring, trending videos |
| Business profile | Cover/logo header, stats (rating, followers, posts), bookable services with prices, reviews with business replies, about + opening hours |
| Booking | Slot picker (day strip + time grid over the engine), animated confirmation, my-bookings with cancel + rebook |
| Chat | Customer ↔ business threads; attach any upcoming booking as a card; unread badges; read receipts |
| **Aether AI** | The platform's own AI (local open-weight model, no external provider). Chat in natural language: find businesses, check availability, **book/cancel by conversation**, ask platform questions. Deep DB-persisted memory ("what do you remember about me"), conversation history, delete one conversation or all history, memory sheet with per-item forget + forget-all. Entry: Inbox → "Aether AI". Screen: `features/ai/ai_chat_screen.dart`; API: `core/ai_api.dart` (`/api/v1/ai/*`). |
| Stories | Story ring (unseen gradient), Instagram-style viewer with progress bars, auto-advance, view tracking, Book-on-story |
| Codes | Paste anything (code, `aether://book/CODE`, `https://host/b/CODE`) into "Have a code?" — resolves and jumps to booking |
| Notifications | Server-persisted notification list + FCM device registration |
| Profile | Identity, business tools, sign-out |

### 1.2 For businesses (org members)

| Feature | Details |
| --- | --- |
| Business console | Tabbed: Analytics, Appointments, Codes, Studio |
| Analytics | Views/likes/comments/shares (30d), bookings by status, book-tap conversion, top posts |
| Appointments | Upcoming/today/past with confirm / cancel actions |
| Booking codes | Mint 8-char codes (lookalike-free alphabet), deep links, scan analytics |
| Studio | Publish videos (with cover) to the feed; publish 24h stories |

### 1.3 For developers

* Official Dart SDK: `sdk/dart/aether_sdk` (mirrors Python/TypeScript SDKs).
* The developer platform (API keys with scopes/rotation/IP allowlists, OAuth apps, webhooks, MCP)
  is unchanged in capability and reachable from the web app + `docs/DEVELOPER_PLATFORM.md`.

---

## 2. Backend contract — `/api/v1/mobile/*`

Auth model: the platform JWT session family (access + rotating refresh bound to a `UserSession`
row) — identical to the SPA. Login returns `access`, `refresh`, `user`, and `mode` (`orgs[]`
the caller manages; non-empty unlocks the business console). Every 401 in the app transparently
rotates the refresh token once, then replays the original request.

### 2.1 Endpoints

| Method & path | Auth | Purpose |
| --- | --- | --- |
| `POST /auth/login` | public | email+password → session pair + mode (2FA challenge honoured) |
| `POST /auth/refresh` | public | rotate refresh → new pair |
| `POST /auth/register` | public | create a customer account |
| `POST /auth/logout` | user | revoke the current (or given) session |
| `GET  /auth/session` | user | current user + mode |
| `GET  /discover/home` | public | categories, featured businesses, trending posts, story ring |
| `GET  /discover/search?q&category&city` | public | businesses + videos |
| `GET  /businesses/<slug>` | public | full profile (about, hours, services, tags) |
| `GET  /businesses/<slug>/posts` | public | org feed, paginated |
| `GET  /businesses/<slug>/reviews` | public | reviews with replies |
| `POST /businesses/<slug>/follow` | user | toggle follow |
| `POST /businesses/<slug>/review` | user | create review (1/1 per user), recomputes aggregates |
| `GET  /feed/videos?tab=for_you|following&offset&page_size` | public | ranked feed (engagement score in SQL) |
| `POST /posts/<id>/like` | user | toggle like |
| `POST /posts/<id>/view` | public(+user) | impression tracking (`watched_seconds`) |
| `POST /posts/<id>/share` | user | increments shares, returns share text + deep link |
| `GET/POST /posts/<id>/comments` | public/user | list / create comments |
| `GET  /stories` | user | aggregated story ring |
| `GET  /businesses/<slug>/stories` | public | active stories for an org |
| `POST /stories/<id>/view` | user | story view (dedup per user) |
| `GET/POST /chat/conversations` | user | list / open with `org_slug` |
| `GET/POST /chat/conversations/<id>/messages` | user | list / send (`text`, `media`, `booking_card`) |
| `POST /chat/conversations/<id>/read` | user | mark read (per side) |
| `GET  /bookings` | user | my bookings (`status=upcoming` filter) |
| `POST /bookings/create` | user | create booking via engine (attendee from session) |
| `POST /bookings/<id>/cancel` · `/reschedule` | user | owner-only proxy to the engine |
| `GET  /event-types/<id>/slots` | user | engine slots proxy |
| `POST /business/<slug>/posts` (multipart) | org member | publish video (≤120 MB, mp4/mov/webm + cover) |
| `DELETE /business/posts/<id>/delete` | org member | remove post |
| `POST /business/<slug>/story` (multipart) | org member | publish 24h story |
| `GET  /business/<slug>/dashboard` | org member | analytics payload |
| `GET  /business/<slug>/appointments` | org member | org-side bookings (`scope=upcoming|today|past`) |
| `POST /business/<slug>/appointments/<id>/action` | org member | confirm / cancel / complete |
| `GET/POST /business/<slug>/codes` | org member | list / mint booking codes |
| `PATCH /business/<slug>/profile` | org admin/manager | update consumer profile |
| `GET/POST /notifications…` | user | list / read / read-all |
| `POST /devices` · `/devices/unregister` | user | FCM/APNs token registry |
| `POST /link/resolve` | public | resolve a booking code out of arbitrary text |
| `GET  /uploads/mobile/<videos\|images\|stories>/<file>` | public | media serving (range requests on) |

### 2.2 Rate limits

Per-IP sliding windows apply through `core.ratelimit` (login `20/300`, register `10/300`,
booking create `12/300`, feed `120/60` …). The store is Redis; on store outage the limiter
fails **open** with a warning (nginx edge limits still apply).

### 2.3 Publishing rules

* Posts/stories hang off the **organization**, never a bare user; the backend verifies org
  membership (`owner` or active `Membership`) for every publish/manage call.
* Video types validated by extension (`.mp4 .mov .webm .m4v`), ≤120 MB; images
  (`.jpg .jpeg .png .webp`) ≤12 MB; files stored under `UPLOADS_DIR/mobile/<videos|images|stories>/`
  with UUID names, served with `Accept-Ranges` for scrubbing.
* Publishing notifies followers (persisted `NotificationItem` + FCM when `AETHER_FCM_SERVER_KEY`
  is set; delivery failures never break the request).

---

## 3. Deep links & booking codes

Every business can mint codes (8 chars, lookalike-free alphabet `ABCDEFGHJKMNPQRSTUVWXYZ23456789`).
A code travels as:

```
aether://book/CODE                     custom scheme (in-app shares)
https://<deep-link-host>/b/CODE        universal / app link
<any text containing CODE>             pasted into the "Have a code?" sheet
```

Backend routes (public):

* `GET /.well-known/assetlinks.json` — Android App Links verification (fill
  `MOBILE_ANDROID_PACKAGE` + `MOBILE_ANDROID_CERT_SHA256`).
* `GET /.well-known/apple-app-site-association` — Apple AASA (fill `MOBILE_IOS_TEAM_ID`
  + `MOBILE_IOS_BUNDLE_ID`).
* `GET /b/<code>` — landing page: auto-opens the custom scheme, falls back to the web booking
  page; returns 404 for unknown/expired codes. Each resolution increments `scans` for attribution.
* `POST /api/v1/mobile/link/resolve` — resolver used by the app; accepts a raw code, scheme
  link, https link, or any text containing a valid code (regex mirrors the code alphabet).

In-app flow: anonymous users are sent to sign-in with the target remembered; authenticated users
jump straight to the service slot picker.

---

## 4. App architecture (`mobile/`)

```
mobile/
├── lib/
│   ├── main.dart               ProviderScope + MaterialApp.router + deep-link listener
│   ├── core/
│   │   ├── config.dart         --dart-define config (base URL, hosts, media URL builder)
│   │   ├── api_client.dart     dio + auth interceptor (refresh-on-401 + replay), ApiException
│   │   ├── aether_api.dart     typed API surface for apps.mobile
│   │   ├── token_store.dart    flutter_secure_storage-backed token/session persistence
│   │   ├── models.dart         Business / VideoPost / Story / Conversation / Booking …
│   │   ├── router.dart         go_router provider, auth-aware redirects (refreshListenable)
│   │   ├── deep_link.dart      app_links ingestion + code extraction (regex mirrors backend)
│   │   └── theme.dart          dark cinematic identity (indigo #6D5CFF, teal #25F4EE, pink #FF2D6C)
│   ├── state/auth_controller.dart   Riverpod AsyncNotifier session state
│   └── features/
│       ├── onboarding/         animated splash
│       ├── auth/               login / register
│       ├── shell/              bottom-nav shell (location-driven)
│       ├── feed/               TikTok-style pager + comments sheet + follow pill
│       ├── discover/           search, categories, featured, business detail + header
│       ├── stories/            ring + full-screen viewer
│       ├── booking/            slot picker, confirmation, my bookings
│       ├── chat/               conversations + thread (booking cards)
│       ├── business/           console (analytics/appointments/codes/studio) + composer
│       ├── profile/            profile, settings, notifications
│       └── redeem/             code redemption sheet + deep-target handling
├── android/app/src/main/AndroidManifest.xml   scheme + App Links intent filters
└── ios/Runner/Info.plist                      URL scheme + AssociatedDomains
```

State management is Riverpod 2 (`AsyncNotifier` for auth, providers for services);
navigation is go_router with a single ShellRoute; animations: elastic like-button, hero logos,
animated tab transitions, shimmer skeletons, animated confirmation.

### 4.1 Build

```bash
cd mobile
flutter pub get
flutter run \
  --dart-define=AETHER_BASE_URL=http://10.0.2.2:8000 \
  --dart-define=AETHER_DEEP_LINK_HOST=link.aetherschedule.com

flutter build apk --release          # Android
flutter build ipa                    # iOS (requires signing profile)
```

Defaults: base URL points at the Android-emulator host alias (`10.0.2.2:8000`).

### 4.2 Store/asset verification checklist

1. Backend env: `MOBILE_ANDROID_PACKAGE=com.yourco.app`,
   `MOBILE_ANDROID_CERT_SHA256=<play signing cert sha256>`, `MOBILE_IOS_TEAM_ID`,
   `MOBILE_IOS_BUNDLE_ID`, `MOBILE_DEEP_LINK_HOST`.
2. Deploy behind TLS; verify `https://<host>/.well-known/assetlinks.json` and
   `…/apple-app-site-association` return 200 with the right identities.
3. Android `intent-filter android:autoVerify="true"` must match `MOBILE_DEEP_LINK_HOST`.
4. iOS `AssociatedDomains` entry must match, with the AASA reachable (no redirects).

---

## 5. Maintenance tasks (Celery beat)

| Task | Schedule | Purpose |
| --- | --- | --- |
| `mobile.purge_expired_stories` | hourly | deletes stories past `expires_at` |
| `mobile.feed_maintenance` | daily 04:20 | prunes feed impressions older than 90 days |

---

## 6. Security notes

* Session tokens live in `flutter_secure_storage` (Keystore/Keychain backed); refresh rotation
  is server-side with family revocation (shared with the SPA).
* Media uploads enforce extension + size limits and UUID filenames; serving is traversal-safe.
* Chat message payloads validate embedded booking IDs against conversation membership.
* Booking creation reuses the engine's concurrency controls (holds, no-overlap exclusion
  constraints in PostgreSQL).
* Org-console endpoints re-verify membership server-side on every call; the app hides surfaces,
  but hiding is never the security boundary.
