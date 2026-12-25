"""Lead Scout test-suite — fully offline (external OSS tools are mocked with
deterministic stand-ins; the DB journey is real).

Covers:
  * discovery adapter chain: Tavily -> OpenDeepSearch -> Firecrawl -> Ollama
    degradation (each unavailable tool falls through, the pipeline survives)
  * harvest: candidate -> CC_Lead upsert with domain dedupe + provenance
  * qualification scoring: explainable, bounded, stage transitions
  * signal intake: match/create, intent bump, garbage payload discarded
  * full scout pipeline run: stages logged, degraded entries preserved
  * REST API: staff-only gating (403 for regular users), sources CRUD,
    ad-hoc run, signal intake
  * tool registry: scout_* tools registered and dispatchable
"""
from __future__ import annotations

import json
from unittest import mock

from django.test import TestCase, override_settings

from core.auth import issue_auth_token
from core.local_ai import execute_tool, registry_snapshot

from apps.accounts.models import User
from apps.customer_close.models import CC_Lead
from apps.lead_scout.api import scout_status  # noqa: F401 (import sanity)
from apps.lead_scout.models import ScoutRun, ScoutSignal, ScoutSource
from apps.lead_scout.pipeline import run_source
from apps.lead_scout.services.discovery import AdapterUnavailable, discover, ollama_knowledge
from apps.lead_scout.services.harvest import qualify, upsert_candidate
from apps.lead_scout.services.signals import ingest_signal


def _candidate(domain="brightsmiledental.com", company="Bright Smile Dental",
               email="hello@brightsmiledental.com", adapter="tavily"):
    return {"name": company, "company": company, "domain": domain, "email": email,
            "profile_url": f"https://{domain}",
            "snippet": "dental clinic expanding to a third location, needs scheduling software",
            "adapter": adapter, "score": 0.0}


