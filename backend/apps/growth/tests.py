"""Growth Engine tests — tier matrix, gating, outcome funnel, predictive,
topics (mocked AI), radar (mocked LinkedIn), handoff flow."""
from __future__ import annotations

from datetime import timedelta
from unittest import mock

from django.test import TestCase
from django.utils import timezone

from aether_shared.utils import utcnow

from apps.accounts.models import User
from apps.billing import tiers as tier_matrix
from apps.billing.models import Subscription
from apps.billing.tiers import UpgradeRequired
from apps.growth import gating, outcome, predictive, topics
from apps.growth.models import (CompetitorWatch, DailyTopic, OutcomeEvent, OutcomeLink,
                                PredictiveSlot, ProfileAudit, RadarDigest, GrowthSettings)
from apps.mobile.models import BusinessProfile, VideoPost
from apps.orgs.models import Organization


def _org(name="acme", tier="growth") -> tuple[Organization, User]:
    user = User.objects.create(email=f"{name}-owner@example.com")
    org = Organization.objects.create(name=name, slug=name, owner=user)
    Subscription.objects.create(org=org, tier=tier, status="active",
                                current_period_start=utcnow(),
                                current_period_end=utcnow() + timedelta(days=20))
    return org, user


class TierMatrixTests(TestCase):
    def test_matrix_shapes(self):
        self.assertEqual(tier_matrix.feature_value("growth", "topics_per_day"), 3)
        self.assertEqual(tier_matrix.feature_value("dominance", "outcome_attribution"), 2)
        self.assertEqual(tier_matrix.feature_value("enterprise", "seats"), -1)
        self.assertEqual(tier_matrix.tier_tokens("enterprise"), -1)
        self.assertIsNone(tier_matrix.feature_value("growth", "nonexistent"))

    def test_require_feature_levels(self):
        tier_matrix.require_feature("growth", "ad_posts")  # ok
        tier_matrix.require_feature("growth", "outcome_attribution", 1)  # ok
        with self.assertRaises(UpgradeRequired):
            tier_matrix.require_feature("free", "ad_posts")
        with self.assertRaises(UpgradeRequired):
            tier_matrix.require_feature("growth", "outcome_attribution", 2)
        with self.assertRaises(UpgradeRequired):
            tier_matrix.require_feature("growth", "predictive_scheduling")

    def test_min_tier_for(self):
        self.assertEqual(tier_matrix.min_tier_for("ad_posts"), "growth")
        self.assertEqual(tier_matrix.min_tier_for("outcome_attribution", 2), "dominance")
        self.assertEqual(tier_matrix.min_tier_for("predictive_scheduling"), "dominance")
        self.assertEqual(tier_matrix.min_tier_for("white_label"), "enterprise")

    def test_public_catalog_and_matrix(self):
        catalog = tier_matrix.public_catalog()
        self.assertEqual([t["tier"] for t in catalog],
                         ["free", "growth", "dominance", "enterprise"])
        matrix = tier_matrix.feature_matrix_payload()
        groups = {g["group"] for g in matrix}
        self.assertIn("AI automation", groups)
        self.assertIn("Attribution", groups)


class GatingTests(TestCase):
    def test_active_tier(self):
        org, _user = _org(tier="dominance")
        self.assertEqual(gating.active_tier(org), "dominance")

    def test_free_org_defaults(self):
        user = User.objects.create(email="free-owner@example.com")
        org = Organization.objects.create(name="free", slug="free", owner=user)
        sub = Subscription.objects.create(org=org)  # default free/canceled
        self.assertEqual(gating.active_tier(org), "free")
        self.assertEqual(gating.feature(org, "topics_per_day"), 0)
        _ = sub  # silence linters

    def test_radar_slot_limit(self):
        org, _u = _org(tier="growth")  # 1 rival
        CompetitorWatch.objects.create(org=org, name="Rival A", platform="mobile")
        with self.assertRaises(Exception):
            gating.require_radar_slot(org)

    def test_audit_quota(self):
        org, _u = _org(tier="growth")  # 1 audit / month
        ProfileAudit.objects.create(org=org, kind="mobile", score=50)
        with self.assertRaises(Exception):
            gating.require_audit_quota(org)


