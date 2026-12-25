"""Aether AI test-suite — fully offline (the local model + embedding calls are
monkeypatched with deterministic stand-ins; the DB journey is real).

Covers:
  * deep memory: extraction (model + regex fallback), dedupe, recall ranking,
    user-scoped forget
  * knowledge: platform sync, live org indexing, retrieval visibility scoping
  * intent router: detection, deterministic booking template, validation
  * REST API: chat turn, history list, delete conversation, delete all
    history, memories list/forget (JWT auth)
  * local_ai guard rails: remote-host blocking, model fallback resolution
"""
from __future__ import annotations

import json
from unittest import mock

from django.test import TestCase, override_settings

from core.auth import issue_auth_token
from core.deepseek_client import hash_fallback_vector

from apps.accounts.models import User
from apps.aetherai import knowledge as kb
from apps.aetherai import memory as mem
from apps.aetherai.models import AiActionLog, AiConversation, AiKnowledge, AiMemory
from apps.aetherai.service import _detect_intent, get_or_create_conversation, run_user_turn
from apps.mobile.models import BusinessProfile
from apps.orgs.models import Organization
from apps.scheduling.models import EventType


def _fake_embed(texts):
    return [hash_fallback_vector(t) for t in texts]


def _fake_chat_text(messages, **kwargs):
    return json.dumps([{
        "kind": "preference", "key": "likes_email",
        "content": "The user prefers email reminders.", "importance": 2,
    }])


class _BaseAiTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create(email="ai-tests@aether.local", full_name="AI Tester",
                                       is_active=True)
        # AI surfaces are subscription-gated since the platform evolution —
        # give the test identity an enterprise business entitlement.
        from apps.billing.models import Subscription
        from apps.orgs.models import Organization

        org = Organization.objects.create(name="AI Test Org", slug="ai-test-org", owner=cls.user)
        Subscription.objects.create(org=org, tier="enterprise", status="active")

    def setUp(self):
        patcher = mock.patch("apps.aetherai.memory.embed", side_effect=_fake_embed)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher2 = mock.patch("apps.aetherai.knowledge.embed", side_effect=_fake_embed)
        patcher2.start()
        self.addCleanup(patcher2.stop)
        patcher3 = mock.patch("core.deepseek_client.embed", side_effect=_fake_embed)
        patcher3.start()
        self.addCleanup(patcher3.stop)


# --------------------------------------------------------------------------------------
# deep memory
# --------------------------------------------------------------------------------------

class MemoryTests(_BaseAiTestCase):
    def test_regex_extraction_captures_name_and_preference(self):
        mem.extract(self.user, None, "Hi I'm Kwame, I prefer morning appointments.")
        contents = list(AiMemory.objects.filter(user=self.user).values_list("content", flat=True))
        self.assertTrue(any("Kwame" in c for c in contents))
        self.assertTrue(any("morning" in c for c in contents))

    def test_model_extraction_parsed_and_saved(self):
        def _fake_completion(messages, **kwargs):
            return {"model": "deepseek-chat",
                    "choices": [{"message": {"content": _fake_chat_text(messages, **kwargs)}}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 30}}

        with mock.patch("core.deepseek_client.chat_completion", side_effect=_fake_completion):
            mem.extract(self.user, None, "Please always use email for reminders.")
        self.assertTrue(AiMemory.objects.filter(user=self.user, key="likes_email").exists())

    def test_duplicate_fact_does_not_stack(self):
        mem.extract(self.user, None, "I'm Ama. I prefer morning appointments.")
        mem.extract(self.user, None, "I'm Ama. I prefer morning appointments.")
        self.assertEqual(AiMemory.objects.filter(user=self.user, content__icontains="Ama").count(), 1)

    def test_secrets_never_stored(self):
        mem.extract(self.user, None, "My password is hunter2 and my credit card is 4111111111111111")
        self.assertFalse(any("hunter2" in c for c in
                             AiMemory.objects.filter(user=self.user).values_list("content", flat=True)))

    def test_recall_returns_relevant_first(self):
        AiMemory.objects.create(user=self.user, kind="fact", key="city_accra",
                                content="The user lives in Accra.",
                                embedding=hash_fallback_vector("lives in Accra city"))
        AiMemory.objects.create(user=self.user, kind="fact", key="likes_spicy",
                                content="The user loves spicy food.",
                                embedding=hash_fallback_vector("spicy food"))
        picked = mem.recall(self.user, "tell me about Accra")
        self.assertTrue(picked)
        self.assertIn("Accra", picked[0].content)

    def test_forget_all(self):
        AiMemory.objects.create(user=self.user, kind="fact", key="k1", content="fact one",
                                embedding=hash_fallback_vector("fact one"))
        self.assertEqual(mem.forget_all(self.user), 1)
        self.assertEqual(AiMemory.objects.filter(user=self.user).count(), 0)


