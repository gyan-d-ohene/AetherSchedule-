"""Mobile app API surface (/api/v1/mobile/*).

Auth model: the app reuses the platform JWT session family (access +
rotating refresh bound to a UserSession row) — the same credentials the SPA
issues, so a user can be logged in on web and app simultaneously and
revocations apply across both. The mobile wrappers additionally return the
caller's *mode* context (customer / business member / staff member) so the
app can unlock its business console after a single login.

Endpoint families:
  POST /api/v1/mobile/auth/login|refresh|logout   GET auth/session
  GET  /api/v1/mobile/discover/home|search
  GET  /api/v1/mobile/businesses/<slug>            + /posts /reviews
  POST /api/v1/mobile/businesses/<slug>/follow     /reviews
  GET  /api/v1/mobile/feed/videos?tab=for_you|following
  POST /api/v1/mobile/posts/<id>/like|view|share   GET/POST .../comments
  GET  /api/v1/mobile/stories                      GET stories/<slug>
  POST /api/v1/mobile/stories/<id>/view
  GET/POST /api/v1/mobile/chat/conversations       + /messages /read
  GET  /api/v1/mobile/bookings                     POST bookings/create
  POST /api/v1/mobile/bookings/<id>/cancel|reschedule
  GET  /api/v1/mobile/event-types/<id>/slots
  POST /api/v1/mobile/business/*                   org console (posts, stories,
                                                   analytics, appointments, codes)
  GET/POST /api/v1/mobile/notifications*
  POST /api/v1/mobile/devices
"""
from __future__ import annotations

from django.db import transaction
from django.db.models import Avg, Count, F, Q, Sum
from django.http import JsonResponse
from django.utils import timezone as dj_tz

from aether_shared.utils import utcnow

from core.api import ApiError, api_route, paginate
from core.audit import audit

from apps.accounts import services as acct_services
from apps.accounts.api import user_dict
from apps.accounts.models import User
from apps.mobile import services
from apps.mobile.models import (
    UserPost,
    BusinessProfile,
    BusinessReview,
    BookingCode,
    Conversation,
    DeviceToken,
    Follow,
    Message,
    NotificationItem,
    PostComment,
    StoryPost,
    StoryView,
    VideoPost,
)
from apps.orgs.models import Membership, Organization
from apps.scheduling.models import Booking, EventType


# --------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------

def _optional_user(request):
    """Public routes: resolve the caller when a bearer token is present, else
    None (anonymous personalization: feed tab state, following flags)."""
    if getattr(request, "auth", None):
        try:
            return _current_user(request)
        except ApiError:
            return None
    from core.auth import resolve_auth

    ctx = resolve_auth(request)
    if ctx is None or ctx.kind != "user":
        return None
    request.auth = ctx
    try:
        return _current_user(request)
    except ApiError:
        return None


def _current_user(request) -> User:
    from apps.accounts.models import User as U

    u = U.objects.filter(id=request.auth.user_id, is_active=True).first()
    if not u:
        raise ApiError(401, "account_unavailable", "Account is unavailable.")
    return u


def _user_orgs(user) -> list[Organization]:
    return list(Organization.objects.filter(
        Q(owner=user) | Q(memberships__user=user, memberships__status="active"),
    ).distinct())


def _org_for_slug(slug: str) -> Organization:
    org = Organization.objects.filter(slug=slug, status="active").first()
    if not org:
        raise ApiError(404, "not_found", "Business not found.")
    return org


def _require_org_role(user, org, roles=("org_admin", "team_manager", "member")) -> None:
    """The caller must be an active member (or owner) of the org."""
    if org.owner_id == user.id:
        return
    ok = Membership.objects.filter(org=org, user=user, status="active", role__in=roles).exists()
    if not ok:
        raise ApiError(403, "forbidden", "You are not a member of this business.")


def _mode_context(user) -> dict:
    orgs = []
    for org in _user_orgs(user):
        role = "org_admin" if org.owner_id == user.id else (
            Membership.objects.filter(org=org, user=user, status="active")
            .values_list("role", flat=True).first() or "member")
        orgs.append({"slug": org.slug, "name": org.name, "role": role,
                     "logo": services.media_url(org.logo)})
    return {"orgs": orgs}


def _conv_checked(request, conv_id) -> Conversation:
    conv = Conversation.objects.select_related("org", "customer").filter(id=conv_id).first()
    if not conv:
        raise ApiError(404, "not_found", "Conversation not found.")
    if str(conv.customer_id) != str(request.auth.user_id):
        _require_org_role(_current_user(request), conv.org)
    return conv


def _message_dict(m: Message) -> dict:
    return {
        "id": m.id,
        "kind": m.kind,
        "text": m.text,
        "payload": m.payload,
        "from_business": m.sender_is_org,
        "sender_id": str(m.sender_user_id) if m.sender_user_id else None,
        "read": m.read_at is not None,
        "created_at": m.created_at.isoformat(),
    }


def _booking_view(b: Booking) -> dict:
    return {
        "id": str(b.id),
        "org": {"slug": b.org.slug, "name": b.org.name, "logo": services.media_url(b.org.logo)},
        "event_type": {"id": str(b.event_type_id), "name": b.event_type.name,
                       "duration_minutes": b.event_type.duration_minutes},
        "start": b.starts_at.isoformat(),
        "end": b.ends_at.isoformat() if b.ends_at else None,
        "status": b.status,
        "timezone": b.attendee_timezone,
        "created_at": b.created_at.isoformat(),
    }


# --------------------------------------------------------------------------------------
# auth (mobile session wrappers)
# --------------------------------------------------------------------------------------

