"""Customer Close test-suite — fully offline (the local model and all OSS
services are mocked with deterministic stand-ins; the DB journey is real).

Covers:
  * psych engine: VADER/TextBlob snapshot, fallback lexicon, intent taxonomy,
    AI-refine degradation, lead stage transition to `profiled`
  * Cialdini planner: intent/trust/urgency decision tree + ethics guardrails
  * drafting: AI path (mocked), template fallback path, honesty review
    stripping unevidenced scarcity claims, vault quote integration
  * vault_access: schema bootstrap, encrypted price/commission round-trip,
    floor clamping, audit trail, VaultUnavailable degradation
  * voice engine: fallback tone synthesis produces a valid WAV artifact;
    engine chain degradation
  * operator SDK: disabled-by-default, sandbox action allowlist/clamps/budget,
    kill switch, observation persistence with mocked vision
  * orchestrator: LangGraph/fallback full cycle with node-level degradation
    (research failure does NOT stop psych/draft — the modularity contract)
  * REST API: staff-only gating, lead CRUD, orchestrate, voice, simulate,
    operator endpoints
  * tool registry: cc_* tools registered + dispatch
"""
from __future__ import annotations

import json
import os
import wave
from unittest import mock

from django.test import Client, TestCase, override_settings

from core.auth import issue_auth_token
from core.local_ai import execute_tool, registry_snapshot

from apps.accounts.models import User
from apps.customer_close.models import (CC_Deal, CC_Lead, CC_Message, CC_OperatorAction,
                                        CC_OperatorSession, CC_PipelineRun, CC_PsychMetrics,
                                        CC_VoiceMessage, CC_VoiceProfile)
from apps.customer_close.services import drafting, persuasion, psych_profile, vault_access
from apps.customer_close.services.operator_sdk import (OperatorError, OperatorSession,
                                                       set_kill_switch)
from apps.customer_close.services.orchestrator import orchestrate_lead
from apps.customer_close.services.persuasion import plan_persuasion
from apps.customer_close.services.psych_profile import analyze_text, profile_lead
from apps.customer_close.services.voice_engine import create_profile, synthesize


def _make_lead(**kw) -> CC_Lead:
    return CC_Lead.objects.create(
        company=kw.get("company", "Bright Smile Dental"),
        domain=kw.get("domain", "brightsmiledental.com"),
        contact_name=kw.get("contact_name", "Dana"),
        contact_email=kw.get("contact_email", "dana@brightsmiledental.com"),
        research_notes=kw.get("research_notes", "multi-location dental clinic"),
    )


class _BaseCcTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create(email="cc-admin@aether.local",
                                        full_name="CC Admin", is_active=True,
                                        is_platform_admin=True, is_staff=True)
        cls.plain = User.objects.create(email="cc-plain@aether.local",
                                        full_name="Plain User", is_active=True)

    def _auth(self, user):
        import uuid
        from datetime import timedelta

        from aether_shared.utils import utcnow as _utcnow

        from apps.accounts.models import UserSession

        session = UserSession.objects.create(
            user=user, family_id=uuid.uuid4(), refresh_token_hash=uuid.uuid4().hex,
            device="test-runner", expires_at=_utcnow() + timedelta(days=1),
        )
        token = issue_auth_token(typ="access", sub=str(user.id), ttl_seconds=600,
                                 sid=str(session.id), fam=str(session.family_id))
        return {"HTTP_AUTHORIZATION": f"Bearer {token}"}


# --------------------------------------------------------------------------- psych

