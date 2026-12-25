"""Mobile app models — social discovery + messaging + booking codes.

Design notes:
  * Businesses ARE organizations (apps.orgs.Organization). BusinessProfile
    carries the app-specific, consumer-facing profile fields (category,
    location, opening hours, aggregates) so the core org model stays clean.
  * Only organizations may publish: VideoPost/StoryPost hang off the org,
    never a bare user. App users (accounts.User) interact: like/comment/
    follow/book/message.
  * Counters are denormalized with F() increments; correction happens in
    the same transaction as the row insert/delete.
  * Stories expire 24h after creation; a daily Celery task deletes expired
    rows (apps.mobile.tasks.purge_expired_stories).
"""
from __future__ import annotations

import secrets
import uuid

from django.conf import settings
from django.db import models
from django.db.models import F, Q, UniqueConstraint

from aether_shared.utils import utcnow


class BusinessProfile(models.Model):
    """Consumer-facing business profile shown in the mobile app."""

    CATEGORIES = (
        ("beauty", "Beauty & Spa"),
        ("health", "Health & Wellness"),
        ("fitness", "Fitness & Training"),
        ("professional", "Professional Services"),
        ("home", "Home & Repair"),
        ("education", "Education & Coaching"),
        ("events", "Events & Entertainment"),
        ("automotive", "Automotive"),
        ("food", "Food & Dining"),
        ("technology", "Technology"),
        ("other", "Other"),
    )
    PRICE_RANGES = (("$", "Budget"), ("$$", "Moderate"), ("$$$", "Premium"), ("$$$$", "Luxury"))

    org = models.OneToOneField("orgs.Organization", on_delete=models.CASCADE, related_name="mobile_profile")
    category = models.CharField(max_length=24, choices=CATEGORIES, default="other", db_index=True)
    price_range = models.CharField(max_length=4, choices=PRICE_RANGES, blank=True, default="")
    tagline = models.CharField(max_length=140, blank=True, default="")
    about = models.TextField(blank=True, default="")
    cover_media = models.CharField(max_length=255, blank=True, default="")
    phone = models.CharField(max_length=32, blank=True, default="")
    website = models.URLField(max_length=255, blank=True, default="")
    address_line = models.CharField(max_length=200, blank=True, default="")
    city = models.CharField(max_length=80, blank=True, default="", db_index=True)
    country = models.CharField(max_length=80, blank=True, default="")
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    opening_hours = models.JSONField(default=list, blank=True,
                                     help_text='[{"day":"mon","open":"09:00","close":"17:00"}]')
    tags = models.JSONField(default=list, blank=True, help_text="Searchable keywords, max 12.")
    is_verified = models.BooleanField(default=False)
    featured = models.BooleanField(default=False, help_text="Editorially featured on the Discover home.")
    rating_avg = models.DecimalField(max_digits=3, decimal_places=2, default=0)
    rating_count = models.PositiveIntegerField(default=0)
    follower_count = models.PositiveIntegerField(default=0)
    post_count = models.PositiveIntegerField(default=0)
    booking_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(default=utcnow, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "mobile_business_profiles"
        indexes = [
            models.Index(fields=["category", "city"], name="mobile_biz_cat_city_idx"),
            models.Index(fields=["-follower_count"], name="mobile_biz_followers_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.org.name} (mobile profile)"


class VideoPost(models.Model):
    """TikTok-style video post — published by a business (org) only."""

    STATUSES = (("processing", "processing"), ("active", "active"), ("hidden", "hidden"), ("removed", "removed"))

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="video_posts")
    caption = models.CharField(max_length=2200, blank=True, default="")
    video = models.CharField(max_length=255, blank=True, default="")
    thumbnail = models.CharField(max_length=255, blank=True, default="")
    duration_seconds = models.PositiveSmallIntegerField(default=0)
    width = models.PositiveSmallIntegerField(default=0)
    height = models.PositiveSmallIntegerField(default=0)
    sound_name = models.CharField(max_length=120, blank=True, default="")
    event_type = models.ForeignKey(
        "scheduling.EventType", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
        help_text="Optional bookable service attached to the post (Book button).")
    views = models.PositiveIntegerField(default=0)
    like_count = models.PositiveIntegerField(default=0)
    comment_count = models.PositiveIntegerField(default=0)
    share_count = models.PositiveIntegerField(default=0)
    booking_clicks = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=12, choices=STATUSES, default="active", db_index=True)
    pinned = models.BooleanField(default=False)
    # --- Ad Posts (BUSINESS-ONLY feature, Directive 4): clickable CTA,
    # pricing and advanced metadata. Consumer "Me"-side posts never carry
    # external links — that guarantee is enforced in the API layer.
    is_ad = models.BooleanField(default=False, db_index=True)
    cta_label = models.CharField(max_length=40, blank=True, default="")
    cta_url = models.CharField(max_length=500, blank=True, default="")
    promo_price_cents = models.PositiveIntegerField(default=0)
    promo_currency = models.CharField(max_length=8, default="USD")
    promo_text = models.CharField(max_length=120, blank=True, default="")
    ad_meta = models.JSONField(default=dict, blank=True)
    published_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(default=utcnow, editable=False, db_index=True)

    class Meta:
        db_table = "mobile_video_posts"
        ordering = ["-pinned", "-created_at"]
        indexes = [
            models.Index(fields=["org", "-created_at"], name="mobile_posts_org_idx"),
            models.Index(fields=["status", "-created_at"], name="mobile_posts_feed_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.org.slug}/{self.id} ({self.views} views)"


class PostLike(models.Model):
    post = models.ForeignKey(VideoPost, on_delete=models.CASCADE, related_name="likes")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="mobile_likes")
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "mobile_post_likes"
        constraints = [UniqueConstraint(fields=["post", "user"], name="uq_mobile_post_like")]


class PostComment(models.Model):
    post = models.ForeignKey(VideoPost, on_delete=models.CASCADE, related_name="comments")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="mobile_comments")
    text = models.CharField(max_length=600)
    reply_to = models.ForeignKey("self", null=True, blank=True, on_delete=models.CASCADE, related_name="replies")
    like_count = models.PositiveIntegerField(default=0)
    is_hidden = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=utcnow, editable=False, db_index=True)

    class Meta:
        db_table = "mobile_post_comments"
        ordering = ["-created_at"]