@api_route(methods=("POST",), auth="public", rate="20/300")
def auth_login(request):
    body = request.json
    user, needs_2fa = acct_services.authenticate(
        body.get("email") or "", body.get("password") or "", request)
    if needs_2fa:
        return {"challenge_required": True,
                "challenge_token": acct_services.issue_challenge_token(user)}
    access, refresh, session = acct_services.issue_session(
        user, remember=bool(body.get("remember")), request=request)
    audit("auth.mobile_login", actor_id=str(user.id), request=request)
    return {
        "access": access, "refresh": refresh, "user": user_dict(user),
        "mode": _mode_context(user),
        "session_id": str(session.id),
    }


@api_route(methods=("POST",), auth="public", rate="60/60")
def auth_refresh(request):
    raw = request.json.get("refresh") or ""
    if not raw:
        raise ApiError(400, "invalid_request", "Field 'refresh' is required.")
    access, refresh, user = acct_services.rotate_refresh(raw, request)
    return {"access": access, "refresh": refresh, "user": user_dict(user),
            "mode": _mode_context(user)}


@api_route(methods=("POST",), auth="user", rate="60/60")
def auth_logout(request):
    from apps.accounts.models import UserSession

    revoked = 0
    session_id = (request.json or {}).get("session_id") or ""
    qs = UserSession.objects.filter(user_id=request.auth.user_id, revoked_at__isnull=True)
    if session_id:
        qs = qs.filter(id=session_id)
    elif request.auth.session_id:
        qs = qs.filter(id=request.auth.session_id)
    from django.utils import timezone as _tz

    revoked = qs.update(revoked_at=_tz.now())
    return {"revoked": revoked}


@api_route(methods=("POST",), auth="public", rate="10/300")
def auth_register(request):
    body = request.json
    user, _verify_token = acct_services.register_user(
        email=(body.get("email") or "").strip().lower(),
        password=body.get("password") or "",
        full_name=(body.get("full_name") or "").strip(),
        tos_accepted=bool(body.get("tos_accepted")),
        privacy_accepted=bool(body.get("privacy_accepted")),
        request=request,
        language=(body.get("language") or "en")[:12],
        timezone_name=(body.get("timezone") or "UTC")[:64],
    )
    # the app delivers the verification email through the normal mail pipeline
    try:
        from core.mail import queue_email

        queue_email(key="verify_email", to_email=user.email, locale=user.language,
                    context={"token": _verify_token, "name": user.full_name or user.email})
    except Exception:  # noqa: BLE001 — mail pipeline is async anyway
        pass
    return {"user": user_dict(user), "email_verification_required": not user.email_verified}


@api_route(methods=("GET",), auth="user")
def auth_session(request):
    user = _current_user(request)
    return {"user": user_dict(user), "mode": _mode_context(user)}


# --------------------------------------------------------------------------------------
# discover + business profiles
# --------------------------------------------------------------------------------------

@api_route(methods=("GET",), auth="public", rate="120/60")
def discover_home(request):
    from apps.orgs.models import Organization

    user = _optional_user(request)
    city = (request.GET.get("city") or "").strip()
    featured = Organization.objects.filter(
        status="active", mobile_profile__featured=True)
    if city:
        featured = featured.filter(mobile_profile__city__icontains=city)
    trending = services.feed_queryset(None, "for_you")[:10]
    return {
        "categories": [{"key": k, "label": label} for k, label in BusinessProfile.CATEGORIES],
        "featured_businesses": [services.business_dict(o, viewer=user) for o in featured[:12]],
        "trending_posts": [services.post_dict(p, viewer=user) for p in trending],
        "story_ring": services.story_ring(user) if user else [],
    }


@api_route(methods=("GET",), auth="public", rate="120/60")
def discover_search(request):
    user = _optional_user(request)
    query = (request.GET.get("q") or "").strip()
    category = (request.GET.get("category") or "").strip()
    city = (request.GET.get("city") or "").strip()
    businesses = services.search_businesses(query, category=category, city=city)
    posts = [services.post_dict(p, viewer=user) for p in services.search_feed_posts(query)]
    return {"query": query, "businesses": businesses, "posts": posts,
            "categories": [{"key": k, "label": label} for k, label in BusinessProfile.CATEGORIES]}


@api_route(methods=("GET",), auth="public", rate="120/60")
def business_detail(request, slug):
    user = _optional_user(request)
    org = _org_for_slug(slug)
    return services.business_dict(org, viewer=user, full=True)


@api_route(methods=("GET",), auth="public", rate="120/60")
def business_posts(request, slug):
    user = _optional_user(request)
    org = _org_for_slug(slug)
    qs = VideoPost.objects.filter(org=org, status="active").order_by("-pinned", "-created_at")
    return paginate(request, qs, lambda p, **kw: services.post_dict(p, viewer=user), default_page_size=10)


@api_route(methods=("GET",), auth="public", rate="60/60")
def business_reviews(request, slug):
    org = _org_for_slug(slug)
    qs = BusinessReview.objects.filter(org=org, is_hidden=False).select_related("user")
    return paginate(request, qs, lambda r, **kw: {
        "id": str(r.id),
        "rating": r.rating,
        "text": r.text,
        "reply": r.reply_text,
        "author": r.user.display_name or (r.user.full_name or r.user.email.split("@")[0]),
        "created_at": r.created_at.isoformat(),
    })


@api_route(methods=("POST",), auth="user", rate="10/300")
def business_follow_toggle(request, slug):
    user = _current_user(request)
    org = _org_for_slug(slug)
    follow, created = Follow.objects.get_or_create(user=user, org=org)
    if created:
        BusinessProfile.objects.filter(org=org).update(follower_count=F("follower_count") + 1)
        if org.owner_id and org.owner_id != user.id:
            services.notify(org.owner, kind="follow",
                            title=f"@{user.display_name or user.email} started following {org.name}",
                            data={"org": org.slug})
        return {"following": True}
    follow.delete()
    BusinessProfile.objects.filter(org=org).update(follower_count=F("follower_count") - 1)
    return {"following": False}


