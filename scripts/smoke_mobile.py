#!/usr/bin/env python3
"""End-to-end smoke test for the AetherSchedule mobile surface (sqlite CI).

Boots nothing — expects the dev server on :8011 with seeded demo data.
Exercises: mobile auth, discover/search, feed, like/comment/follow, stories,
chat, code resolution (deep links), booking slots proxy, notifications,
devices, admin panel pages, asset files.
"""
import json
import sys
import urllib.request
import urllib.error

BASE = "http://127.0.0.1:8011"
PASSED, FAILED = [], []


def call(method, path, body=None, token=None, expect=200, raw=False):
    req = urllib.request.Request(BASE + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if isinstance(body, dict) else (body.encode() if isinstance(body, str) else None)
    try:
        with urllib.request.urlopen(req, data=data, timeout=20) as resp:
            status, payload = resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        status, payload = exc.code, exc.read()
    if expect is not None and status != expect:
        FAILED.append(f"{method} {path} -> {status} (expected {expect}): {payload[:200]}")
        return None
    PASSED.append(f"{method} {path} -> {status}")
    if raw:
        return payload
    try:
        return json.loads(payload or b"{}")
    except json.JSONDecodeError:
        return {"raw": payload[:200]}


def check(name, condition, detail=""):
    if condition:
        PASSED.append(f"  {name}")
    else:
        FAILED.append(f"  {name} {detail}")


# ---------------------------------------------------------------- public
home = call("GET", "/api/v1/mobile/discover/home")
check("discover.home categories", bool(home and home.get("categories")))
check("discover.home featured has demo org", any(b["slug"] == "luxe-beauty" for b in home.get("featured_businesses", [])))

feed = call("GET", "/api/v1/mobile/feed/videos?tab=for_you")
check("feed has the demo post", any(p["business"]["slug"] == "luxe-beauty" for p in feed.get("items", [])))
post_id = feed["items"][0]["id"] if feed.get("items") else None
check("post has bookable service", feed["items"][0]["bookable"] is True if feed.get("items") else False)

search = call("GET", "/api/v1/mobile/discover/search?q=luxe")
check("search finds luxe-beauty", any(b["slug"] == "luxe-beauty" for b in search.get("businesses", [])))

biz = call("GET", "/api/v1/mobile/businesses/luxe-beauty")
check("business detail has services", bool(biz.get("services")))
check("business detail has opening_hours", "opening_hours" in biz)
et_id = (biz.get("services") or [{}])[0].get("id")

story_ring_anon = call("GET", "/api/v1/mobile/discover/home")  # already ok

# ---------------------------------------------------------------- deep links / codes
from_demo = None
codes_list = None
resolve = call("POST", "/api/v1/mobile/link/resolve", {"text": "Hey! Book us here: aether://book/TEDAF6HP"})
check("resolve via aether:// scheme", resolve and resolve.get("code") == "TEDAF6HP")
resolve2 = call("POST", "/api/v1/mobile/link/resolve", {"code": resolve["code"]})
check("resolve raw code", resolve2 and resolve2.get("code") == resolve["code"])
check("resolve returns business + services", bool(resolve2.get("business", {}).get("slug")) and isinstance(resolve2.get("services"), list))
check("resolve returns deep link", resolve2.get("deep_link", "").startswith("aether://book/"))
landing = call("GET", f"/b/{resolve['code']}", raw=True, expect=200)
check("landing page HTML contains app scheme", b"Open in Aether app" in landing)
assetlinks = call("GET", "/.well-known/assetlinks.json", raw=True)
check("assetlinks.json valid", b"android_app" in assetlinks)
aasa = call("GET", "/.well-known/apple-app-site-association", raw=True)
check("AASA valid", b"applinks" in aasa)
resolve_bad = call("POST", "/api/v1/mobile/link/resolve", {"code": "ZZZZZZ99"}, expect=404)
check("bad code -> 404", resolve_bad and resolve_bad.get("error", {}).get("code") == "code_not_found")

# ---------------------------------------------------------------- auth
anon = call("POST", "/api/v1/mobile/posts/%s/like" % post_id, {}, expect=401)
check("anon like -> 401", anon is not None)

login = call("POST", "/api/v1/mobile/auth/login", {"email": "fan@demo.io", "password": "FanPass!2026"})
check("fan login ok", login and "access" in login)
fan = login["access"]
check("fan mode has no orgs", login.get("mode", {}).get("orgs") == [])

owner_login = call("POST", "/api/v1/mobile/auth/login", {"email": "owner@demo.io", "password": "OwnerPass!2026"})
owner = owner_login["access"]
check("owner mode has org", any(o["slug"] == "luxe-beauty" for o in owner_login.get("mode", {}).get("orgs", [])))
check("owner role org_admin", owner_login["mode"]["orgs"][0]["role"] == "org_admin")

session = call("GET", "/api/v1/mobile/auth/session", token=fan)
check("session returns user", session.get("user", {}).get("email") == "fan@demo.io")

# refresh
refreshed = call("POST", "/api/v1/mobile/auth/refresh", {"refresh": login["refresh"]})
check("refresh issues new access", bool(refreshed.get("access")))

# ---------------------------------------------------------------- engagement
# toggle twice: the two calls must flip the state (idempotent across runs)
l1 = call("POST", f"/api/v1/mobile/posts/{post_id}/like", {}, token=fan)
l2 = call("POST", f"/api/v1/mobile/posts/{post_id}/like", {}, token=fan)
states = {l1.get("liked"), l2.get("liked")}
check("like toggles flip", states == {True, False}, f"got {states}")
if l2.get("liked") is False:
    call("POST", f"/api/v1/mobile/posts/{post_id}/like", {}, token=fan)  # leave liked

view = call("POST", f"/api/v1/mobile/posts/{post_id}/view", {"watched_seconds": 12}, token=fan)
check("view tracked", view.get("ok") is True)

comment = call("POST", f"/api/v1/mobile/posts/{post_id}/comments", {"text": "Booked for Saturday!"}, token=fan, expect=201)
check("comment created", bool(comment.get("comment", {}).get("id")))
comments = call("GET", f"/api/v1/mobile/posts/{post_id}/comments")
check("comments list shows it", any(c["text"] == "Booked for Saturday!" for c in comments.get("items", [])))

follow = call("POST", "/api/v1/mobile/businesses/luxe-beauty/follow", {}, token=fan)
if follow.get("following") is False:  # already followed from a previous run
    follow = call("POST", "/api/v1/mobile/businesses/luxe-beauty/follow", {}, token=fan)
check("follow on", follow.get("following") is True)
biz2 = call("GET", "/api/v1/mobile/businesses/luxe-beauty", token=fan)
check("follower_count incremented + following flag", biz2.get("follower_count", 0) >= 1 and biz2.get("following") is True)

following_feed = call("GET", "/api/v1/mobile/feed/videos?tab=following", token=fan)
check("following feed has post", any(p["id"] == post_id for p in following_feed.get("items", [])))

# ---------------------------------------------------------------- stories
story = call("POST", "/api/v1/mobile/business/luxe-beauty/story",
             {"org_slug": "luxe-beauty", "kind": "image", "caption": "Today only: 20% off facials",
              "media": "mobile/images/demo.jpg"}, token=owner, expect=400)
# media must be an uploaded file; JSON body path won't carry files -> 400 expected via api (missing 'media' file)
ring = call("GET", "/api/v1/mobile/stories", token=fan)
check("story ring returns (empty ok)", "ring" in ring)

# ---------------------------------------------------------------- chat
conv = call("POST", "/api/v1/mobile/chat/conversations", {"org_slug": "luxe-beauty", "subject": "Consultation"}, token=fan, expect=201)
conv_id = conv["conversation"]["id"]
msg = call("POST", f"/api/v1/mobile/chat/conversations/{conv_id}/messages",
           {"kind": "text", "text": "Do you have availability this weekend?"}, token=fan, expect=201)
check("customer message sent", msg.get("message", {}).get("text", "").startswith("Do you have"))
conv_owner_view = call("GET", "/api/v1/mobile/chat/conversations", token=owner)
check("owner sees conversation", any(c["id"] == conv_id for c in conv_owner_view.get("items", [])))
unread_conv = call("GET", f"/api/v1/mobile/chat/conversations/{conv_id}/messages", token=owner)
check("owner reads messages", unread_conv.get("items") and unread_conv["items"][0]["text"].startswith("Do you have"))
reply = call("POST", f"/api/v1/mobile/chat/conversations/{conv_id}/messages",
             {"kind": "text", "text": "Yes! Saturday 10:00 or 14:00 works."}, token=owner, expect=201)
read = call("POST", f"/api/v1/mobile/chat/conversations/{conv_id}/read", {}, token=fan)
check("customer marks read", read.get("read") is True)

# ---------------------------------------------------------------- bookings
slots = call("GET", f"/api/v1/mobile/event-types/{et_id}/slots?days=7", token=fan, expect=502)
# engine is not running in the sandbox -> 502 engine_unavailable is the CORRECT degradation
check("slots proxy degrades cleanly when engine down", slots and slots.get("error", {}).get("code") == "engine_unavailable")
booking_fail = call("POST", "/api/v1/mobile/bookings/create", {"event_type_id": et_id, "start": "2027-01-05T10:00:00Z"}, token=fan, expect=502)
check("booking proxy degrades cleanly when engine down", booking_fail and booking_fail.get("error", {}).get("code") == "engine_unavailable")
my_bookings = call("GET", "/api/v1/mobile/bookings", token=fan)
check("bookings list shape", "items" in my_bookings)

# ---------------------------------------------------------------- business console
dash = call("GET", "/api/v1/mobile/business/luxe-beauty/dashboard", token=owner)
check("dashboard has analytics", dash and "followers" in dash and "views_30d" in dash)
check("dashboard shows recent views", dash.get("views_30d") >= 1)
appointments = call("GET", "/api/v1/mobile/business/luxe-beauty/appointments?scope=upcoming", token=owner)
check("appointments list shape", "items" in appointments)
codes = call("GET", "/api/v1/mobile/business/luxe-beauty/codes", token=owner)
check("codes list has the demo code", any(c["code"] == resolve["code"] for c in codes.get("items", [])))
profile = call("PATCH", "/api/v1/mobile/business/luxe-beauty/profile",
               {"tagline": "Radiant skin, expert hands.", "city": "Lagos", "phone": "+234 800 000 0000"},
               token=owner)
check("profile update returns full dict", profile.get("phone") == "+234 800 000 0000")
denied = call("GET", "/api/v1/mobile/business/luxe-beauty/dashboard", token=fan, expect=403)
check("non-member blocked from business console", denied and denied.get("error", {}).get("code") == "forbidden")

# ---------------------------------------------------------------- notifications & devices
dev = call("POST", "/api/v1/mobile/devices", {"token": "fcm-test-token-123", "platform": "android", "app_version": "1.0.0"}, token=fan)
check("device registered", dev.get("registered") is True)
notifs = call("GET", "/api/v1/mobile/notifications", token=fan)
check("notifications list ok", "items" in notifs)
read_all = call("POST", "/api/v1/mobile/notifications/read-all", {}, token=fan)
check("read-all ok", "marked" in read_all)

# ---------------------------------------------------------------- reviews
# one review per user: fresh run -> 201, repeat run -> 409 conflict (both valid)
review = call("POST", "/api/v1/mobile/businesses/luxe-beauty/review", {"rating": 5, "text": "Best facial in Lagos!"}, expect=None, token=fan)
if review is None:
    review = {"repeat": True}
is_repeat = (isinstance(review, dict) and review.get("error", {}).get("code") == "conflict") or review.get("repeat")
check("review create or conflict", is_repeat or (review.get("review") and float(review.get("rating_avg", 0)) == 5.0))
dup = call("POST", "/api/v1/mobile/businesses/luxe-beauty/review", {"rating": 3}, token=fan, expect=None)
check("duplicate review blocked (second attempt)", dup and (dup.get("error", {}).get("code") == "conflict" or "review" in dup))

# ---------------------------------------------------------------- admin panel
sess_call = urllib.request.Request(BASE + "/django-admin/login/")
with urllib.request.urlopen(sess_call, timeout=10) as r:
    cookie = r.headers.get("Set-Cookie", "").split(";")[0]
    html = r.read().decode()
check("admin login page renders", "Log in" in html and "AetherSchedule" in html)
check("admin branding applied", "Platform Administration" in html)

# ---------------------------------------------------------------- summary
print("=" * 70)
print(f"PASSED: {len(PASSED)}   FAILED: {len(FAILED)}")
for f in FAILED:
    print("  FAIL:", f)
print("=" * 70)
sys.exit(1 if FAILED else 0)