class StoryPost(models.Model):
    """24-hour story — image or video, business-only, ephemeral."""

    KINDS = (("image", "image"), ("video", "video"))

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="stories")
    kind = models.CharField(max_length=8, choices=KINDS, default="image")
    media = models.CharField(max_length=255)
    caption = models.CharField(max_length=400, blank=True, default="")
    event_type = models.ForeignKey(
        "scheduling.EventType", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    view_count = models.PositiveIntegerField(default=0)
    expires_at = models.DateTimeField(db_index=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "mobile_story_posts"
        ordering = ["-created_at"]

    @property
    def is_live(self) -> bool:
        return self.expires_at > utcnow()


class StoryView(models.Model):
    story = models.ForeignKey(StoryPost, on_delete=models.CASCADE, related_name="views")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    viewed_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "mobile_story_views"
        constraints = [UniqueConstraint(fields=["story", "user"], name="uq_mobile_story_view")]


class Follow(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="mobile_follows")
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="followers")
    notifications_enabled = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "mobile_follows"
        constraints = [UniqueConstraint(fields=["user", "org"], name="uq_mobile_follow")]


class BusinessReview(models.Model):
    """App-user rating of a business (1-5 stars) with an optional reply."""

    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="mobile_reviews")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="mobile_reviews_given")
    booking = models.ForeignKey("scheduling.Booking", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    rating = models.PositiveSmallIntegerField()
    text = models.CharField(max_length=800, blank=True, default="")
    reply_text = models.CharField(max_length=800, blank=True, default="")
    replied_at = models.DateTimeField(null=True, blank=True)
    is_hidden = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "mobile_business_reviews"
        ordering = ["-created_at"]
        constraints = [UniqueConstraint(fields=["org", "user"], name="uq_mobile_review_per_user")]


class Conversation(models.Model):
    """Customer <-> business thread. The app user is always `customer`."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="conversations")
    customer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="conversations")
    subject = models.CharField(max_length=160, blank=True, default="")
    last_message_at = models.DateTimeField(default=utcnow, db_index=True)
    last_message_preview = models.CharField(max_length=140, blank=True, default="")
    org_unread = models.PositiveIntegerField(default=0)
    customer_unread = models.PositiveIntegerField(default=0)
    is_archived = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "mobile_conversations"
        ordering = ["-last_message_at"]
        constraints = [UniqueConstraint(fields=["org", "customer"], name="uq_mobile_conversation")]


class Message(models.Model):
    KINDS = (("text", "text"), ("media", "media"), ("booking_card", "booking_card"), ("system", "system"))

    id = models.BigAutoField(primary_key=True)
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="messages")
    sender_user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name="+")
    sender_is_org = models.BooleanField(default=False, help_text="Sent by a member of the business.")
    kind = models.CharField(max_length=16, choices=KINDS, default="text")
    text = models.CharField(max_length=4000, blank=True, default="")
    payload = models.JSONField(default=dict, blank=True,
                               help_text="booking_card: {booking_id, event_type, start, org_slug}; media: {url, kind}")
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=utcnow, editable=False, db_index=True)

    class Meta:
        db_table = "mobile_messages"
        ordering = ["created_at"]
        indexes = [models.Index(fields=["conversation", "created_at"], name="mobile_msgs_conv_idx")]


class DeviceToken(models.Model):
    """Push notification registration (FCM / APNs)."""

    PLATFORMS = (("android", "android"), ("ios", "ios"), ("web", "web"))

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="push_tokens")
    platform = models.CharField(max_length=8, choices=PLATFORMS, default="android")
    token = models.CharField(max_length=512)
    app_version = models.CharField(max_length=24, blank=True, default="")
    locale = models.CharField(max_length=12, blank=True, default="")
    created_at = models.DateTimeField(default=utcnow, editable=False)
    last_seen_at = models.DateTimeField(default=utcnow)

    class Meta:
        db_table = "mobile_device_tokens"
        constraints = [UniqueConstraint(fields=["user", "token"], name="uq_mobile_device_token")]


class BookingCode(models.Model):
    """Shareable booking code -> instant handoff into the app.

    Codes are printed on QR cards, links, receipts, ads: aether://book/CODE or
    https://<site>/b/CODE lands straight on the business booking page. Every
    resolution increments `scans` for attribution analytics."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="booking_codes")
    event_type = models.ForeignKey("scheduling.EventType", null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name="+")
    code = models.CharField(max_length=12, unique=True, db_index=True)
    label = models.CharField(max_length=120, blank=True, default="Booking code")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    scans = models.PositiveIntegerField(default=0)
    last_scan_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "mobile_booking_codes"
        ordering = ["-created_at"]

    @staticmethod
    def new_code() -> str:
        alphabet = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O/1/L/I lookalikes
        return "".join(secrets.choice(alphabet) for _ in range(8))

    def __str__(self) -> str:
        return f"{self.code} -> {self.org.slug}"


class NotificationItem(models.Model):
    """Persisted mobile notification (bell screen); push delivery is layered on top."""

    KINDS = (("booking", "booking"), ("message", "message"), ("follow", "follow"),
             ("post", "post"), ("story", "story"), ("review", "review"), ("system", "system"))

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="mobile_notifications")
    kind = models.CharField(max_length=12, choices=KINDS, default="system")
    title = models.CharField(max_length=120)
    body = models.CharField(max_length=300, blank=True, default="")
    data = models.JSONField(default=dict, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=utcnow, editable=False, db_index=True)

    class Meta:
        db_table = "mobile_notifications"
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "-created_at"], name="mobile_notif_user_idx")]