@api_route(methods=("POST",), auth="user", rate="10/300")
def business_review_create(request, slug):
    user = _current_user(request)
    org = _org_for_slug(slug)
    body = request.json
    rating = body.get("rating")
    try:
        rating = int(rating)
    except (TypeError, ValueError):
        rating = 0
    if not 1 <= rating <= 5:
        raise ApiError(400, "invalid_field", "rating must be 1-5.", details={"field": "rating"})
    if BusinessReview.objects.filter(org=org, user=user).exists():
        raise ApiError(409, "conflict", "You already reviewed this business. Your review can be updated in Profile.")
    review = BusinessReview.objects.create(org=org, user=user, rating=rating,
                                           text=(body.get("text") or "")[:800])
    agg = BusinessReview.objects.filter(org=org, is_hidden=False).aggregate(
        avg=Avg("rating"), n=Count("id"))
    BusinessProfile.objects.filter(org=org).update(
        rating_avg=agg["avg"] or 0, rating_count=agg["n"] or 0)
    return {"review": {"id": str(review.id), "rating": review.rating}, "rating_avg": float(agg["avg"] or 0)}, 201


# --------------------------------------------------------------------------------------
# feed
# --------------------------------------------------------------------------------------

@api_route(methods=("GET",), auth="public", rate="120/60")
def feed_videos(request):
    user = _optional_user(request)
    tab = (request.GET.get("tab") or "for_you").strip()
    if tab not in ("for_you", "following"):
        tab = "for_you"
    qs = services.feed_queryset(user, tab)
    try:
        page_size = max(1, min(30, int(request.GET.get("page_size") or 8)))
    except (TypeError, ValueError):
        page_size = 8
    try:
        offset = max(0, min(10000, int(request.GET.get("offset") or 0)))
    except (TypeError, ValueError):
        offset = 0
    items = [services.post_dict(p, viewer=user) for p in qs[offset:offset + page_size]]
    next_offset = offset + page_size if len(items) == page_size else None
    return {"items": items, "offset": offset, "next_offset": next_offset, "tab": tab}


@api_route(methods=("POST",), auth="user", rate="60/60")
def post_like(request, post_id):
    user = _current_user(request)
    post = VideoPost.objects.filter(id=post_id, status="active").select_related("org").first()
    if not post:
        raise ApiError(404, "not_found", "Post not found.")
    return services.toggle_like(post, user)


@api_route(methods=("POST",), auth="user", rate="240/60")
def post_view(request, post_id):
    """Impression tracking: 1 view per user per post (deduplicated softly)."""
    post = VideoPost.objects.filter(id=post_id).first()
    if not post:
        raise ApiError(404, "not_found", "Post not found.")
    user = _optional_user(request)
    watched = 0
    try:
        watched = max(0, min(3600, int((request.json or {}).get("watched_seconds") or 0)))
    except (TypeError, ValueError):
        watched = 0
    from apps.mobile.models import FeedImpression

    FeedImpression.objects.create(post=post, user=user,
                                  surface=(request.json or {}).get("surface") or "for_you",
                                  watched_seconds=watched)
    VideoPost.objects.filter(id=post.id).update(views=F("views") + 1)
    return {"ok": True}


@api_route(methods=("POST",), auth="user", rate="60/60")
def post_share(request, post_id):
    user = _current_user(request)
    post = VideoPost.objects.filter(id=post_id, status="active").select_related("org").first()
    if not post:
        raise ApiError(404, "not_found", "Post not found.")
    VideoPost.objects.filter(id=post.id).update(share_count=F("share_count") + 1)
    code = BookingCode.objects.filter(org=post.org, is_active=True).first()
    deep_link = f"aether://book/{code.code}" if code else f"aether://business/{post.org.slug}"
    audit("mobile.post_shared", actor_id=str(user.id), target_type="video_post",
          target_id=str(post.id), request=request)
    return {"shares": post.share_count + 1, "deep_link": deep_link,
            "share_text": f"{post.org.name} on Aether — book them here: {deep_link}"}


@api_route(methods=("GET", "POST"), auth="public", rate="60/60")
def post_comments(request, post_id):
    post = VideoPost.objects.filter(id=post_id, status="active").first()
    if not post:
        raise ApiError(404, "not_found", "Post not found.")
    if request.method == "POST":
        # public endpoint: comments GET is open, posting requires a user —
        # resolve the bearer manually (request.auth is unset for public routes)
        from core.auth import resolve_auth

        ctx = resolve_auth(request)
        if ctx is None or ctx.kind != "user":
            raise ApiError(401, "unauthorized", "Authentication required.")
        request.auth = ctx
        user = _current_user(request)
        text = ((request.json or {}).get("text") or "").strip()
        if not text:
            raise ApiError(400, "missing_field", "Field 'text' is required.")
        reply_to_id = (request.json or {}).get("reply_to")
        reply = PostComment.objects.filter(id=reply_to_id, post=post).first() if reply_to_id else None
        comment = services.add_comment(post, user, text, reply_to=reply)
        return {"comment": {
            "id": comment.id, "text": comment.text,
            "author": user.display_name or (user.full_name or user.email.split("@")[0]),
            "created_at": comment.created_at.isoformat(),
        }}, 201
    qs = post.comments.filter(is_hidden=False).select_related("user")
    return paginate(request, qs, lambda c, **kw: {
        "id": c.id, "text": c.text,
        "author": c.user.display_name or (c.user.full_name or c.user.email.split("@")[0]),
        "reply_to": str(c.reply_to_id) if c.reply_to_id else None,
        "created_at": c.created_at.isoformat(),
    })


# --------------------------------------------------------------------------------------
# stories
# --------------------------------------------------------------------------------------

@api_route(methods=("GET",), auth="user", rate="120/60")
def stories_ring(request):
    user = _current_user(request)
    return {"ring": services.story_ring(user)}