class PsychTests(_BaseCcTestCase):
    def test_analyze_text_positive_pricing_intent(self):
        out = analyze_text("This looks great! Can you send pricing and a quote today?")
        self.assertIn("pricing", out["intents"])
        self.assertGreater(out["compound"], -0.2)
        self.assertIn("engine", out)

    def test_intent_taxonomy_coverage(self):
        urg = analyze_text("We are out of time, this is urgent, need it asap")
        self.assertIn("urgency", urg["intents"])
        comp = analyze_text("We are currently using CompetitorX, how do you compare vs them")
        self.assertTrue({"competitor"} & set(comp["intents"]))
        buy = analyze_text("We are ready to sign the contract and move forward")
        self.assertIn("buying_signal", buy["intents"])

    def test_profile_lead_creates_snapshot_and_stage(self):
        lead = _make_lead()
        metrics = profile_lead(lead, extra_text="What is the price? We want to start next month.")
        lead.refresh_from_db()
        self.assertEqual(metrics.lead, lead)
        self.assertGreater(metrics.texts_analyzed, 0)
        self.assertEqual(lead.stage, "profiled")
        self.assertTrue(lead.psych_state.get("primary_intent"))
        plan = metrics.persuasion_plan
        self.assertIn(plan.get("primary"), persuasion.PRINCIPLES)

    def test_fallback_lexicon_works_without_vader(self):
        with mock.patch.object(psych_profile, "_VADER", None), \
             mock.patch.object(psych_profile, "TextBlob", None):
            out = analyze_text("This is great, thank you!")
            self.assertIn("fallback-lexicon", out["engine"])
            self.assertGreater(out["compound"], 0)

    def test_ai_refine_failure_degrades_silently(self):
        with mock.patch("core.local_ai.chat_text", side_effect=Exception("AI down")):
            metrics = profile_lead(_make_lead(), extra_text="hello there")
        self.assertTrue(metrics.lead_id)  # no exception surfaced


# --------------------------------------------------------------------------- persuasion

class PersuasionTests(_BaseCcTestCase):
    def _metrics(self, **kw):
        lead = _make_lead()
        return CC_PsychMetrics.objects.create(
            lead=lead, primary_intent=kw.get("intent", "pricing"),
            trust_index=kw.get("trust", 60), urgency_index=kw.get("urgency", 10),
            price_sensitivity=kw.get("price", 50))

    def test_pricing_intent_reciprocity_first(self):
        plan = plan_persuasion(self._metrics())
        self.assertEqual(plan["primary"], "reciprocity")

    def test_hot_buyer_gets_honest_scarcity(self):
        plan = plan_persuasion(self._metrics(intent="buying_signal", urgency=60, price=30))
        self.assertEqual(plan["primary"], "scarcity")
        self.assertTrue(any(t["evidence_required"] for t in plan["tactics"]))

    def test_low_trust_gets_authority(self):
        plan = plan_persuasion(self._metrics(intent="information", trust=20))
        self.assertEqual(plan["primary"], "authority")

    def test_ethics_guard_rejects_unevidenced_scarcity(self):
        self.assertFalse(persuasion.assert_claim("Only 2 spots left, act now!", evidence=None))
        self.assertTrue(persuasion.assert_claim("Only 2 onboarding slots left this month",
                                                evidence="capacity report: 2 slots"))


# --------------------------------------------------------------------------- vault

@override_settings()
class VaultTests(_BaseCcTestCase):
    def test_quote_and_floor_clamp(self):
        vault_access.ensure_schema()
        vault_access.set_price("pro-50", 100.00, name="Pro", currency="USD",
                               discount_tiers={"10": 10.0}, actor_id="tester")
        vault_access.set_floor("pro-50", 950.00, max_discount_pct=5, actor_id="tester")
        quote = vault_access.quote_price("pro-50", 10, actor_id="tester")
        # gross 1000, tier discount 10% -> 900, but floor 950 wins
        self.assertEqual(quote["total"], 950.0)
        self.assertTrue(quote["floor_applied"])
        # the floor DEFINITION never escapes (only the clamped quote + flag)
        self.assertNotIn("floor_price", json.dumps(quote))
        self.assertNotIn("max_discount", json.dumps(quote))

    def test_encrypted_at_rest(self):
        from apps.customer_close.models_vault import VaultPriceBook

        vault_access.ensure_schema()
        vault_access.set_price("secret-sku", 1234.55, actor_id="tester")
        row = VaultPriceBook.objects.get(sku="secret-sku")
        self.assertIsNotNone(row.price_enc)
        self.assertNotIn(b"1234.55", bytes(row.price_enc))

    def test_commission_round_trip(self):
        vault_access.ensure_schema()
        vault_access.set_commission(str(self.admin.id), 8.0, tiers={"50000": 12.0},
                                    actor_id="tester")
        small = vault_access.commission_for(str(self.admin.id), 10000, actor_id="tester")
        big = vault_access.commission_for(str(self.admin.id), 80000, actor_id="tester")
        self.assertEqual(small["rate_pct"], 8.0)
        self.assertEqual(big["rate_pct"], 12.0)
        self.assertEqual(big["amount"], 9600.0)

    def test_missing_sku_raises_vault_unavailable(self):
        vault_access.ensure_schema()
        with self.assertRaises(vault_access.VaultUnavailable):
            vault_access.quote_price("nope", 1)

    def test_every_access_is_audited(self):
        from apps.customer_close.models_vault import VaultAudit

        vault_access.ensure_schema()
        before = VaultAudit.objects.count()
        vault_access.set_price("audited", 10, actor_id="tester")
        try:
            vault_access.quote_price("ghost-sku", 1, actor_id="tester")
        except vault_access.VaultUnavailable:
            pass
        after = VaultAudit.objects.count()
        self.assertGreaterEqual(after - before, 2)  # set_price + failed quote
        self.assertTrue(VaultAudit.objects.filter(action="quote_price", ok=False).exists())
        self.assertTrue(VaultAudit.objects.filter(action="set_price", ok=True).exists())

    def test_voice_biometrics_round_trip(self):
        vault_access.ensure_schema()
        vec = [0.01 * i for i in range(32)]
        out = vault_access.store_voice_biometrics("profile-x", vec, engine="xtts",
                                                  actor_id="tester")
        self.assertTrue(out["stored"])
        got = vault_access.get_voice_biometrics("profile-x", actor_id="tester")
        self.assertEqual(len(got), 32)
        self.assertAlmostEqual(got[7], 0.07, places=3)