class FeedImpression(models.Model):
    """Lightweight analytics for the discovery feed (rank + impression)."""

    post = models.ForeignKey(VideoPost, on_delete=models.CASCADE, related_name="impressions")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    surface = models.CharField(max_length=16, default="for_you")
    watched_seconds = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(default=utcnow, editable=False, db_index=True)

    class Meta:
        db_table = "mobile_feed_impressions"


class UserPost(models.Model):
    """Consumer "Me"-side post (Directive 4): TikTok-style productivity
    content from everyday users. Video/text ONLY — no external links, no
    CTAs, no pricing (that is the Business side's exclusive feature)."""

    STATUSES = (("processing", "processing"), ("active", "active"), ("hidden", "hidden"), ("removed", "removed"))

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="me_posts")
    caption = models.CharField(max_length=2200, blank=True, default="")
    video = models.CharField(max_length=255, blank=True, default="")
    thumbnail = models.CharField(max_length=255, blank=True, default="")
    duration_seconds = models.PositiveSmallIntegerField(default=0)
    views = models.PositiveIntegerField(default=0)
    like_count = models.PositiveIntegerField(default=0)
    comment_count = models.PositiveIntegerField(default=0)
    share_count = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=12, choices=STATUSES, default="active", db_index=True)
    created_at = models.DateTimeField(default=utcnow, editable=False, db_index=True)

    class Meta:
        db_table = "mobile_user_posts"
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "-created_at"], name="me_posts_user_idx")]

    def __str__(self) -> str:
        return f"me:{self.user_id}:{self.caption[:32]}"