@api_route(methods=("GET",), auth="public", rate="120/60")
def org_stories(request, slug):
    user = _optional_user(request)
    org = _org_for_slug(slug)
    stories = StoryPost.objects.filter(org=org, expires_at__gt=utcnow()).order_by("created_at")
    seen_ids = set()
    if user:
        seen_ids = set(StoryView.objects.filter(user=user, story__in=stories).values_list("story_id", flat=True))
    return {"org": services.business_dict(org, viewer=user), "stories": [{
        "id": str(s.id), "kind": s.kind, "media": services.media_url(s.media),
        "caption": s.caption, "event_type_id": str(s.event_type_id) if s.event_type_id else None,
        "view_count": s.view_count, "seen": str(s.id) in seen_ids,
        "expires_at": s.expires_at.isoformat(),
        "created_at": s.created_at.isoformat(),
    } for s in stories]}


@api_route(methods=("POST",), auth="user", rate="240/60")
def story_view(request, story_id):
    user = _current_user(request)
    story = StoryPost.objects.filter(id=story_id, expires_at__gt=utcnow()).first()
    if not story:
        raise ApiError(404, "not_found", "Story expired or not found.")
    _view, created = StoryView.objects.get_or_create(story=story, user=user)
    if created:
        StoryPost.objects.filter(id=story.id).update(view_count=F("view_count") + 1)
    return {"view_count": story.view_count + (1 if created else 0)}


# --------------------------------------------------------------------------------------
# chat
# --------------------------------------------------------------------------------------

@api_route(methods=("GET", "POST"), auth="user", rate="60/60")
def chat_conversations(request):
    user = _current_user(request)
    if request.method == "POST":
        slug = (request.json or {}).get("org_slug") or ""
        org = _org_for_slug(slug)
        conv = services.open_conversation(user, org,
                                          subject=(request.json or {}).get("subject") or "")
        return {"conversation": _conversation_dict(conv, user)}, 201
    # conversations where the user is the customer OR a member of the org
    member_org_ids = [o.id for o in _user_orgs(user)]
    qs = Conversation.objects.filter(
        Q(customer=user) | Q(org_id__in=member_org_ids)
    ).select_related("org", "customer")
    return paginate(request, qs, lambda c, **kw: _conversation_dict(c, user))


def _conversation_dict(c: Conversation, viewer: User) -> dict:
    is_customer = str(c.customer_id) == str(viewer.id)
    return {
        "id": str(c.id),
        "org": {"slug": c.org.slug, "name": c.org.name, "logo": services.media_url(c.org.logo)},
        "customer": {"id": str(c.customer_id), "name": c.customer.display_name or c.customer.email},
        "subject": c.subject,
        "is_customer_side": is_customer,
        "unread": c.customer_unread if is_customer else c.org_unread,
        "last_message_preview": c.last_message_preview,
        "last_message_at": c.last_message_at.isoformat(),
    }


@api_route(methods=("GET", "POST"), auth="user", rate="120/60")
def conversation_messages(request, conv_id):
    user = _current_user(request)
    conv = _conv_checked(request, conv_id)
    if request.method == "POST":
        body = request.json or {}
        kind = (body.get("kind") or "text").strip()
        text = (body.get("text") or "").strip()
        payload = body.get("payload") if isinstance(body.get("payload"), dict) else {}
        if kind == "booking_card":
            booking_id = str(payload.get("booking_id") or "")
            booking = Booking.objects.filter(id=booking_id).first()
            if not booking or (booking.org_id != conv.org_id and booking.attendee_email != conv.customer.email):
                raise ApiError(400, "invalid_payload", "booking_id does not belong to this conversation.")
            payload = {"booking_id": str(booking.id), "event_type": booking.event_type.name,
                       "start": booking.starts_at.isoformat(), "org_slug": booking.org.slug,
                       "status": booking.status}
        elif kind == "media":
            if not str(payload.get("url", "")).startswith("/uploads/mobile/"):
                raise ApiError(400, "invalid_payload", "media payload.url must be an uploaded mobile media path.")
        elif kind != "text":
            raise ApiError(400, "invalid_field", "kind must be text, media or booking_card.")
        if kind == "text" and not text:
            raise ApiError(400, "missing_field", "Field 'text' is required for text messages.")
        msg = services.send_message(conv, sender=user,
                                    sender_is_org=str(conv.customer_id) != str(user.id),
                                    kind=kind, text=text, payload=payload)
        return {"message": _message_dict(msg)}, 201
    qs = conv.messages.all()
    return paginate(request, qs, _message_dict, default_page_size=40)


@api_route(methods=("POST",), auth="user", rate="120/60")
def conversation_read(request, conv_id):
    user = _current_user(request)
    conv = _conv_checked(request, conv_id)
    is_customer = str(conv.customer_id) == str(user.id)
    now = utcnow()
    Message.objects.filter(conversation=conv, read_at__isnull=True,
                           sender_is_org=is_customer).update(read_at=now)
    Conversation.objects.filter(id=conv.id).update(
        **({"customer_unread": 0} if is_customer else {"org_unread": 0}))
    return {"read": True}


# --------------------------------------------------------------------------------------
# bookings (customer)
# --------------------------------------------------------------------------------------

@api_route(methods=("GET",), auth="user", rate="120/60")
def my_bookings(request):
    user = _current_user(request)
    qs = Booking.objects.filter(
        Q(attendee_email=user.email) | Q(host_user=user)
    ).select_related("org", "event_type").order_by("-starts_at")
    status = (request.GET.get("status") or "").strip()
    if status == "upcoming":
        qs = qs.filter(starts_at__gte=utcnow(), status__in=("pending_approval", "confirmed", "pending_payment"))
    elif status:
        qs = qs.filter(status=status)
    return paginate(request, qs, _booking_view)