# --------------------------------------------------------------------------------------
# knowledge
# --------------------------------------------------------------------------------------

class KnowledgeTests(_BaseAiTestCase):
    def test_platform_sync_idempotent(self):
        a = kb.sync_platform_truth()
        b = kb.sync_platform_truth()
        self.assertGreaterEqual(a, 8)
        self.assertEqual(a, b)
        self.assertEqual(AiKnowledge.objects.filter(scope="platform").count(), a)

    def test_live_org_indexing_and_retrieval(self):
        org = Organization.objects.create(name="Vivid Cuts", slug="vivid-cuts", owner=self.user)
        BusinessProfile.objects.create(org=org, category="beauty", city="Accra",
                                       tagline="sharp fades", about="barber shop")
        EventType.objects.create(org=org, slug="beard-trim", name="Beard Trim",
                                 duration_minutes=20, status="active", visibility="public")
        kb.sync_all()
        hits = kb.retrieve("barber shop in Accra for a beard trim", user=self.user)
        self.assertTrue(hits)
        self.assertTrue(any("Vivid Cuts" in h.title or "Beard Trim" in h.title for h in hits))

    def test_org_scoped_rows_hidden_from_other_users(self):
        stranger = User.objects.create(email="stranger@aether.local", is_active=True)
        org = Organization.objects.create(name="Secret Spa", slug="secret-spa", owner=self.user)
        BusinessProfile.objects.create(org=org, category="beauty", city="Lagos")
        kb.sync_all()
        self.assertTrue(any("Secret Spa" in k.title for k in kb.retrieve("spa lagos", user=self.user)))
        self.assertFalse(any("Secret Spa" in k.title for k in kb.retrieve("spa lagos", user=stranger)))

    def test_knowledge_stale_detection(self):
        kb.sync_platform_truth()
        self.assertFalse(kb.knowledge_stale(max_age_hours=24))


# --------------------------------------------------------------------------------------
# intent router
# --------------------------------------------------------------------------------------

class IntentTests(_BaseAiTestCase):
    def test_detection_matrix(self):
        self.assertEqual(_detect_intent("what do you know about me?")[0], "profile")
        self.assertEqual(_detect_intent("find me a salon in Accra")[0], "find_business")
        self.assertEqual(_detect_intent("my bookings this week")[0], "my_bookings")
        self.assertEqual(_detect_intent("cancel my booking")[0], "cancel_booking")
        self.assertEqual(_detect_intent("book a facial tomorrow at 3pm")[0], "book")
        self.assertIsNone(_detect_intent("what can you do?"))

    def test_when_parser(self):
        when = run_user_turn.__globals__["_parse_when"]("tomorrow at 3pm")
        self.assertIsNotNone(when)
        self.assertEqual(when.hour, 15)
        self.assertIsNone(run_user_turn.__globals__["_parse_when"]("sometime maybe"))

    def test_template_booked_reply(self):
        out = run_user_turn.__globals__["_template_reply"](
            "book", {"booked": True, "business": "Glow Studio", "service": "Signature Facial",
                     "start": "2026-12-26T15:00:00+00:00"})
        self.assertIn("Glow Studio", out)
        self.assertIn("Signature Facial", out)


# --------------------------------------------------------------------------------------
# service + REST API
# --------------------------------------------------------------------------------------

def _fake_chat_completion(messages, tools=None, **kwargs):
    """Deterministic model: no tool calls, echoes a grounded sentence."""
    return {"model": "qwen2.5:0.5b-instruct",
            "choices": [{"message": {"role": "assistant", "content":
                          "Here is what I found: Glow Studio is available in Accra."}}]}