class _BaseScoutTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create(email="scout-admin@aether.local",
                                        full_name="Scout Admin", is_active=True,
                                        is_platform_admin=True, is_staff=True)
        cls.plain = User.objects.create(email="scout-plain@aether.local",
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


class DiscoveryTests(_BaseScoutTestCase):
    """Adapter-chain tests patch the ADAPTERS registry (the dispatch table the
    chain actually consults) via patch.dict — module-level names are captured
    at import time."""

    def _with_chain(self, tavily=None, deepr=None, crawl=None, social=None, ollama=None):
        from apps.lead_scout.services import discovery as disc

        table = dict(disc.ADAPTERS)
        if tavily is not None:
            table["tavily"] = (tavily, "Tavily AI search")
        if deepr is not None:
            table["deeprsearch"] = (deepr, "OpenDeepSearch")
        if crawl is not None:
            table["firecrawl"] = (crawl, "Firecrawl search")
        if social is not None:
            table["social"] = (social, "Social harvest")
        if ollama is not None:
            table["ollama"] = (ollama, "Local Ollama synthesis")
        return mock.patch.dict("apps.lead_scout.services.discovery.ADAPTERS", table)

    def _unavailable(self, name):
        def _fail(query, limit):
            raise AdapterUnavailable(f"{name} unavailable")
        return _fail

    def test_chain_degrades_to_next_adapter(self):
        """Tavily down -> deepr down -> ollama answers; degraded list explains."""
        with self._with_chain(tavily=self._unavailable("tavily"),
                              deepr=self._unavailable("deepr"),
                              crawl=self._unavailable("crawl"),
                              ollama=lambda q, l: [_candidate(adapter="ollama-knowledge")]):
            candidates, adapter, degraded = discover("dental clinics expanding", 5)
        self.assertEqual(adapter, "ollama")
        self.assertEqual(len(candidates), 1)
        self.assertEqual(len(degraded), 3)
        self.assertIn("tavily", degraded[0])

    def test_chain_total_failure_returns_empty_without_raising(self):
        with self._with_chain(tavily=self._unavailable("tavily"),
                              deepr=self._unavailable("deepr"),
                              crawl=self._unavailable("crawl"),
                              ollama=self._unavailable("ollama")):
            candidates, adapter, degraded = discover("anything", 5)
        self.assertEqual(candidates, [])
        self.assertEqual(adapter, "")
        self.assertEqual(len(degraded), 4)  # modularity contract: never raises

    def test_explicit_kind_short_circuits_chain(self):
        with self._with_chain(tavily=lambda q, l: [_candidate()]):
            candidates, adapter, degraded = discover("q", 5, kind="tavily")
        self.assertEqual(adapter, "tavily")
        self.assertEqual(degraded, [])

    def test_empty_query_is_noop(self):
        candidates, adapter, degraded = discover("", 5)
        self.assertEqual(candidates, [])
        self.assertEqual(adapter, "")
        self.assertEqual(degraded, [])

    def test_ollama_knowledge_normalizes_model_output(self):
        raw = json.dumps([{"company": "Acme Clinic", "domain": "acmeclinic.com",
                           "why": "growing chain"}])
        with mock.patch("core.local_ai.chat_text", return_value=raw):
            out = ollama_knowledge("acme", 5)
        self.assertEqual(out[0]["domain"], "acmeclinic.com")
        self.assertEqual(out[0]["adapter"], "ollama-knowledge")


class HarvestTests(_BaseScoutTestCase):
    def test_upsert_dedupes_by_domain(self):
        lead1, created1 = upsert_candidate(_candidate())
        lead2, created2 = upsert_candidate(_candidate(adapter="crawl"))
        self.assertTrue(created1)
        self.assertFalse(created2)
        self.assertEqual(lead1.id, lead2.id)
        lead1.refresh_from_db()  # call 2 updated the shared row
        touches = lead1.score_reasons["touches"]
        self.assertEqual(len([t for t in touches if "tavily" in t]), 1)
        self.assertEqual(len([t for t in touches if "crawl" in t]), 1)
        self.assertEqual(CC_Lead.objects.count(), 1)

    def test_qualify_scoring_and_stages(self):
        lead, _ = upsert_candidate(_candidate())
        score, reasons = qualify(lead, icp_keywords=["clinic", "dental"])
        self.assertGreaterEqual(score, 70)  # domain+email+snippet+ICP
        self.assertIn("ICP keywords", "; ".join(reasons))
        lead.refresh_from_db()
        self.assertEqual(lead.stage, "qualified")
        self.assertLessEqual(lead.score, 100)

    def test_qualify_low_score_disqualifies_new_lead(self):
        lead = CC_Lead.objects.create(company="Ghost Co")  # no domain/email/notes
        score, _ = qualify(lead, icp_keywords=["unrelated"])
        self.assertLess(score, 25)
        lead.refresh_from_db()
        self.assertEqual(lead.stage, "disqualified")


class SignalTests(_BaseScoutTestCase):
    def test_signal_matches_existing_lead_and_bumps_intent(self):
        lead, _ = upsert_candidate(_candidate())
        result = ingest_signal({"kind": "form", "company": "Bright Smile Dental",
                                "domain": "brightsmiledental.com",
                                "contact_email": "hello@brightsmiledental.com",
                                "text": "We need pricing urgently, this week if possible."})
        self.assertTrue(result["lead_created"] is False)
        self.assertEqual(result["lead_id"], str(lead.id))
        lead.refresh_from_db()
        self.assertGreater(lead.signal_strength, 0)
        signal = ScoutSignal.objects.get(id=result["signal_id"])
        self.assertEqual(signal.status, "matched")
        self.assertEqual(signal.lead, lead)

    def test_signal_creates_lead_when_unknown(self):
        result = ingest_signal({"kind": "email", "company": "New Co",
                                "contact_email": "boss@newco.io",
                                "text": "interested, saw your booking demo"})
        self.assertTrue(result["lead_created"])
        self.assertTrue(CC_Lead.objects.filter(domain="newco.io").exists())

    def test_garbage_signal_discarded_never_raises(self):
        result = ingest_signal({"kind": "weird"})
        self.assertEqual(result["status"], "discarded")


class PipelineTests(_BaseScoutTestCase):
    def test_full_run_logs_stages_and_creates_leads(self):
        src = ScoutSource.objects.create(name="dental-tavily", kind="tavily",
                                         query="dental clinics expanding", limit=5,
                                         icp_keywords=["clinic", "dental"])
        with mock.patch("apps.lead_scout.services.discovery.discover",
                        return_value=([_candidate()], "tavily", [])), \
             mock.patch("apps.lead_scout.pipeline.orchestrate_lead") as orch:
            run = run_source(src, trigger="manual")
        run.refresh_from_db()
        self.assertEqual(run.status, "done")
        self.assertEqual(run.candidates_found, 1)
        self.assertEqual(run.leads_created, 1)
        stages = [s["stage"] for s in run.stage_log]
        self.assertIn("search", stages)
        self.assertIn("harvest", stages)
        self.assertIn("qualify", stages)
        self.assertIn("handoff", stages)
        orch.assert_called_once()
        src.refresh_from_db()
        self.assertEqual(src.total_leads_found, 1)

    def test_research_failure_does_not_block_harvest(self):
        """The modularity contract: discovery returns [], pipeline still 'done'."""
        src = ScoutSource.objects.create(name="broken", kind="tavily", query="x", limit=3)
        with mock.patch("apps.lead_scout.services.discovery.discover",
                        return_value=([], "", ["tavily: down", "ollama: down"])):
            run = run_source(src, trigger="manual")
        self.assertEqual(run.status, "done")
        self.assertEqual(run.candidates_found, 0)
        degraded = [s for s in run.stage_log if s["status"] == "degraded"]
        self.assertEqual(len(degraded), 2)


class ApiTests(_BaseScoutTestCase):
    def test_staff_only_gating(self):
        from django.test import Client

        client = Client()
        resp = client.get("/api/v1/scout/sources", **self._auth(self.plain))
        self.assertEqual(resp.status_code, 403)
        resp = client.get("/api/v1/scout/sources", **self._auth(self.admin))
        self.assertEqual(resp.status_code, 200)

    def test_unauthenticated_rejected(self):
        from django.test import Client

        resp = Client().get("/api/v1/scout/status")
        self.assertEqual(resp.status_code, 401)

    def test_source_crud_and_adhoc_run(self):
        from django.test import Client

        client = Client()
        resp = client.post("/api/v1/scout/sources/create",
                           data=json.dumps({"name": "icp-dental", "kind": "tavily",
                                            "query": "dental clinics", "limit": 5}),
                           content_type="application/json", **self._auth(self.admin))
        self.assertEqual(resp.status_code, 201)
        source_id = resp.json()["id"]

        resp = client.patch(f"/api/v1/scout/sources/{source_id}",
                            data=json.dumps({"enabled": False, "limit": 9}),
                            content_type="application/json", **self._auth(self.admin))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.json()["enabled"])

        with mock.patch("apps.lead_scout.services.discovery.discover",
                        return_value=([_candidate()], "tavily", [])):
            resp = client.post("/api/v1/scout/runs/create",
                               data=json.dumps({"query": "clinics", "limit": 3}),
                               content_type="application/json", **self._auth(self.admin))
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.json()["candidates_found"], 1)

        resp = client.get("/api/v1/scout/runs", **self._auth(self.admin))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["total"], 1)

    def test_signal_intake_endpoint(self):
        from django.test import Client

        resp = Client().post("/api/v1/scout/signals/create",
                             data=json.dumps({"kind": "form", "company": "Hot Lead",
                                              "text": "urgent pricing please"}),
                             content_type="application/json", **self._auth(self.admin))
        self.assertEqual(resp.status_code, 201)
        self.assertIn("signal_id", resp.json())


class RegistryTests(_BaseScoutTestCase):
    def test_scout_tools_registered(self):
        names = {t["name"] for t in registry_snapshot()}
        self.assertTrue({"scout_search", "scout_crawl", "scout_signal_intake"} <= names)

    def test_scout_search_tool_dispatches_with_degradation(self):
        from apps.lead_scout.services import discovery as disc

        table = dict(disc.ADAPTERS)
        for name in ("tavily", "deeprsearch", "firecrawl"):
            table[name] = (lambda q, l, _n=name: (_ for _ in ()).throw(
                AdapterUnavailable(f"{_n} down")), name)
        table["ollama"] = (lambda q, l: [_candidate(adapter="ollama-knowledge")], "ollama")
        with mock.patch.dict("apps.lead_scout.services.discovery.ADAPTERS", table):
            result = execute_tool("scout_search", {"query": "clinics"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["adapter"], "ollama")

    def test_signal_intake_tool(self):
        result = execute_tool("scout_signal_intake",
                              {"kind": "webhook", "company": "Tool Co",
                               "domain": "toolco.dev", "text": "need a demo"})
        self.assertTrue(result["ok"])
        self.assertTrue(CC_Lead.objects.filter(domain="toolco.dev").exists())