# --------------------------------------------------------------------------- voice

class VoiceTests(_BaseCcTestCase):
    def test_fallback_synthesis_produces_valid_wav(self):
        profile = create_profile("Gyan's Voice")
        msg = CC_VoiceMessage.objects.create(profile=profile, text="Hello, this is a test.")
        with mock.patch("apps.customer_close.services.voice_engine._synth_xtts",
                        return_value=None), \
             mock.patch("apps.customer_close.services.voice_engine._synth_espeak",
                        return_value=None):  # deterministic tone path on any host
            result = synthesize(msg)
        self.assertEqual(result.status, "done")
        self.assertEqual(result.engine_used, "tone")
        self.assertTrue(os.path.exists(result.file_path))
        with wave.open(result.file_path, "rb") as wf:
            self.assertGreater(wf.getnframes(), 0)
        self.assertGreater(result.duration_seconds, 0.0)
        os.unlink(result.file_path)

    def test_xtts_missing_degrades_not_crashes(self):
        profile = create_profile("Ops Voice", language="en")
        msg = CC_VoiceMessage.objects.create(profile=profile, text="degraded path")
        with mock.patch("apps.customer_close.services.voice_engine._synth_xtts",
                        return_value=None) as xtts:
            result = synthesize(msg)
        xtts.assert_called_once()
        self.assertEqual(result.status, "done")
        self.assertIn(result.engine_used, ("espeak", "tone"))
        os.unlink(result.file_path)

    def test_synthesize_unknown_profile_404(self):
        from core.api import ApiError

        with self.assertRaises(ApiError):
            from apps.customer_close.services.voice_engine import synthesize_text

            synthesize_text("No Such Voice", "hi")


# --------------------------------------------------------------------------- drafting

class DraftingTests(_BaseCcTestCase):
    def test_template_draft_when_ai_offline(self):
        lead = _make_lead()
        result = drafting.draft_message(lead, save=False)
        self.assertTrue(result["subject"])
        self.assertTrue(result["body"])
        self.assertEqual(result["model"], "template-fallback")
        self.assertNotIn("today only", result["body"].lower())

    def test_ai_draft_path_with_mocked_model(self):
        fake = json.dumps({"subject": "Pricing for Bright Smile",
                           "body": "Hi Dana,\n\nHere is the quote you asked for.\n\nBest,\nSales",
                           "rationale": "price intent -> reciprocity"})
        lead = _make_lead()
        with mock.patch("core.local_ai.chat_text", return_value=fake), \
             mock.patch("core.local_ai.resolve_model", return_value="qwen2.5:7b-instruct"):
            result = drafting.draft_message(lead, save=False)
        self.assertEqual(result["model"], "qwen2.5:7b-instruct")
        self.assertIn("Dana", result["body"])

    def test_honesty_review_strips_unevidenced_scarcity(self):
        fake = json.dumps({"subject": "Hurry",
                           "body": "Hi!\n\nThis offer ends tomorrow, only 3 spots left!\n\nAct now.",
                           "rationale": "x"})
        lead = _make_lead()
        with mock.patch("core.local_ai.chat_text", return_value=fake), \
             mock.patch("core.local_ai.resolve_model", return_value="m"):
            result = drafting.draft_message(lead, save=False)
        lowered = result["body"].lower()
        self.assertNotIn("only 3 spots", lowered)

    def test_vault_quote_flows_into_template_draft(self):
        vault_access.ensure_schema()
        vault_access.set_price("pro-50", 200.0, actor_id="t")
        lead = _make_lead()
        result = drafting.draft_message(lead, sku="pro-50", qty=2, save=False)
        self.assertIn("400", result["body"])  # 200 x 2 visible, floor not exposed


