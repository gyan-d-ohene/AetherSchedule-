"""Mobile API URL wiring — mounted at /api/v1/mobile/ (config.urls)."""
from __future__ import annotations

from django.urls import path

from apps.mobile import api, media as media_views

urlpatterns = [
    # auth
    path("auth/login", api.auth_login),
    path("auth/refresh", api.auth_refresh),
    path("auth/logout", api.auth_logout),
    path("auth/register", api.auth_register),
    path("auth/session", api.auth_session),
    # discover
    path("discover/home", api.discover_home),
    path("discover/search", api.discover_search),
    # businesses
    path("businesses/<slug:slug>", api.business_detail),
    path("businesses/<slug:slug>/posts", api.business_posts),
    path("businesses/<slug:slug>/reviews", api.business_reviews),
    path("businesses/<slug:slug>/follow", api.business_follow_toggle),
    path("businesses/<slug:slug>/review", api.business_review_create),
    # feed
    path("feed/videos", api.feed_videos),
    path("posts/<uuid:post_id>/like", api.post_like),
    path("posts/<uuid:post_id>/view", api.post_view),
    path("posts/<uuid:post_id>/share", api.post_share),
    path("posts/<uuid:post_id>/comments", api.post_comments),
    # stories
    path("stories", api.stories_ring),
    path("stories/<uuid:story_id>/view", api.story_view),
    path("businesses/<slug:slug>/stories", api.org_stories),
    # chat
    path("chat/conversations", api.chat_conversations),
    path("chat/conversations/<uuid:conv_id>/messages", api.conversation_messages),
    path("chat/conversations/<uuid:conv_id>/read", api.conversation_read),
    # bookings
    path("bookings", api.my_bookings),
    path("bookings/create", api.booking_create),
    path("bookings/<uuid:booking_id>/cancel", api.booking_cancel),
    path("bookings/<uuid:booking_id>/reschedule", api.booking_reschedule),
    path("event-types/<uuid:event_type_id>/slots", api.event_type_slots),
    # business console
    path("business/<slug:slug>/posts", api.business_post_create),
    path("business/<slug:slug>/ads", api.business_ad_create),
    path("business/verify", api.business_verify),
    path("me/posts", api.me_posts),
    path("me/posts/create", api.me_post_create),
    path("business/posts/<uuid:post_id>/delete", api.business_post_delete),
    path("business/<slug:slug>/story", api.business_story_create),
    path("business/<slug:slug>/dashboard", api.business_dashboard),
    path("business/<slug:slug>/appointments", api.business_appointments),
    path("business/<slug:slug>/appointments/<uuid:booking_id>/action", api.business_appointment_action),
    path("business/<slug:slug>/codes", api.business_codes),
    path("business/<slug:slug>/profile", api.business_profile_update),
    # notifications + devices
    path("notifications", api.notifications_list),
    path("notifications/<uuid:notification_id>/read", api.notification_read),
    path("notifications/read-all", api.notifications_read_all),
    path("devices", api.device_register),
    path("devices/unregister", api.device_unregister),
    # media serving (video/story files, range requests supported)
    path("media/<str:filename>", media_views.media_response_api),
]