@api_route(methods=("GET",), auth="user", rate="120/60")
def event_type_slots(request, event_type_id):
    """Slots for a bookable service — proxied to the scheduling engine, which
    owns availability math, holds and concurrency."""
    from core.engine_client import engine_request

    et = EventType.objects.filter(id=event_type_id, status="active", deleted_at__isnull=True).first()
    if not et:
        raise ApiError(404, "not_found", "Service not found.")
    params = {k: request.GET.get(k) for k in ("from", "to", "days", "duration_minutes", "timezone")
              if request.GET.get(k)}
    params["event_type_id"] = str(et.id)
    data = engine_request("GET", "/slots", params=params, request=request)
    data["event_type"] = {"id": str(et.id), "name": et.name,
                          "duration_minutes": et.duration_minutes,
                          "org": {"slug": et.org.slug, "name": et.org.name}}
    return data


@api_route(methods=("POST",), auth="user", rate="12/300")
def booking_create(request):
    """Create a booking as the logged-in app user. The engine owns slot
    concurrency; this wrapper supplies the attendee from the session."""
    from core.engine_client import engine_request

    user = _current_user(request)
    body = request.json or {}
    et = EventType.objects.filter(id=body.get("event_type_id") or "", status="active",
                                  deleted_at__isnull=True).select_related("org").first()
    if not et:
        raise ApiError(404, "not_found", "Service not found.")
    if not body.get("start"):
        raise ApiError(400, "missing_field", "Field 'start' is required.")
    forward = {
        "event_type_id": str(et.id),
        "start": body.get("start"),
        "duration_minutes": body.get("duration_minutes"),
        "attendee": {
            "name": user.display_name or user.full_name or user.email.split("@")[0],
            "email": user.email,
            "timezone": (body.get("timezone") or user.timezone or "UTC")[:64],
            "phone": (body.get("phone") or "")[:32],
        },
        "answers": body.get("answers") or {},
        "idempotency_key": body.get("idempotency_key"),
        "source": "mobile_app",
    }
    data = engine_request("POST", "/bookings", json_body=forward, request=request)
    # business profile booking counter + notification
    profile = services.ensure_business_profile(et.org)
    BusinessProfile.objects.filter(id=profile.id).update(booking_count=F("booking_count") + 1)
    if et.org.owner_id:
        services.notify(et.org.owner, kind="booking",
                        title=f"New booking for {et.name}",
                        body=f"{user.display_name or user.email} booked {et.name}.",
                        data={"org": et.org.slug})
    # --- Outcome AI: attribute this booking to its tracked link (if any) ---
    try:
        from apps.growth import outcome as outcome_svc

        token = outcome_svc.extract_outcome_token(request)
        if token:
            booking_ref = str((data or {}).get("id") or (data or {}).get("booking_id") or "")
            outcome_svc.record_lead(et.org, token, ref=booking_ref, meta={"event_type": et.name})
            outcome_svc.record_booking(et.org, token, booking_ref=booking_ref)
    except Exception:  # noqa: BLE001 — attribution must never break booking
        pass
    return data, 201


@api_route(methods=("POST",), auth="user", rate="20/60")
def booking_cancel(request, booking_id):
    from core.engine_client import engine_request

    user = _current_user(request)
    b = Booking.objects.filter(id=booking_id).select_related("org").first()
    if not b:
        raise ApiError(404, "not_found", "Booking not found.")
    if b.attendee_email != user.email and b.host_user_id != user.id:
        raise ApiError(403, "forbidden", "This booking is not yours.")
    return engine_request("POST", f"/bookings/{booking_id}/cancel",
                          json_body={"reason": (request.json or {}).get("reason") or "cancelled in app"},
                          request=request)


@api_route(methods=("POST",), auth="user", rate="20/60")
def booking_reschedule(request, booking_id):
    from core.engine_client import engine_request

    user = _current_user(request)
    b = Booking.objects.filter(id=booking_id).select_related("org").first()
    if not b:
        raise ApiError(404, "not_found", "Booking not found.")
    if b.attendee_email != user.email and b.host_user_id != user.id:
        raise ApiError(403, "forbidden", "This booking is not yours.")
    new_start = (request.json or {}).get("start") or ""
    if not new_start:
        raise ApiError(400, "missing_field", "Field 'start' is required.")
    return engine_request("POST", f"/bookings/{booking_id}/reschedule",
                          json_body={"start": new_start}, request=request)


# --------------------------------------------------------------------------------------
# business console (org member only)
# --------------------------------------------------------------------------------------