class OutcomeTests(TestCase):
    def test_full_funnel(self):
        org, _u = _org()
        link = outcome.ensure_link(org, "https://acme.example/offer", label="promo")
        self.assertTrue(link.token)
        outcome.track_click(link.token)
        outcome.record_lead(org, link.token, ref="lead-1")
        outcome.record_booking(org, link.token, booking_ref="bk-1")
        outcome.record_revenue(org, amount_minor=120000, ref="ps-1", token=link.token)
        summary = outcome.summary(org, days=30)
        self.assertEqual(summary["totals"]["clicks"], 1)
        self.assertEqual(summary["totals"]["leads"], 1)
        self.assertEqual(summary["totals"]["conversions"], 1)
        self.assertEqual(summary["totals"]["revenue_minor"], 120000)
        self.assertEqual(OutcomeEvent.objects.filter(link=link).count(), 4)

    def test_link_is_stable(self):
        org, _u = _org()
        a = outcome.ensure_link(org, "https://x.example", label="same")
        b = outcome.ensure_link(org, "https://x.example", label="same")
        self.assertEqual(a.pk, b.pk)

    def test_weekly_rollup(self):
        org, _u = _org()
        link = outcome.ensure_link(org, "https://x.example", label="w")
        outcome.record_revenue(org, amount_minor=5000, ref="r1", token=link.token)
        with mock.patch.object(outcome.deepseek_client, "chat_text", return_value="Solid week."):
            snap = outcome.weekly_rollup(org)
        self.assertEqual(snap.revenue_minor, 5000)
        self.assertEqual(snap.narrative, "Solid week.")

    def test_paystack_metadata_revenue(self):
        from apps.growth.outcome import record_revenue

        org, _u = _org()
        link = outcome.ensure_link(org, "https://x.example", label="ps")
        self.assertTrue(record_revenue(org, amount_minor=10000, ref="ps-2", token=link.token))


class PredictiveTests(TestCase):
    def _post(self, org, weekday_hour, engagement, views=100):
        import datetime as dt

        base = utcnow() - dt.timedelta(days=(utcnow().weekday() - weekday_hour[0]) % 7)
        base = base.replace(hour=weekday_hour[1], minute=0, second=0, microsecond=0)
        return VideoPost.objects.create(
            org=org, caption=f"post {weekday_hour}", views=views,
            like_count=engagement["likes"], comment_count=engagement["comments"],
            share_count=engagement["shares"], booking_clicks=engagement["bookings"],
            created_at=base)

    def test_rebuild_and_best_times(self):
        org, _u = _org()
        self._post(org, (0, 9), {"likes": 10, "comments": 2, "shares": 1, "bookings": 1})
        self._post(org, (1, 23), {"likes": 0, "comments": 0, "shares": 0, "bookings": 0})
        written = predictive.rebuild_slots(org)
        self.assertGreaterEqual(written, 2)
        best = predictive.best_times(org, "video", limit=5)
        self.assertTrue(best)
        self.assertEqual(best[0]["day_of_week"], 0)
        self.assertEqual(best[0]["hour"], 9)

    def test_schedule_topics_assigns_slots(self):
        org, _u = _org(tier="dominance")
        GrowthSettings.objects.create(org=org, predictive_enabled=True)
        self._post(org, (2, 9), {"likes": 5, "comments": 1, "shares": 0, "bookings": 0})
        predictive.rebuild_slots(org)
        t = DailyTopic.objects.create(org=org, for_date=timezone.localdate(), slot=1,
                                      title="Best slot test", status="approved")
        n = predictive.schedule_topics(org)
        self.assertEqual(n, 1)
        t.refresh_from_db()
        self.assertEqual(t.status, "scheduled")
        self.assertIsNotNone(t.scheduled_at)


