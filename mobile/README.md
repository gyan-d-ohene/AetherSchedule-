# Aether Mobile App (Flutter)

The AetherSchedule consumer app: a TikTok-style business discovery feed where
**only registered businesses publish** video posts and stories, and every
user can search businesses, chat with them and **book without ever opening
the website**.

## Feature map

| Area | What it does |
| --- | --- |
| Feed | Full-screen vertical video pager (For You / Following), like, comment, share, follow, Book action |
| Discover | Business search (name/tagline/tags/city), category chips, featured list, story ring, trending videos |
| Business profile | Cover + stats, bookable services with prices, reviews with replies, about/hours, chat |
| Booking | Slot picker over the scheduling engine, confirmation with animated success, my bookings with cancel/rebook |
| Chat | Customer ↔ business threads, booking-card attachments, unread counts, read receipts |
| Stories | Instagram-style viewer, progress bars, auto-advance, view tracking, book-on-story |
| Business console | Analytics (views/likes/bookings/followers), appointment management (confirm/cancel), booking codes, video/story composer |
| Codes & deep links | `aether://book/<CODE>`, universal links `https://<host>/b/<CODE>`, paste-anything redemption sheet |
| Notifications | Persisted server-side notifications + FCM device registration |
| Auth | Same JWT session family as the web (rotating refresh, secure storage), transparent token refresh |

## Build

```bash
flutter pub get
flutter run \
  --dart-define=AETHER_BASE_URL=http://10.0.2.2:8000 \
  --dart-define=AETHER_DEEP_LINK_HOST=link.yourdomain.com
```

Release: `flutter build apk --release` / `flutter build ipa`.

## Platform wiring (deep links)

* Android: `android/app/src/main/AndroidManifest.xml` — custom scheme intent
  filter + autoVerify App Links. After deploying, set
  `MOBILE_ANDROID_PACKAGE` and `MOBILE_ANDROID_CERT_SHA256` on the backend so
  `/.well-known/assetlinks.json` carries the real fingerprint.
* iOS: `ios/Runner/Info.plist` — `CFBundleURLSchemes: aether` +
  `AssociatedDomains: applinks:<host>`. Set `MOBILE_IOS_TEAM_ID` /
  `MOBILE_IOS_BUNDLE_ID` on the backend so the AASA file lists your appIDs.

## API contract

All endpoints live under `/api/v1/mobile/*` — see
`docs/MOBILE_APP.md` for the complete contract and `docs/DEVELOPER_PLATFORM.md`
for the developer-facing API/SDK story.