@api_route(methods=("POST",), auth="user", rate="30/300")
def business_post_create(request, slug=None):
    """Publish a video post (multipart: video file + thumbnail + fields).

    ONLY businesses may publish. The caller must be an active member of the
    org; the post is attributed to the org, never the personal account."""
    user = _current_user(request)
    _require_business_account(user)  # Business side is verified-only (Directive 4)
    slug = (slug or request.POST.get("org_slug") or "").strip()
    org = _org_for_slug(slug)
    _require_org_role(user, org)
    video = request.FILES.get("video")
    if video is None:
        raise ApiError(400, "missing_field", "A 'video' file is required.")
    try:
        video_rel = services.save_media(video, kind="video")
    except ValueError as exc:
        raise ApiError(400, "invalid_media", str(exc)) from None
    thumbnail = request.FILES.get("thumbnail")
    thumb_rel = ""
    if thumbnail is not None:
        try:
            thumb_rel = services.save_media(thumbnail, kind="thumbnail")
        except ValueError as exc:
            raise ApiError(400, "invalid_media", str(exc)) from None
    event_type = None
    if request.POST.get("event_type_id"):
        event_type = EventType.objects.filter(id=request.POST.get("event_type_id"), org=org).first()
        if not event_type:
            raise ApiError(400, "invalid_field", "event_type_id does not belong to this business.")
    try:
        duration = max(0, min(600, int(request.POST.get("duration_seconds") or 0)))
    except (TypeError, ValueError):
        duration = 0
    post = VideoPost.objects.create(
        org=org, caption=(request.POST.get("caption") or "")[:2200],
        video=video_rel, thumbnail=thumb_rel, duration_seconds=duration,
        sound_name=(request.POST.get("sound_name") or "")[:120],
        event_type=event_type, published_by=user,
        width=max(0, min(8192, int(request.POST.get("width") or 0) or 0)),
        height=max(0, min(8192, int(request.POST.get("height") or 0) or 0)),
    )
    BusinessProfile.objects.filter(org=org).update(post_count=F("post_count") + 1)
    # --- Self-Driving Profile: attaching a topic publishes it (mobile channel) ---
    topic_id = (request.POST.get("topic_id") or "").strip()
    if topic_id:
        try:
            from apps.growth.topics import attach_topic_to_post

            attach_topic_to_post(org, topic_id, post)
        except Exception:  # noqa: BLE001 — topic linkage is best-effort
            pass
    # notify followers (push + persisted notifications, capped for large orgs)
    follower_ids = list(Follow.objects.filter(org=org, notifications_enabled=True)
                        .values_list("user_id", flat=True)[:500])
    for uid in follower_ids:
        services.notify(User(id=uid), kind="post", title=f"{org.name} posted a new video",
                        body=(post.caption or "")[:120], data={"post_id": str(post.id), "org": org.slug})
    audit("mobile.post_published", actor_id=str(user.id), org_id=str(org.id),
          target_type="video_post", target_id=str(post.id), request=request)
    return {"post": services.post_dict(post, viewer=user)}, 201


@api_route(methods=("DELETE",), auth="user", rate="30/60")
def business_post_delete(request, post_id):
    user = _current_user(request)
    post = VideoPost.objects.select_related("org").filter(id=post_id).first()
    if not post:
        raise ApiError(404, "not_found", "Post not found.")
    _require_org_role(user, post.org)
    post.status = "removed"
    post.save(update_fields=["status"])
    BusinessProfile.objects.filter(org=post.org).update(post_count=F("post_count") - 1)
    audit("mobile.post_removed", actor_id=str(user.id), target_type="video_post",
          target_id=str(post.id), request=request)
    return {"removed": True}


@api_route(methods=("POST",), auth="user", rate="30/300")
def business_story_create(request, slug=None):
    user = _current_user(request)
    slug = (slug or request.POST.get("org_slug") or "").strip()
    org = _org_for_slug(slug)
    _require_org_role(user, org)
    media = request.FILES.get("media")
    if media is None:
        raise ApiError(400, "missing_field", "A 'media' file is required.")
    kind = (request.POST.get("kind") or "").strip()
    if kind not in ("image", "video"):
        kind = "video" if (media.name or "").lower().endswith((".mp4", ".mov", ".webm", ".m4v")) else "image"
    try:
        media_rel = services.save_media(media, kind="story_video" if kind == "video" else "story_image")
    except ValueError as exc:
        raise ApiError(400, "invalid_media", str(exc)) from None
    event_type = None
    if request.POST.get("event_type_id"):
        event_type = EventType.objects.filter(id=request.POST.get("event_type_id"), org=org).first()
    story = services.create_story(org, media_rel=media_rel, kind=kind,
                                  caption=(request.POST.get("caption") or ""),
                                  event_type=event_type, created_by=user)
    return {"story": {"id": str(story.id), "kind": story.kind,
                      "media": services.media_url(story.media), "expires_at": story.expires_at.isoformat()}}, 201


@api_route(methods=("GET",), auth="user", rate="120/60")
def business_dashboard(request, slug):
    user = _current_user(request)
    org = _org_for_slug(slug)
    _require_org_role(user, org)
    days = 30
    try:
        days = max(7, min(90, int(request.GET.get("days") or 30)))
    except (TypeError, ValueError):
        days = 30
    return services.business_dashboard(org, days=days)


@api_route(methods=("GET",), auth="user", rate="120/60")
def business_appointments(request, slug):
    """Org-side appointment list for the business console."""
    user = _current_user(request)
    org = _org_for_slug(slug)
    _require_org_role(user, org)
    qs = Booking.objects.filter(org=org).select_related("event_type").order_by("-starts_at")
    scope = (request.GET.get("scope") or "upcoming").strip()
    if scope == "upcoming":
        qs = qs.filter(starts_at__gte=utcnow()).exclude(status__in=("cancelled", "completed"))
    elif scope == "today":
        start = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        qs = qs.filter(starts_at__gte=start, starts_at__lt=start + dj_tz.timedelta(days=1))
    elif scope == "past":
        qs = qs.filter(starts_at__lt=utcnow())
    return paginate(request, qs, lambda b, **kw: {
        "id": str(b.id),
        "event_type": b.event_type.name,
        "attendee": {"name": b.attendee_name, "email": b.attendee_email},
        "start": b.starts_at.isoformat(),
        "status": b.status,
    })


@api_route(methods=("POST",), auth="user", rate="30/60")
def business_appointment_action(request, slug, booking_id):
    user = _current_user(request)
    org = _org_for_slug(slug)
    _require_org_role(user, org)
    b = Booking.objects.filter(id=booking_id, org=org).first()
    if not b:
        raise ApiError(404, "not_found", "Booking not found.")
    action = (request.json or {}).get("action") or ""
    if action == "confirm":
        b.status = "confirmed"
        b.save(update_fields=["status"])
    elif action == "cancel":
        b.status = "cancelled"
        b.save(update_fields=["status"])
    elif action == "complete":
        b.status = "completed"
        b.save(update_fields=["status"])
    else:
        raise ApiError(400, "invalid_field", "action must be confirm, cancel or complete.")
    audit("mobile.appointment_action", actor_id=str(user.id), org_id=str(org.id),
          target_type="booking", target_id=str(b.id),
          metadata={"action": action}, request=request)
    if b.attendee_email:
        attendee = User.objects.filter(email=b.attendee_email).first()
        if attendee:
            services.notify(attendee, kind="booking", title=f"Your booking at {org.name} is {b.status}",
                            data={"booking_id": str(b.id), "org": org.slug})
    return {"id": str(b.id), "status": b.status}