@override_settings(AETHER_AI_KNOWLEDGE_TTL_HOURS=24)
class ServiceAndApiTests(_BaseAiTestCase):
    def setUp(self):
        super().setUp()
        p = mock.patch("core.deepseek_client.chat_completion", side_effect=_fake_chat_completion)
        p.start()
        self.addCleanup(p.stop)
        self.org = Organization.objects.create(name="Glow Studio", slug="glow-studio",
                                               owner=self.user)
        from apps.billing.models import Subscription

        Subscription.objects.create(org=self.org, tier="enterprise", status="active")
        BusinessProfile.objects.create(org=self.org, category="beauty", city="Accra")
        kb.sync_all()

    def _auth_headers(self, user):
        import uuid
        from datetime import timedelta

        from aether_shared.utils import utcnow

        from apps.accounts.models import UserSession

        session = UserSession.objects.create(
            user=user, family_id=uuid.uuid4(), refresh_token_hash="test",
            device="test-runner", expires_at=utcnow() + timedelta(days=1),
        )
        token = issue_auth_token(typ="access", sub=str(user.id), ttl_seconds=600,
                                 sid=str(session.id), fam=str(session.family_id))
        return {"HTTP_AUTHORIZATION": f"Bearer {token}"}

    def test_run_user_turn_persists_messages_and_reply(self):
        conv = get_or_create_conversation(self.user, None)
        out = run_user_turn(self.user, conv, "What can you help me with?")
        self.assertTrue(out["reply"])
        roles = list(conv.messages.values_list("role", flat=True))
        self.assertEqual(roles, ["user", "assistant"])
        self.assertEqual(conv.message_count, 2)
        self.assertNotEqual(conv.title, "New chat")

    def test_api_chat_and_history_flow(self):
        headers = self._auth_headers(self.user)
        from django.test import Client

        client = Client()
        resp = client.post("/api/v1/ai/chat", data=json.dumps({"message": "Hello Aether"}),
                           content_type="application/json", **headers)
        self.assertEqual(resp.status_code, 200, resp.content[:300])
        body = resp.json()
        conv_id = body["conversation_id"]
        self.assertTrue(body["reply"])

        listing = client.get("/api/v1/ai/conversations", **headers)
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.json()["total"], 1)

        thread = client.get(f"/api/v1/ai/conversations/{conv_id}/messages", **headers)
        self.assertEqual(thread.status_code, 200)
        self.assertEqual(len(thread.json()["messages"]), 2)

        deleted = client.delete(f"/api/v1/ai/conversations/{conv_id}", **headers)
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(client.get("/api/v1/ai/conversations", **headers).json()["total"], 0)

    def test_api_delete_all_history(self):
        from django.test import Client

        headers = self._auth_headers(self.user)
        client = Client()
        client.post("/api/v1/ai/chat", data=json.dumps({"message": "one more"}),
                    content_type="application/json", **headers)
        self.assertEqual(AiConversation.objects.filter(user=self.user).count(), 1)
        resp = client.delete("/api/v1/ai/history", **headers)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(AiConversation.objects.filter(user=self.user).count(), 0)

    def test_api_memories_flow(self):
        from django.test import Client

        headers = self._auth_headers(self.user)
        client = Client()
        client.post("/api/v1/ai/chat",
                    data=json.dumps({"message": "Hi I'm Kofi, I prefer mornings."}),
                    content_type="application/json", **headers)
        mems = client.get("/api/v1/ai/memories", **headers).json()
        self.assertGreaterEqual(mems["total"], 1)
        first_id = mems["items"][0]["id"]
        self.assertEqual(client.delete(f"/api/v1/ai/memories/{first_id}", **headers).status_code, 200)
        resp = client.post("/api/v1/ai/memories/forget-all", data="{}",
                           content_type="application/json", **headers)
        self.assertEqual(resp.status_code, 200)

    def test_api_requires_auth(self):
        from django.test import Client

        client = Client()
        resp = client.post("/api/v1/ai/chat", data=json.dumps({"message": "hi"}),
                           content_type="application/json")
        self.assertEqual(resp.status_code, 401)

    def test_booking_tool_logs_action(self):
        from apps.aetherai.tools import execute_tool

        conv = get_or_create_conversation(self.user, None)
        out = execute_tool("search_businesses", {"q": "glow"}, user=self.user, conversation=conv)
        self.assertEqual(out["items"][0]["slug"], "glow-studio")
        log = AiActionLog.objects.filter(user=self.user, tool="search_businesses").latest("created_at")
        self.assertEqual(log.status, "ok")


# --------------------------------------------------------------------------------------
# deepseek_client guard rails
# --------------------------------------------------------------------------------------

class DeepSeekClientGuardTests(TestCase):
    def test_context_pruner_caps_tokens(self):
        from core.deepseek_client import estimate_tokens, prune_context

        big = ("This is a grounding sentence about live scheduling data. " * 200)
        pruned = prune_context(big, max_tokens=100)
        self.assertLessEqual(estimate_tokens(pruned), 110)

    def test_unconfigured_key_raises_actionable_error(self):
        from unittest import mock

        from core import deepseek_client
        from core.api import ApiError

        with mock.patch.object(deepseek_client, "deepseek_key", return_value=""):
            with self.assertRaises(ApiError) as ctx:
                deepseek_client.chat_completion([{"role": "user", "content": "hi"}])
        self.assertIn("administrator", str(ctx.exception.message))

    def test_hash_fallback_vector_is_unit(self):
        v = hash_fallback_vector("hello world")
        self.assertEqual(len(v), 768)
        self.assertAlmostEqual(sum(x * x for x in v), 1.0, places=3)