# --------------------------------------------------------------------------- operator SDK

@override_settings(CC_OPERATOR_ENABLED=True, CC_OPERATOR_BOUNDS="800x600",
                   CC_OPERATOR_MAX_ACTIONS=3)
class OperatorSdkTests(_BaseCcTestCase):
    def setUp(self):
        super().setUp()
        # The sandbox/CI host has no X display: stub pyautogui so the safety
        # logic (allowlist, clamps, budgets, kill switch) is exercised, not
        # the GUI toolkit itself.
        import sys
        import types

        try:
            import pyautogui  # noqa: F401
        except Exception:  # noqa: BLE001
            self._pyautogui_stub = types.ModuleType("pyautogui")
            self._pyautogui_stub.moveTo = mock.MagicMock()
            self._pyautogui_stub.click = mock.MagicMock()
            self._pyautogui_stub.typewrite = mock.MagicMock()
            self._pyautogui_stub.hotkey = mock.MagicMock()
            self._pyautogui_stub.scroll = mock.MagicMock()
            self._pyautogui_stub.screenshot = mock.MagicMock(
                return_value=mock.MagicMock(**{"size": (1280, 800),
                                               "crop.return_value.save": lambda p: None}))
            sys.modules["pyautogui"] = self._pyautogui_stub
            self.addCleanup(lambda: sys.modules.pop("pyautogui", None))
    def test_disabled_by_default_refuses(self):
        with override_settings(CC_OPERATOR_ENABLED=False):
            with self.assertRaises(OperatorError):
                OperatorSession.start("open partner portal")

    def test_action_allowlist_and_audit(self):
        session = OperatorSession.start("demo", operator=self.admin)
        with mock.patch("pyautogui.moveTo") as mv:
            result = session.execute("move", {"x": 10, "y": 20})
        self.assertTrue(result["ok"])
        mv.assert_called_once_with(10, 20)
        with self.assertRaises(OperatorError):
            session.execute("rm_rf_slash", {})
        self.assertEqual(CC_OperatorAction.objects.filter(session=session.session).count(), 2)
        session.close()
        self.assertEqual(session.session.status, "closed")

    def test_coordinate_clamping(self):
        session = OperatorSession.start("demo")
        with mock.patch("pyautogui.moveTo") as mv:
            session.execute("move", {"x": 99999, "y": -5})
        mv.assert_called_once_with(799, 0)
        session.close()

    def test_budget_exhaustion_closes_session(self):
        session = OperatorSession.start("demo")
        with mock.patch("pyautogui.moveTo"):
            session.execute("move", {"x": 1, "y": 1})
            session.execute("move", {"x": 2, "y": 2})
            session.execute("move", {"x": 3, "y": 3})
            with self.assertRaises(OperatorError):
                session.execute("move", {"x": 4, "y": 4})
        session.session.refresh_from_db()
        self.assertEqual(session.session.status, "closed")

    def test_kill_switch_stops_everything(self):
        session = OperatorSession.start("demo")
        set_kill_switch(True)
        try:
            with mock.patch("pyautogui.moveTo"):
                with self.assertRaises(OperatorError):
                    session.execute("move", {"x": 1, "y": 1})
            session.session.refresh_from_db()
            self.assertEqual(session.session.status, "killed")
            with self.assertRaises(OperatorError):
                OperatorSession.start("another")
        finally:
            set_kill_switch(False)

    def test_observe_persists_vision_output(self):
        session = OperatorSession.start("demo")
        with mock.patch.object(session, "screenshot", return_value="/tmp/shot.png"), \
             mock.patch("os.path.exists", return_value=True), \
             mock.patch("core.local_ai.vision_completion",
                        return_value={"description": "login screen",
                                      "next_action": {"action": "type",
                                                      "args": {"text": "user"}},
                                      "goal_progress": "partial"}):
            obs = session.observe()
        self.assertEqual(obs["description"], "login screen")
        session.session.refresh_from_db()
        self.assertEqual(len(session.session.observations), 1)
        session.close()

    def test_host_display_refused(self):
        with mock.patch.dict(os.environ, {"DISPLAY": ":0"}):
            with self.assertRaises(OperatorError):
                OperatorSession.start("no host display")