class TopicsTests(TestCase):
    FAKE_REPLY = '{"topics":[{"title":"Holiday slots","angle":"scarcity","hook":"They are going fast.","body":"Book before Friday.","hashtags":["#booking"],"platform":"mobile","rationale":"demand spike"}]}'

    def _profile(self, org):
        BusinessProfile.objects.create(org=org, category="beauty", city="Accra",
                                       tagline="Glow up", about="We are great")

    def test_free_tier_blocked(self):
        user = User.objects.create(email="free2@example.com")
        org = Organization.objects.create(name="f2", slug="f2", owner=user)
        Subscription.objects.create(org=org)
        with self.assertRaises(UpgradeRequired):
            topics.generate_daily_topics(org)

    def test_generate_and_publish_linkedin(self):
        org, _u = _org()  # growth → 3/day
        self._profile(org)
        fake = {"model": "deepseek-chat",
                "choices": [{"message": {"content": self.FAKE_REPLY}}],
                "usage": {"total_tokens": 500}}
        with mock.patch.object(topics.deepseek_client, "chat_completion", return_value=fake):
            items = topics.generate_daily_topics(org)
        self.assertEqual(len(items), 1)
        t = items[0]
        self.assertEqual(t.title, "Holiday slots")
        self.assertEqual(DailyTopic.objects.filter(org=org).count(), 1)
        # idempotent re-run keeps rows
        with mock.patch.object(topics.deepseek_client, "chat_completion", return_value=fake):
            again = topics.generate_daily_topics(org)
        self.assertEqual(len(again), 1)

    def test_publish_to_linkedin_uses_outcome_link(self):
        org, _u = _org()
        t = DailyTopic.objects.create(org=org, for_date=timezone.localdate(), slot=1,
                                      title="P", body_draft="Go", platform="linkedin")
        BusinessProfile.objects.create(org=org, website="https://acme.example", tagline="x")
        with mock.patch("core.linkedin.is_configured", return_value=True), \
             mock.patch("core.linkedin.create_post",
                        return_value={"ok": True, "urn": "urn:li:share:1"}):
            result = topics.publish_to_linkedin(org, t)
        self.assertTrue(result["ok"])
        t.refresh_from_db()
        self.assertEqual(t.status, "published")
        self.assertTrue(t.linkedin_urn)
        self.assertTrue(OutcomeLink.objects.filter(org=org, topic=t).exists())

    def test_publish_without_linkedin_fails(self):
        org, _u = _org()
        t = DailyTopic.objects.create(org=org, for_date=timezone.localdate(), slot=1, title="P")
        with mock.patch("core.linkedin.is_configured", return_value=False):
            with self.assertRaises(Exception):
                topics.publish_to_linkedin(org, t)


class RadarTests(TestCase):
    def test_mobile_watch_digest(self):
        from apps.growth import radar

        org, _u = _org()
        rival_user = User.objects.create(email="rival@example.com")
        rival = Organization.objects.create(name="rival", slug="rival", owner=rival_user)
        VideoPost.objects.create(org=rival, caption="glow serum facial spa", views=50)
        watch = CompetitorWatch.objects.create(org=org, name="Rival", platform="mobile",
                                               mobile_org=rival)
        payload = radar.radar_digest(org)
        self.assertEqual(payload["cadence"][0]["status"], "ok")
        self.assertGreaterEqual(payload["cadence"][0]["posts_last_14d"], 1)
        self.assertTrue(RadarDigest.objects.filter(org=org).exists())
        _ = watch

    def test_gap_detection(self):
        from apps.growth import radar

        gaps = radar._detect_gaps(competitor_themes=["facial", "serum", "facial"],
                                  own_themes=["facial"], competitor_counts=[1, 1])
        self.assertEqual([g["theme"] for g in gaps], ["serum"])


class HandoffTests(TestCase):
    def test_flag_claim_send(self):
        from apps.support_automation import intelligence
        from apps.support_automation.models import SupportTicket

        ticket = SupportTicket.objects.create(channel="email", requester_email="c@example.com")
        intelligence.flag_for_human(ticket, "urgent")
        ticket.refresh_from_db()
        self.assertTrue(ticket.needs_human)
        self.assertEqual(ticket.handoff_status, "flagged")
        # claim
        ticket.handoff_status = "claimed"
        ticket.save()
        # one-tap send (mock the sender) — call the unwrapped view directly
        with mock.patch("core.message_sender.send_email",
                        return_value={"ok": True, "provider": "smtp"}) as send_email:
            import inspect

            from apps.support_automation.api import handoff_send

            fn = inspect.unwrap(handoff_send)

            class FakeAuth:
                user_id = "00000000-0000-0000-0000-000000000000"

            class FakeReq:
                auth = FakeAuth()
                json = {"text": "Here you go!"}

            resp = fn(FakeReq(), str(ticket.id))
            body = json.loads(resp.content)
            self.assertTrue(body["ok"])
            self.assertTrue(send_email.called)
        ticket.refresh_from_db()
        self.assertEqual(ticket.handoff_status, "resolved")

    def test_handoff_quota_counter(self):
        from apps.support_automation import intelligence
        from apps.support_automation.models import SupportTicket

        org, _u = _org(tier="growth")  # 50/month
        self.assertEqual(intelligence.handoffs_claimed_month(org), 0)
        SupportTicket.objects.create(channel="email", requester_email="a@b.c", org=org,
                                     handoff_status="claimed", handoff_claimed_at=utcnow())
        self.assertEqual(intelligence.handoffs_claimed_month(org), 1)


import json  # noqa: E402 — used by HandoffTests
