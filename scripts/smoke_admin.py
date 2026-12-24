#!/usr/bin/env python3
"""Administrator-panel smoke test: logs in as the platform admin session and
exercises every custom operator page (overview, reports, configuration,
security, health, AI, operators, devplatform, search) + model changelists."""
import http.cookiejar
import re
import sys
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:8011"
cj = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(f"{name} {detail}".strip())


def get(path, expect=200):
    try:
        with opener.open(BASE + path, timeout=20) as r:
            return r.status, r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")


# 1. fetch login page + csrf token
status, html = get("/django-admin/login/")
check("login page 200", status == 200, f"-> {status}")
m = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', html)
check("csrf token found", bool(m))

# 2. log in
data = urllib.parse.urlencode({
    "csrfmiddlewaretoken": m.group(1),
    "username": "admin@demo.io",
    "password": "AdminPass!2026",
    "next": "/django-admin/",
}).encode()
req = urllib.request.Request(BASE + "/django-admin/login/", data=data, method="POST")
req.add_header("Referer", BASE + "/django-admin/login/")
with opener.open(req, timeout=20) as r:
    body = r.read().decode(errors="replace")
    check("login redirects to index", "Site administration" in body or "Platform operations" in body)
    check("branding header", "AetherSchedule Platform Administration" in body)

# 3. custom operator pages
for path, marker in [
    ("/django-admin/ops/overview/", "Platform overview"),
    ("/django-admin/ops/reports/", "BI reports"),
    ("/django-admin/ops/configuration/", "Runtime configuration"),
    ("/django-admin/ops/security/", "Security operations"),
    ("/django-admin/ops/health/", "System health"),
    ("/django-admin/ops/ai/", "AI console"),
    ("/django-admin/ops/operators/", "Operators management"),
    ("/django-admin/ops/devplatform/", "Developer-platform moderation"),
    ("/django-admin/ops/search/?q=owner", "Global search"),
]:
    status, body = get(path)
    check(f"page {path}", status == 200 and marker in body, f"-> {status}")

# overview content sanity
status, body = get("/django-admin/ops/overview/")
check("overview shows KPI tiles", ("Active users" in body or "users_total" in body))

# health shows components
status, body = get("/django-admin/ops/health/")
check("health page lists postgres", "postgres" in body.lower())

# 4. model changelists render through the custom site
for path, marker in [
    ("/django-admin/accounts/user/", "Users"),
    ("/django-admin/orgs/organization/", "Organizations"),
    ("/django-admin/mobile/videopost/", "Video posts"),
    ("/django-admin/mobile/bookingcode/", "Booking codes"),
    ("/django-admin/platform/auditlog/", "Audit logs"),
    ("/django-admin/scheduling/booking/", "Bookings"),
]:
    status, body = get(path)
    check(f"changelist {path}", status == 200, f"-> {status}")

# 5. search shows the demo owner
status, body = get("/django-admin/ops/search/?q=owner")
check("search finds owner@demo.io", "owner@demo.io" in body)

print("=" * 70)
print(f"PASSED: {len(PASSED)}   FAILED: {len(FAILED)}")
for f in FAILED:
    print("  FAIL:", f)
print("=" * 70)
sys.exit(1 if FAILED else 0)
