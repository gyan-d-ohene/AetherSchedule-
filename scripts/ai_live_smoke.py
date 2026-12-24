"""Live AI smoke test — real local model, real DB, real tool loop."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "backend"))
sys.path.insert(0, os.path.join(ROOT, "shared"))

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from django.test import RequestFactory

from apps.accounts.models import User
from apps.aetherai import knowledge
from apps.aetherai.service import get_or_create_conversation, run_user_turn
from apps.orgs.models import Organization

rf = RequestFactory()

# ---- 0. health ---------------------------------------------------------------------
from core.local_ai import ai_health

h = ai_health()
print(f"[health] online={h['online']} model={h['model']} embed={h['embed_model']} "
      f"installed={h['models_installed']}")
assert h["online"], "local model offline"

# ---- 1. knowledge sync (real embeddings) -------------------------------------------
stats = knowledge.sync_all()
print(f"[knowledge] synced: {stats}")
n = knowledge.knowledge_rows() if hasattr(knowledge, "knowledge_rows") else None
from apps.aetherai.models import AiKnowledge

print(f"[knowledge] rows now: {AiKnowledge.objects.count()}")
assert AiKnowledge.objects.count() >= 8, "platform truth not indexed"

# ---- 2. seed a business so tools have something real to find ------------------------
user, _ = User.objects.get_or_create(email="ai-live@test.local",
                                     defaults=dict(full_name="Live Tester", is_active=True))
org, _ = Organization.objects.get_or_create(
    slug="glow-studio", defaults=dict(name="Glow Studio", plan="standard", status="active",
                                      owner=user))
from apps.mobile import services as mobile_services
from apps.mobile.models import BusinessProfile

profile = mobile_services.ensure_business_profile(org)
BusinessProfile.objects.filter(id=profile.id).update(
    category="beauty", city="Accra", tagline="Precision braids and skincare",
    about="Glow Studio is a boutique beauty salon specialising in braids, facials and nails.",
    tags=["braids", "facials", "accra"])
from apps.scheduling.models import EventType

et, _ = EventType.objects.get_or_create(
    org=org, slug="signature-facial",
    defaults=dict(name="Signature Facial", duration_minutes=45, price_cents=4000,
                  status="active", visibility="public", location_type="video"))
knowledge.sync_all()
print("[seed] business + service ready, knowledge re-synced")

# ---- 3. test user --------------------------------------------------------------------

# ---- 4. chat turn #1: memory + platform knowledge ------------------------------------
conv = get_or_create_conversation(user, None, surface="app")
out1 = run_user_turn(user, conv,
                     "Hi! I'm Kofi, I prefer morning appointments. What can you help me with?",
                     request=rf.get("/"))
print(f"\n[turn1] ({out1['latency_ms']}ms, model={out1['model']})\n{out1['reply'][:600]}")
print(f"[turn1] memory_used={len(out1['memory_used'])} knowledge_used={len(out1['knowledge_used'])}")

# ---- 5. chat turn #2: tool call — search businesses ----------------------------------
out2 = run_user_turn(user, conv, "Find me a beauty salon in Accra on AetherSchedule.",
                     request=rf.get("/"))
print(f"\n[turn2] tools={out2['tools']}\n[turn2] ({out2['latency_ms']}ms)\n{out2['reply'][:600]}")

# ---- 6. memory persistence check ------------------------------------------------------
from apps.aetherai.models import AiMemory

mems = list(AiMemory.objects.filter(user=user).exclude(kind="summary"))
print(f"\n[memories] {len(mems)} rows:")
for m in mems:
    print(f"  - [{m.kind}] {m.content[:80]}")
assert len(mems) >= 1, "no memories extracted"

# ---- 7. recall check ------------------------------------------------------------------
recalled = __import__("apps.aetherai.memory", fromlist=["recall"]).recall(
    user, "good time for my appointment?", conversation=conv)
print(f"[recall] top: {[m.content[:60] for m in recalled]}")

# ---- 8. BOOKING journey (intent router + engine) ---------------------------------------
out3 = run_user_turn(user, conv,
                     "Book the signature facial at Glow Studio tomorrow at 3pm for me.",
                     request=rf.get("/"))
print(f"\n[turn3-book] tools={[t['tool'] for t in out3['tools']]}\n[turn3-book] ({out3['latency_ms']}ms)\n{out3['reply'][:500]}")
from apps.aetherai.models import AiActionLog

book_logs = AiActionLog.objects.filter(tool="book_service", user=user)
print(f"[turn3-book] book_service action logs: {book_logs.count()}, "
      f"statuses: {[l.status for l in book_logs]}")
assert book_logs.filter(status="ok").exists(), "booking tool did not succeed"

# ---- 9. conversation metadata + APIs ----------------------------------------------------
from apps.aetherai.models import AiConversation

print(f"\n[history] conversations={AiConversation.objects.filter(user=user).count()} "
      f"messages={conv.messages.count()}")

print("\nALL LIVE AI SMOKE CHECKS PASSED")