# --------------------------------------------------------------------------- orchestrator

class OrchestratorTests(_BaseCcTestCase):
    def test_full_cycle_with_degraded_research(self):
        """The modularity contract end-to-end: research fails hard, the rest
        of the pipeline still profiles, drafts and delivers."""
        lead = _make_lead()
        with mock.patch("apps.lead_scout.services.discovery.scrape_markdown",
                        side_effect=Exception("firecrawl down")), \
             mock.patch("core.local_ai.resolve_model", return_value="offline"):
            run = orchestrate_lead(str(lead.id), skip_research=False)
        run.refresh_from_db()
        self.assertEqual(run.status, "done")
        self.assertIn("research", run.degraded)
        self.assertGreaterEqual(run.stages_completed, 5)
        state = run.state
        self.assertTrue(state.get("psych", {}).get("intent"))
        self.assertTrue(state.get("draft", {}).get("body"))
        self.assertTrue(state.get("review", {}).get("ok"))
        lead.refresh_from_db()
        self.assertEqual(lead.stage, "contacted")  # profiled -> contacted by deliver
        self.assertEqual(CC_PipelineRun.objects.count(), 1)

    def test_full_cycle_with_ai_drafting_and_voice(self):
        lead = _make_lead()
        create_profile("Gyan's Voice")
        fake = json.dumps({"subject": "Hello", "body": "Hi Dana, here is the plan.",
                           "rationale": "r"})
        with mock.patch("core.local_ai.chat_text", return_value=fake), \
             mock.patch("core.local_ai.resolve_model", return_value="qwen2.5:7b-instruct"):
            run = orchestrate_lead(str(lead.id), skip_research=True, voice="Gyan's Voice")
        self.assertEqual(run.status, "done")
        self.assertIn("voice_message", run.state)
        self.assertTrue(run.state["draft"].get("model"))
        self.assertEqual(CC_Message.objects.count(), 1)

    def test_langgraph_engine_preferred_and_usable(self):
        lead = _make_lead()
        try:
            import langgraph  # noqa: F401
            has_langgraph = True
        except ImportError:
            has_langgraph = False
        with mock.patch("core.local_ai.resolve_model", return_value="offline"):
            run = orchestrate_lead(str(lead.id), skip_research=True)
        self.assertEqual(run.engine, "langgraph" if has_langgraph else "fallback-graph")

    def test_unknown_lead_raises(self):
        with self.assertRaises(ValueError):
            orchestrate_lead("00000000-0000-0000-0000-000000000000")


# --------------------------------------------------------------------------- REST API

