"""Django admin registration for the mobile app models."""
from django.contrib import admin

from apps.mobile.models import (
    BookingCode,
    BusinessProfile,
    BusinessReview,
    Conversation,
    DeviceToken,
    FeedImpression,
    Follow,
    Message,
    NotificationItem,
    PostComment,
    PostLike,
    StoryPost,
    VideoPost,
)


@admin.register(BusinessProfile)
class BusinessProfileAdmin(admin.ModelAdmin):
    list_display = ("org", "category", "city", "is_verified", "featured", "rating_avg",
                    "rating_count", "follower_count", "post_count", "booking_count")
    list_filter = ("category", "is_verified", "featured", "price_range")
    search_fields = ("org__name", "org__slug", "city", "tagline")
    readonly_fields = ("rating_avg", "rating_count", "follower_count", "post_count", "booking_count")


@admin.register(VideoPost)
class VideoPostAdmin(admin.ModelAdmin):
    list_display = ("org", "caption", "views", "like_count", "comment_count", "share_count",
                    "status", "pinned", "created_at")
    list_filter = ("status", "pinned")
    search_fields = ("org__name", "caption")
    readonly_fields = ("views", "like_count", "comment_count", "share_count", "booking_clicks")


@admin.register(PostComment)
class PostCommentAdmin(admin.ModelAdmin):
    list_display = ("post", "user", "text", "is_hidden", "created_at")
    search_fields = ("text", "user__email", "post__org__name")
    list_filter = ("is_hidden",)


@admin.register(StoryPost)
class StoryPostAdmin(admin.ModelAdmin):
    list_display = ("org", "kind", "view_count", "created_at", "expires_at")
    list_filter = ("kind",)


@admin.register(Conversation)
class ConversationAdmin(admin.ModelAdmin):
    list_display = ("org", "customer", "last_message_preview", "org_unread",
                    "customer_unread", "last_message_at", "is_archived")
    search_fields = ("org__name", "customer__email")


@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    list_display = ("conversation", "kind", "sender_is_org", "text", "read_at", "created_at")
    list_filter = ("kind", "sender_is_org")
    search_fields = ("text",)


@admin.register(BusinessReview)
class BusinessReviewAdmin(admin.ModelAdmin):
    list_display = ("org", "user", "rating", "text", "is_hidden", "created_at")
    list_filter = ("rating", "is_hidden")


@admin.register(BookingCode)
class BookingCodeAdmin(admin.ModelAdmin):
    list_display = ("code", "org", "label", "event_type", "scans", "last_scan_at", "is_active", "created_at")
    search_fields = ("code", "org__name", "label")
    list_filter = ("is_active",)


@admin.register(NotificationItem)
class NotificationItemAdmin(admin.ModelAdmin):
    list_display = ("user", "kind", "title", "read_at", "created_at")
    list_filter = ("kind",)
    search_fields = ("user__email", "title")


@admin.register(DeviceToken)
class DeviceTokenAdmin(admin.ModelAdmin):
    list_display = ("user", "platform", "app_version", "locale", "created_at", "last_seen_at")
    list_filter = ("platform",)


@admin.register(Follow)
class FollowAdmin(admin.ModelAdmin):
    list_display = ("user", "org", "notifications_enabled", "created_at")
    search_fields = ("user__email", "org__name")


@admin.register(PostLike)
class PostLikeAdmin(admin.ModelAdmin):
    list_display = ("post", "user", "created_at")
    search_fields = ("user__email",)


@admin.register(FeedImpression)
class FeedImpressionAdmin(admin.ModelAdmin):
    list_display = ("post", "user", "surface", "watched_seconds", "created_at")
    list_filter = ("surface",)
