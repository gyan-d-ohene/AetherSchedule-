"""AetherSchedule mobile — the backend for the Aether mobile app (V5).

The app is a consumer booking super-app with a TikTok-style discovery feed.
Only registered businesses (organizations) and developers can publish video
posts and stories; any app user can search them, chat with them and book
them without ever opening the website.

Feature map (all under /api/v1/mobile/*):
  auth          device sessions (same JWT family model as the SPA)
  discover      business search, categories, featured, trending
  feed          for-you / following video feeds, likes, comments, shares
  stories       24h business stories with view tracking
  chat          customer <-> business conversations with booking cards
  bookings      slot query + booking creation via the scheduling engine
  business      org-mode console: posting, analytics, appointment management
  link          booking codes + universal links (https://host/b/<code>)
  devices       push-notification token registry
"""
