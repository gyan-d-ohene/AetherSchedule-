"""Mobile app services — feed ranking, notifications, chat, analytics, codes.

Media storage/serving lives in apps.mobile.media (save_media, media_url,
media_response); this module re-exports them for one-stop imports.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from django.db import transaction
from django.db.models import Count, F, Q, Sum

from aether_shared.utils import utcnow

from apps.mobile.media import media_response, media_url, save_media  # noqa: F401  (re-exported)
from apps.mobile.models import (
    BookingCode,
    BusinessProfile,
    Conversation,
    DeviceToken,
    Follow,
    Message,
    NotificationItem,
    PostComment,
    PostLike,
    StoryPost,
    VideoPost,
)

log = logging.getLogger("aether.mobile")


# --------------------------------------------------------------------------------------
# profile bootstrap
# --------------------------------------------------------------------------------------

def ensure_business_profile(org) -> BusinessProfile:
    """Every organization gets an app profile on creation (callers: org
    creation API + management command)."""
    profile, _created = BusinessProfile.objects.get_or_create(org=org)
    return profile


def business_dict(org, *, viewer=None, full: bool = False) -> dict:
    profile = ensure_business_profile(org)
    data = {
        "slug": org.slug,
        "name": org.name,
        "tagline": profile.tagline,
        "category": profile.category,
        "category_label": profile.get_category_display(),
        "price_range": profile.price_range,
        "logo": media_url(org.logo),
        "cover": media_url(profile.cover_media),
        "primary_color": org.primary_color,
        "city": profile.city,
        "country": profile.country,
        "verified": profile.is_verified,
        "featured": profile.featured,
        "rating_avg": float(profile.rating_avg),
        "rating_count": profile.rating_count,
        "follower_count": profile.follower_count,
        "post_count": profile.post_count,
    }
    if viewer and getattr(viewer, "is_authenticated", False):
        data["following"] = Follow.objects.filter(user=viewer, org=org).exists()
    if full:
        from apps.scheduling.models import EventType

        services = list(EventType.objects.filter(
            org=org, visibility="public", status="active", deleted_at__isnull=True
        ).values("id", "name", "duration_minutes", "price_cents", "currency", "description", "color")[:50])
        data.update({
            "about": profile.about,
            "phone": profile.phone,
            "website": profile.website,
            "address_line": profile.address_line,
            "opening_hours": profile.opening_hours,
            "tags": profile.tags,
            "services": services,
        })
        upcoming = utcnow() - timedelta(days=30)
        recent_posts = list(VideoPost.objects.filter(org=org, status="active", created_at__gte=upcoming)
                            .values("id", "views", "like_count", "created_at")[:20])
        data["recent_activity"] = {
            "posts": len(recent_posts),
            "views_30d": sum(p["views"] for p in recent_posts),
        }
    return data


# --------------------------------------------------------------------------------------
# feed
# --------------------------------------------------------------------------------------

def feed_queryset(viewer, surface: str = "for_you"):
    """Ranked video feed.

    for_you: active posts scored by engagement + freshness; the score is a
    SQL-computable expression so ordering + LIMIT/OFFSET pagination stay in
    the database across PostgreSQL and the SQLite CI backend.
    following: posts from businesses the viewer follows, newest first.
    """
    active = VideoPost.objects.filter(status="active").select_related("org")
    if surface == "following":
        if not viewer or not getattr(viewer, "is_authenticated", False):
            return active.none()
        org_ids = Follow.objects.filter(user=viewer).values_list("org_id", flat=True)
        return active.filter(org_id__in=list(org_ids)).order_by("-created_at")
    return active.extra(
        select={"rank": "(views + like_count * 3 + comment_count * 4 + share_count * 5)"},
        order_by=["-pinned", "-rank", "-created_at"],
    )


def post_dict(p: VideoPost, *, viewer=None) -> dict:
    profile = ensure_business_profile(p.org)
    liked = False
    following = False
    if viewer and getattr(viewer, "is_authenticated", False):
        liked = PostLike.objects.filter(post=p, user=viewer).exists()
        following = Follow.objects.filter(user=viewer, org=p.org).exists()
    return {
        "id": str(p.id),
        "caption": p.caption,
        "video": media_url(p.video),
        "thumbnail": media_url(p.thumbnail),
        "duration_seconds": p.duration_seconds,
        "width": p.width,
        "height": p.height,
        "sound_name": p.sound_name,
        "views": p.views,
        "likes": p.like_count,
        "comments": p.comment_count,
        "shares": p.share_count,
        "liked": liked,
        "following": following,
        "bookable": bool(p.event_type_id),
        "event_type_id": str(p.event_type_id) if p.event_type_id else None,
        # Ad Post metadata — business-only; CTA renders only on ad posts
        "is_ad": getattr(p, "is_ad", False),
        "cta": ({"label": p.cta_label, "url": p.cta_url,
                 "price": p.promo_price_cents / 100.0 if p.promo_price_cents else None,
                 "currency": p.promo_currency, "promo_text": p.promo_text}
                if getattr(p, "is_ad", False) and p.cta_url else None),
        "created_at": p.created_at.isoformat(),
        "business": business_dict(p.org, viewer=viewer),
        "category": profile.category,
    }


@transaction.atomic
def toggle_like(post: VideoPost, user) -> dict:
    existing = PostLike.objects.filter(post=post, user=user).first()
    if existing:
        existing.delete()
        VideoPost.objects.filter(id=post.id).update(like_count=F("like_count") - 1)
        return {"liked": False, "likes": max(0, post.like_count - 1)}
    PostLike.objects.create(post=post, user=user)
    VideoPost.objects.filter(id=post.id).update(like_count=F("like_count") + 1)
    if post.published_by_id and post.published_by_id != user.id:
        notify(post.published_by, kind="post", title=f"@{user.display_name or user.email} liked your video",
               body=post.caption[:120], data={"post_id": str(post.id), "org": post.org.slug})
    return {"liked": True, "likes": post.like_count + 1}


@transaction.atomic
def add_comment(post: VideoPost, user, text: str, reply_to=None) -> dict:
    comment = PostComment.objects.create(post=post, user=user, text=text[:600], reply_to=reply_to)
    VideoPost.objects.filter(id=post.id).update(comment_count=F("comment_count") + 1)
    if post.published_by_id and post.published_by_id != user.id:
        notify(post.published_by, kind="post", title="New comment on your video",
               body=text[:120], data={"post_id": str(post.id), "org": post.org.slug})
    return comment


# --------------------------------------------------------------------------------------
# stories
# --------------------------------------------------------------------------------------

def story_ring(viewer) -> list[dict]:
    """Businesses with live stories, ordered: followed first, then trending."""
    cutoff = utcnow()
    live = StoryPost.objects.filter(expires_at__gt=cutoff)
    orgs = (live.values("org_id").annotate(
        story_count=Count("id"), last_posted=F("created_at")).order_by("-last_posted")[:30])
    from apps.orgs.models import Organization

    out = []
    followed_ids = set()
    if viewer and getattr(viewer, "is_authenticated", False):
        followed_ids = set(Follow.objects.filter(user=viewer).values_list("org_id", flat=True))
    org_map = {str(o.id): o for o in Organization.objects.filter(
        id__in=[r["org_id"] for r in orgs])}
    for row in orgs:
        org = org_map.get(str(row["org_id"]))
        if not org:
            continue
        profile = ensure_business_profile(org)
        seen = False
        if viewer and getattr(viewer, "is_authenticated", False):
            seen = not live.filter(org=org).exclude(
                views__user=viewer).exists()
        out.append({
            "org": business_dict(org, viewer=viewer),
            "story_count": row["story_count"],
            "all_seen": seen,
            "followed": org.id in followed_ids,
            "category": profile.category,
        })
    out.sort(key=lambda r: (not r["followed"], r["org"]["name"]))
    return out


def create_story(org, *, media_rel: str, kind: str, caption: str, event_type=None, created_by=None) -> StoryPost:
    return StoryPost.objects.create(
        org=org, kind=kind, media=media_rel, caption=(caption or "")[:400],
        event_type=event_type, expires_at=utcnow() + timedelta(hours=24), created_by=created_by)


# --------------------------------------------------------------------------------------
# chat
# --------------------------------------------------------------------------------------

@transaction.atomic
def open_conversation(user, org, *, subject: str = "") -> Conversation:
    conv, _created = Conversation.objects.get_or_create(
        org=org, customer=user, defaults={"subject": subject[:160]})
    return conv


@transaction.atomic
def send_message(conv: Conversation, *, sender, sender_is_org: bool, kind: str = "text",
                 text: str = "", payload: dict | None = None) -> Message:
    msg = Message.objects.create(
        conversation=conv, sender_user=sender if not sender_is_org else sender,
        sender_is_org=sender_is_org, kind=kind if kind in ("text", "media", "booking_card") else "text",
        text=(text or "")[:4000], payload=payload or {})
    preview_source = text or (kind.replace("_", " ") if kind != "text" else "")
    unread_field = "customer_unread" if sender_is_org else "org_unread"
    Conversation.objects.filter(id=conv.id).update(
        last_message_at=utcnow(), last_message_preview=(preview_source or "")[:140],
        **{unread_field: F(unread_field) + 1})
    # notify the recipient (org messages notify the org owner; customer messages notify the customer)
    recipient = conv.customer if sender_is_org else org_owner(conv.org)
    if recipient and recipient.id != (sender.id if sender else 0):
        title = f"New message from {conv.org.name}" if sender_is_org else f"New message from {conv.customer.display_name}"
        notify(recipient, kind="message", title=title, body=(text or kind)[:140],
               data={"conversation_id": str(conv.id)})
    return msg


def org_owner(org):
    return org.owner


# --------------------------------------------------------------------------------------
# notifications
# --------------------------------------------------------------------------------------

def notify(user, *, kind: str, title: str, body: str = "", data: dict | None = None) -> None:
    if not user:
        return
    NotificationItem.objects.create(user=user, kind=kind, title=title[:120], body=body[:300], data=data or {})
    # push delivery is fire-and-forget; failures never break the caller
    try:
        _dispatch_push(user, title=title, body=body, data=data or {})
    except Exception:  # noqa: BLE001
        log.debug("push dispatch failed", exc_info=True)


def _dispatch_push(user, *, title: str, body: str, data: dict) -> None:
    """Send push via FCM HTTP v1 when configured (AETHER_FCM_SERVER_KEY);
    otherwise this is a no-op so the app still works without push credentials."""
    key = getattr(settings, "FCM_SERVER_KEY", "") or ""
    if not key:
        return
    tokens = list(DeviceToken.objects.filter(user=user).values_list("token", flat=True)[:20])
    if not tokens:
        return
    import httpx

    payload = {"registration_ids": tokens, "notification": {"title": title, "body": body},
               "data": {k: str(v) for k, v in data.items()}, "android": {"priority": "high"}}
    with httpx.Client(timeout=10) as client:
        client.post("https://fcm.googleapis.com/fcm/send", json=payload,
                    headers={"Authorization": f"key={key}"})


# --------------------------------------------------------------------------------------
# booking codes
# --------------------------------------------------------------------------------------

@transaction.atomic
def create_booking_code(org, *, event_type=None, label: str = "", created_by=None) -> BookingCode:
    for _attempt in range(10):
        code = BookingCode.new_code()
        if not BookingCode.objects.filter(code=code).exists():
            break
    else:
        raise RuntimeError("could not allocate a booking code")
    return BookingCode.objects.create(org=org, event_type=event_type, code=code,
                                      label=(label or "Booking code")[:120], created_by=created_by)


def resolve_booking_code(code: str) -> BookingCode | None:
    code = (code or "").strip().upper()
    if not code or len(code) > 12:
        return None
    row = BookingCode.objects.filter(code=code, is_active=True).select_related("org", "event_type").first()
    if row and row.org.status == "active":
        BookingCode.objects.filter(id=row.id).update(scans=F("scans") + 1, last_scan_at=utcnow())
        return row
    return None


# --------------------------------------------------------------------------------------
# analytics (business console)
# --------------------------------------------------------------------------------------

def business_dashboard(org, *, days: int = 30) -> dict:
    profile = ensure_business_profile(org)
    since = utcnow() - timedelta(days=days)
    posts = VideoPost.objects.filter(org=org)
    recent = posts.filter(created_at__gte=since)
    agg = recent.aggregate(views=Sum("views"), likes=Sum("like_count"),
                           comments=Sum("comment_count"), shares=Sum("share_count"))
    top = list(posts.order_by("-views")[:5].values("id", "caption", "views", "like_count", "comment_count"))
    from apps.scheduling.models import Booking

    bookings_recent = Booking.objects.filter(org=org, created_at__gte=since).exclude(status="hold")
    booking_series = list(bookings_recent.values("status").annotate(n=Count("id")))
    return {
        "followers": profile.follower_count,
        "posts_total": posts.count(),
        "views_30d": int(agg["views"] or 0),
        "likes_30d": int(agg["likes"] or 0),
        "comments_30d": int(agg["comments"] or 0),
        "shares_30d": int(agg["shares"] or 0),
        "bookings_30d": bookings_recent.count(),
        "bookings_by_status": {r["status"]: r["n"] for r in booking_series},
        "booking_clicks_30d": int(recent.aggregate(c=Sum("booking_clicks"))["c"] or 0),
        "top_posts": [{**t, "id": str(t["id"])} for t in top],
        "range_days": days,
    }


# --------------------------------------------------------------------------------------
# search
# --------------------------------------------------------------------------------------

def search_businesses(query: str = "", *, category: str = "", city: str = "", limit: int = 20) -> list[dict]:
    """Business search by name, tagline, slug and profile tags.

    Name/tagline/slug filters run in SQL; tag matching happens in Python
    because tags live in a JSONField whose containment semantics differ
    between PostgreSQL and SQLite (the CI backend)."""
    from apps.orgs.models import Organization

    qs = Organization.objects.filter(status="active").select_related("mobile_profile")
    if category:
        qs = qs.filter(mobile_profile__category=category)
    if city:
        qs = qs.filter(mobile_profile__city__icontains=city)
    query = (query or "").strip()
    if query:
        matched = list(qs.filter(
            Q(name__icontains=query)
            | Q(slug__icontains=query)
            | Q(mobile_profile__tagline__icontains=query)
        ).order_by("-mobile_profile__featured", "-mobile_profile__follower_count")[:limit])
        if len(matched) < limit:
            # tag search as an additional recall path (JSONField, python-side)
            seen = {o.id for o in matched}
            ql = query.lower()
            for o in qs.order_by("-mobile_profile__follower_count")[:300]:
                if len(matched) >= limit:
                    break
                if o.id in seen:
                    continue
                profile = getattr(o, "mobile_profile", None)
                tags = " ".join(profile.tags or []).lower() if profile else ""
                if ql in tags:
                    matched.append(o)
        return [business_dict(o) for o in matched]
    return [business_dict(o) for o in qs.order_by(
        "-mobile_profile__featured", "-mobile_profile__follower_count")[:limit]]


def search_feed_posts(query: str, limit: int = 20) -> list[dict]:
    if not query.strip():
        return []
    return list(VideoPost.objects.filter(status="active", caption__icontains=query)
                .select_related("org")[:limit])


# --------------------------------------------------------------------------------------
# maintenance tasks (Celery)
# --------------------------------------------------------------------------------------

def purge_expired_stories() -> dict:
    cutoff = utcnow()
    expired = StoryPost.objects.filter(expires_at__lt=cutoff)
    count = expired.count()
    expired.delete()
    return {"purged": count, "cutoff": cutoff.isoformat()}
