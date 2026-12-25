# AetherSchedule V1 — Mobile App

**Stack:** Flutter (Dart) + Django backend (`apps.mobile`) + scheduling engine

The mobile app is a two-sided consumer and business application with a TikTok-style vertical video feed, stories, discovery, chat, booking, and a business console.

## Product surfaces

### For consumers

| Feature | Details |
|---|---|
| For You / Following feed | Full-screen vertical video pager; like, comments, share, follow, Book |
| Discover | Search businesses, category chips, featured businesses, story ring, trending videos |
| Business profile | Cover/logo, stats, bookable services, reviews, about, opening hours |
| Booking | Slot picker over the scheduling engine, confirmation, my-bookings |
| Chat | Customer ↔ business threads; attach booking cards; read receipts |
| Aether AI | DeepSeek-powered assistant: find businesses, check availability, book/cancel by conversation, deep memory |
| Stories | Story ring and Instagram-style viewer with Book-on-story |
| Codes | Paste booking codes or deep links to jump into booking |
| Consumer posts | Any registered user can publish video/text posts (UserPost). No external links, CTAs, or pricing |
| Notifications | Server-persisted list + FCM device registration |

### For businesses (verified org members)

| Feature | Details |
|---|---|
| Business console | Analytics, Appointments, Codes, Studio |
| Studio | Publish video posts (with cover) and 24h stories |
| Ad posts | CTAs, pricing, tracked links (paid plans) |
| Analytics | Views, likes, comments, shares, bookings, conversion |
| Appointments | Confirm / cancel / complete |
| Booking codes | Mint codes and deep links |

## Publishing rules

- **Consumer posts (UserPost):** Any authenticated user. Video/text only. No links, CTAs, or pricing. Endpoint: `POST /api/v1/mobile/me/posts`.
- **Business posts (VideoPost):** Hang off the Organization. Require `account_type == "business"` (verified) and active org membership. Support bookable services, CTAs, and pricing. Endpoint: `POST /api/v1/mobile/business/<slug>/posts`.
- **Business verification:** Own an organization with at least one active bookable service, then call `POST /api/v1/mobile/business/verify`.

## Main feed

The For You and Following feeds currently surface business VideoPosts ranked by engagement. Consumer UserPosts are stored and listable via the me-posts endpoints but are not mixed into the ranked public feed.

## Key API routes

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/auth/register` | public | Create consumer account |
| POST | `/auth/login` | public | Session pair |
| GET | `/feed/videos?tab=for_you\|following` | public | Ranked feed |
| POST | `/me/posts` | user | Consumer video/text post |
| GET | `/me/posts` | user | List own consumer posts |
| POST | `/business/<slug>/posts` | business | Publish business video |
| POST | `/business/<slug>/story` | business | Publish 24h story |
| POST | `/business/verify` | user | Flip account to business |
| POST | `/bookings/create` | user | Create booking via engine |
| GET/POST | `/chat/conversations` | user | Chat threads |
| POST | `/posts/<id>/like` | user | Toggle like |
| GET/POST | `/posts/<id>/comments` | public/user | Comments |

## Media

Uploads land under `UPLOADS_DIR/mobile/{videos,images,stories}` with type/size validation and range-enabled serving. Celery tasks handle story expiry and feed maintenance.

## Deep links

- Scheme: `aether://book/<CODE>`
- Universal links: `/b/<CODE>`
- Asset files: `/.well-known/assetlinks.json`, `apple-app-site-association`
- Resolver: `POST /api/v1/mobile/link/resolve`

## Stack notes

- Flutter app under `mobile/`
- Backend module: `apps.mobile`
- Auth uses the same session/JWT model as the web platform