class CustomerCloseApiTests(_BaseCcTestCase):
    def test_staff_only_gating(self):
        client = Client()
        self.assertEqual(client.get("/api/v1/cc/leads", **self._auth(self.plain)).status_code, 403)
        self.assertEqual(client.get("/api/v1/cc/leads", **self._auth(self.admin)).status_code, 200)
        self.assertEqual(client.get("/api/v1/cc/status").status_code, 401)

    def test_lead_crud_flow(self):
        client = Client()
        resp = client.post("/api/v1/cc/leads/create",
                           data=json.dumps({"company": "Acme", "domain": "acme.io",
                                            "contact_email": "boss@acme.io"}),
                           content_type="application/json", **self._auth(self.admin))
        self.assertEqual(resp.status_code, 201)
        lead_id = resp.json()["id"]

        resp = client.patch(f"/api/v1/cc/leads/{lead_id}",
                            data=json.dumps({"stage": "contacted"}),
                            content_type="application/json", **self._auth(self.admin))
        self.assertEqual(resp.json()["stage"], "contacted")

        resp = client.get(f"/api/v1/cc/leads/{lead_id}", **self._auth(self.admin))
        self.assertEqual(resp.json()["company"], "Acme")

        resp = client.delete(f"/api/v1/cc/leads/{lead_id}", **self._auth(self.admin))
        self.assertTrue(resp.json()["ok"])
        self.assertFalse(CC_Lead.objects.filter(id=lead_id).exists())

    def test_profile_endpoint(self):
        lead = _make_lead()
        resp = Client().post(f"/api/v1/cc/leads/{lead.id}/profile",
                             data=json.dumps({"text": "we need pricing urgently"}),
                             content_type="application/json", **self._auth(self.admin))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("persuasion_plan", resp.json())

    def test_orchestrate_endpoint(self):
        lead = _make_lead()
        with mock.patch("core.local_ai.resolve_model", return_value="offline"):
            resp = Client().post(f"/api/v1/cc/leads/{lead.id}/orchestrate",
                                 data=json.dumps({"skip_research": True}),
                                 content_type="application/json", **self._auth(self.admin))
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.json()["status"], "done")

    def test_voice_profile_and_synthesis_endpoints(self):
        client = Client()
        resp = client.post("/api/v1/cc/voice/profiles",
                           data=json.dumps({"name": "Gyan's Voice"}),
                           content_type="application/json", **self._auth(self.admin))
        self.assertEqual(resp.status_code, 201)
        resp = client.post("/api/v1/cc/voice/synthesize",
                           data=json.dumps({"profile": "Gyan's Voice", "text": "Hello there."}),
                           content_type="application/json", **self._auth(self.admin))
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.json()["status"], "done")
        msg_id = resp.json()["id"]
        resp = client.get(f"/api/v1/cc/voice/messages/{msg_id}", **self._auth(self.admin))
        self.assertEqual(resp.status_code, 200)
        vm = CC_VoiceMessage.objects.get(id=msg_id)
        if vm.file_path and os.path.exists(vm.file_path):
            os.unlink(vm.file_path)

    def test_pipeline_simulate_endpoint_full_cycle(self):
        """The acceptance test over HTTP: scout-style lead -> psych -> draft."""
        payload = {"company": "Sim Co", "domain": "", "skip_research": True,
                   "text": "We urgently need pricing for 15 seats."}
        resp = Client().post("/api/v1/cc/pipeline/simulate",
                             data=json.dumps(payload), content_type="application/json",
                             **self._auth(self.admin))
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        self.assertEqual(data["status"], "done")
        self.assertTrue(data["psych"]["intent"])
        self.assertTrue(data["draft"]["body"])
        self.assertTrue(data["review"]["ok"])

    def test_operator_endpoints(self):
        client = Client()
        self.assertEqual(client.get("/api/v1/cc/operator/status",
                                    **self._auth(self.admin)).status_code, 200)
        # disabled -> 403
        resp = client.post("/api/v1/cc/operator/session",
                           data=json.dumps({"goal": "x"}),
                           content_type="application/json", **self._auth(self.admin))
        self.assertEqual(resp.status_code, 403)

    def test_metrics_summary(self):
        _make_lead()
        resp = Client().get("/api/v1/cc/metrics/summary", **self._auth(self.admin))
        self.assertEqual(resp.status_code, 200)
        self.assertGreaterEqual(resp.json()["leads"], 1)


# --------------------------------------------------------------------------- registry

class RegistryTests(_BaseCcTestCase):
    def test_cc_tools_registered(self):
        names = {t["name"] for t in registry_snapshot()}
        self.assertTrue({"cc_psych_profile", "cc_draft_message", "cc_vault_quote",
                         "cc_voice_synthesize", "cc_orchestrate_lead",
                         "cc_operator_observe", "cc_operator_act"} <= names)

    def test_vault_quote_tool_round_trip(self):
        vault_access.ensure_schema()
        vault_access.set_price("tool-sku", 50, actor_id="t")
        result = execute_tool("cc_vault_quote", {"sku": "tool-sku", "qty": 2})
        self.assertTrue(result["ok"])
        self.assertEqual(result["total"], 100.0)

    def test_unknown_tool_degrades(self):
        result = execute_tool("does_not_exist", {})
        self.assertFalse(result["ok"])
        self.assertIn("unknown tool", result["error"])