@api_route(methods=("GET", "POST"), auth="user", rate="60/60")
def business_codes(request, slug):
    """Booking codes: deep-link cards that open the app booking page."""
    user = _current_user(request)
    org = _org_for_slug(slug)
    _require_org_role(user, org)
    if request.method == "POST":
        et = None
        if (request.json or {}).get("event_type_id"):
            et = EventType.objects.filter(id=request.json.get("event_type_id"), org=org).first()
            if not et:
                raise ApiError(400, "invalid_field", "event_type_id does not belong to this business.")
        code = services.create_booking_code(org, event_type=et,
                                            label=(request.json or {}).get("label") or "",
                                            created_by=user)
        return {"code": _code_dict(code)}, 201
    qs = org.booking_codes.order_by("-created_at")
    return paginate(request, qs, _code_dict)


def _code_dict(c: BookingCode) -> dict:
    return {
        "id": str(c.id), "code": c.code, "label": c.label,
        "event_type_id": str(c.event_type_id) if c.event_type_id else None,
        "event_type": c.event_type.name if c.event_type_id else None,
        "deep_link": f"aether://book/{c.code}",
        "universal_link": f"/b/{c.code}",
        "scans": c.scans, "last_scan_at": c.last_scan_at.isoformat() if c.last_scan_at else None,
        "is_active": c.is_active, "created_at": c.created_at.isoformat(),
    }


@api_route(methods=("PATCH",), auth="user", rate="30/60")
def business_profile_update(request, slug):
    """Update the consumer-facing profile shown in the app."""
    user = _current_user(request)
    org = _org_for_slug(slug)
    _require_org_role(user, org, roles=("org_admin", "team_manager"))
    profile = services.ensure_business_profile(org)
    body = request.json or {}
    max_lengths = {"tagline": 140, "about": 20000, "phone": 32, "website": 255,
                   "address_line": 200, "city": 80, "country": 80,
                   "category": 24, "price_range": 4}
    fields = []
    for f in ("tagline", "about", "phone", "website", "address_line", "city", "country",
              "category", "price_range"):
        if f in body:
            setattr(profile, f, str(body[f] or "")[:max_lengths[f]])
            fields.append(f)
    if "tags" in body and isinstance(body.get("tags"), list):
        profile.tags = [str(t)[:40] for t in body["tags"][:12]]
        fields.append("tags")
    if "opening_hours" in body and isinstance(body.get("opening_hours"), list):
        profile.opening_hours = body["opening_hours"][:14]
        fields.append("opening_hours")
    if "cover_media" in body:
        profile.cover_media = str(body["cover_media"])[:255]
        fields.append("cover_media")
    if fields:
        profile.save()
    audit("mobile.profile_updated", actor_id=str(user.id), org_id=str(org.id),
          metadata={"fields": fields}, request=request)
    return services.business_dict(org, viewer=user, full=True)


# --------------------------------------------------------------------------------------
# notifications + devices
# --------------------------------------------------------------------------------------

@api_route(methods=("GET",), auth="user", rate="120/60")
def notifications_list(request):
    user = _current_user(request)
    qs = NotificationItem.objects.filter(user=user)
    return paginate(request, qs, lambda n, **kw: {
        "id": str(n.id), "kind": n.kind, "title": n.title, "body": n.body,
        "data": n.data, "read": n.read_at is not None,
        "created_at": n.created_at.isoformat(),
    })


@api_route(methods=("POST",), auth="user", rate="120/60")
def notification_read(request, notification_id):
    user = _current_user(request)
    NotificationItem.objects.filter(id=notification_id, user=user, read_at__isnull=True)\
        .update(read_at=utcnow())
    return {"read": True}


@api_route(methods=("POST",), auth="user", rate="60/60")
def notifications_read_all(request):
    user = _current_user(request)
    count = NotificationItem.objects.filter(user=user, read_at__isnull=True).update(read_at=utcnow())
    return {"marked": count}


@api_route(methods=("POST",), auth="user", rate="30/60")
def device_register(request):
    user = _current_user(request)
    body = request.json or {}
    token = (body.get("token") or "").strip()
    if not token or len(token) > 512:
        raise ApiError(400, "invalid_field", "Field 'token' is required.")
    platform = (body.get("platform") or "android").strip()
    if platform not in ("android", "ios", "web"):
        platform = "android"
    obj, _created = DeviceToken.objects.update_or_create(
        user=user, token=token,
        defaults={"platform": platform, "app_version": (body.get("app_version") or "")[:24],
                  "locale": (body.get("locale") or "")[:12], "last_seen_at": utcnow()})
    return {"registered": True, "platform": obj.platform}


@api_route(methods=("POST",), auth="user", rate="30/60")
def device_unregister(request):
    user = _current_user(request)
    token = (request.json or {}).get("token") or ""
    deleted, _ = DeviceToken.objects.filter(user=user, token=token).delete()
    return {"deleted": bool(deleted)}


# --------------------------------------------------------------------------------------
# two-sided architecture (Directive 4)
# --------------------------------------------------------------------------------------

def _require_business_account(user) -> None:
    """The Business side unlocks ONLY after web-based verification."""
    if getattr(user, "account_type", "consumer") != "business":
        raise ApiError(403, "business_account_required",
                       "This feature is exclusive to verified business accounts. "
                       "Verify your business on the web to unlock it.")


@api_route(methods=("POST",), auth="user", rate="10/300")
def business_verify(request):
    """Web-based verification completion: caller must own an organization
    with at least one active bookable service. Flips the shared identity to
    `business` (same JWT session, new account_type claim on next refresh)."""
    user = _current_user(request)
    org = Organization.objects.filter(owner=user, status="active").first()
    if not org:
        raise ApiError(400, "no_organization",
                       "Create your business profile on the web before verifying.")
    has_service = EventType.objects.filter(org=org, status="active").exists()
    if not has_service:
        raise ApiError(400, "no_services",
                       "Add at least one bookable service to your business, then verify.")
    user.account_type = "business"
    from aether_shared.utils import utcnow as _utcnow

    user.business_verified_at = _utcnow()
    user.save(update_fields=["account_type", "business_verified_at", "updated_at"])
    audit("mobile.business_verified", actor_id=str(user.id), org_id=str(org.id),
          request=request)
    return {"user": user_dict(user), "mode": _mode_context(user),
            "account_type": "business",
            "note": "Re-login or refresh your session to receive the updated JWT claim."}


@api_route(methods=("POST",), auth="user", rate="10/300")
def me_post_create(request):
    """Consumer "Me"-side post: video/text ONLY. Any URL field is stripped by
    design — external links and CTAs are Business-account exclusives."""
    user = _current_user(request)
    video = request.FILES.get("video")
    if video is None:
        raise ApiError(400, "missing_field", "A 'video' file is required.")
    try:
        video_rel = services.save_media(video, kind="video")
    except ValueError as exc:
        raise ApiError(400, "invalid_media", str(exc)) from None
    thumbnail = request.FILES.get("thumbnail")
    thumb_rel = ""
    if thumbnail is not None:
        try:
            thumb_rel = services.save_media(thumbnail, kind="thumbnail")
        except ValueError as exc:
            raise ApiError(400, "invalid_media", str(exc)) from None
    try:
        duration = max(0, min(600, int(request.POST.get("duration_seconds") or 0)))
    except (TypeError, ValueError):
        duration = 0
    post = UserPost.objects.create(
        user=user, caption=(request.POST.get("caption") or "")[:2200],
        video=video_rel, thumbnail=thumb_rel, duration_seconds=duration)
    return {"post": {"id": str(post.id), "caption": post.caption,
                     "video": services.media_url(post.video),
                     "thumbnail": services.media_url(post.thumbnail),
                     "created_at": post.created_at.isoformat()}}, 201


@api_route(methods=("GET",), auth="user", rate="120/60")
def me_posts(request):
    user = _current_user(request)
    qs = UserPost.objects.filter(user=user, status="active")
    items = [{"id": str(p.id), "caption": p.caption,
              "video": services.media_url(p.video),
              "views": p.views, "likes": p.like_count,
              "created_at": p.created_at.isoformat()} for p in qs[:50]]
    return {"items": items, "total": len(items)}


@api_route(methods=("POST",), auth="user", rate="30/300")
def business_ad_create(request, slug=None):
    """Ad Post: clickable CTA + pricing + advanced metadata. BUSINESS-ONLY —
    requires both a verified business account and an active org membership."""
    user = _current_user(request)
    _require_business_account(user)
    slug = (slug or request.POST.get("org_slug") or "").strip()
    org = _org_for_slug(slug)
    _require_org_role(user, org, roles=("org_admin", "team_manager"))
    from apps.billing.tiers import UpgradeRequired
    from apps.growth import gating as growth_gating

    try:
        growth_gating.require(org, "ad_posts")
    except UpgradeRequired:
        raise ApiError(402, "subscription_required",
                       "Ad Posts require a paid plan. Upgrade to Growth or higher.",
                       details={"upgrade_url": "/pricing",
                                "tier": growth_gating.active_tier(org)}) from None
    video = request.FILES.get("video")
    if video is None:
        raise ApiError(400, "missing_field", "A 'video' file is required.")
    try:
        video_rel = services.save_media(video, kind="video")
    except ValueError as exc:
        raise ApiError(400, "invalid_media", str(exc)) from None
    thumbnail = request.FILES.get("thumbnail")
    thumb_rel = ""
    if thumbnail is not None:
        try:
            thumb_rel = services.save_media(thumbnail, kind="thumbnail")
        except ValueError as exc:
            raise ApiError(400, "invalid_media", str(exc)) from None
    try:
        duration = max(0, min(600, int(request.POST.get("duration_seconds") or 0)))
    except (TypeError, ValueError):
        duration = 0
    try:
        promo_price = max(0, min(100000_00, int(request.POST.get("promo_price_cents") or 0)))
    except (TypeError, ValueError):
        promo_price = 0
    post = VideoPost.objects.create(
        org=org, caption=(request.POST.get("caption") or "")[:2200],
        video=video_rel, thumbnail=thumb_rel, duration_seconds=duration,
        event_type=None, published_by=user, is_ad=True,
        cta_label=(request.POST.get("cta_label") or "Learn more")[:40],
        cta_url=(request.POST.get("cta_url") or "")[:500],
        promo_price_cents=promo_price,
        promo_currency=(request.POST.get("promo_currency") or org.currency or "USD")[:8],
        promo_text=(request.POST.get("promo_text") or "")[:120])
    # --- Outcome AI: route the CTA through a tracked link when possible ---
    if post.cta_url:
        try:
            from apps.growth.outcome import ensure_link, link_public_url

            link = ensure_link(org, post.cta_url, label=f"ad:{post.id}", post=post)
            post.cta_url = link_public_url(link)
            post.save(update_fields=["cta_url", "updated_at"])
        except Exception:  # noqa: BLE001 — attribution must never break publishing
            pass
    BusinessProfile.objects.filter(org=org).update(post_count=F("post_count") + 1)
    audit("mobile.ad_post_published", actor_id=str(user.id), org_id=str(org.id),
          target_type="video_post", target_id=str(post.id), request=request)
    return {"post": services.post_dict(post, viewer=user)}, 201
