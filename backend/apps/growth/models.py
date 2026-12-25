"""Growth Engine — data models.

The productized "surpass" layer that turns AetherSchedule from a scheduler
into a revenue engine. Every module is subscription-gated (see
apps.billing.tiers.features_for):

  GrowthSettings   per-business automation switches (admin + owner controllable)
  DailyTopic       Self-Driving Profile: AI daily topic suggestions → schedule → publish
  ProfileAudit     periodic profile optimization audits (mobile + LinkedIn)
  CompetitorWatch  Competitor Radar watchlist (public-data only)
  RadarDigest      per-day radar narrative + content-gap detection
  PredictiveSlot   learned best-time-to-post model (per org, per content type)
  OutcomeLink      trackable CTA link behind every Ad Post / post CTA
  OutcomeEvent     click | lead | booking | revenue — closed-loop attribution
  OutcomeSnapshot  weekly rollup + AI narrative ("this post made you $1,200")
"""
from __future__ import annotations

import uuid

from django.db import models

from aether_shared.utils import utcnow


class TimeStamps(models.Model):
    created_at = models.DateTimeField(default=utcnow, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class GrowthSettings(TimeStamps):
    """One row per organization. Automation defaults to OFF — the operator
    (platform admin) or the business owner flips each switch explicitly."""

    org = models.OneToOneField("orgs.Organization", on_delete=models.CASCADE,
                               related_name="growth_settings")
    auto_topics = models.BooleanField(default=False, help_text="Generate daily topics automatically.")
    auto_publish = models.BooleanField(default=False, help_text="Publish approved topics to LinkedIn/mobile automatically.")
    auto_audits = models.BooleanField(default=False, help_text="Run scheduled profile audits automatically.")
    radar_enabled = models.BooleanField(default=False)
    predictive_enabled = models.BooleanField(default=False, help_text="Learn and apply best-time slots.")
    outcome_tracking = models.BooleanField(default=True, help_text="Track clicks/leads/revenue on tracked links.")
    topic_hour_utc = models.PositiveSmallIntegerField(default=5, help_text="UTC hour the daily topic job runs for this org.")
    channels = models.JSONField(default=list, blank=True,
                                help_text='Enabled publishing channels, e.g. ["mobile","linkedin"].')
    last_topic_date = models.DateField(null=True, blank=True)
    last_audit_at = models.DateTimeField(null=True, blank=True)
    last_radar_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "growth_settings"

    def __str__(self) -> str:
        return f"growth:{self.org.slug}"


class DailyTopic(TimeStamps):
    """One AI-suggested posting topic for one day. The Self-Driving Profile
    produces N per day (tier-gated); the owner approves, schedules or skips."""

    STATUSES = (("drafted", "Drafted"), ("approved", "Approved"), ("scheduled", "Scheduled"),
                ("published", "Published"), ("skipped", "Skipped"))
    SOURCES = (("ai", "AI trend analysis"), ("radar", "Competitor gap"), ("vault", "Knowledge vault"),
               ("operator", "Operator request"))
    PLATFORMS = (("mobile", "Mobile feed"), ("linkedin", "LinkedIn"), ("both", "Mobile + LinkedIn"))

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="daily_topics")
    for_date = models.DateField(db_index=True)
    slot = models.PositiveSmallIntegerField(default=1, help_text="1st, 2nd, 3rd topic of the day.")
    title = models.CharField(max_length=200)
    angle = models.CharField(max_length=300, blank=True, default="")
    hook = models.CharField(max_length=300, blank=True, default="", help_text="Opening line / scroll-stopper.")
    body_draft = models.TextField(blank=True, default="", help_text="Ready-to-publish caption drafted by the AI.")
    hashtags = models.JSONField(default=list, blank=True)
    platform = models.CharField(max_length=12, choices=PLATFORMS, default="mobile")
    source = models.CharField(max_length=12, choices=SOURCES, default="ai")
    rationale = models.TextField(blank=True, default="", help_text="Why the AI chose this topic.")
    status = models.CharField(max_length=12, choices=STATUSES, default="drafted", db_index=True)
    scheduled_at = models.DateTimeField(null=True, blank=True, help_text="Best-time slot assigned by the predictor.")
    published_at = models.DateTimeField(null=True, blank=True)
    post = models.ForeignKey("mobile.VideoPost", null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="from_topics", help_text="Mobile post created on publish.")
    linkedin_urn = models.CharField(max_length=120, blank=True, default="")
    model = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        db_table = "growth_daily_topic"
        ordering = ("for_date", "slot")
        indexes = [models.Index(fields=["org", "for_date"], name="growth_topic_org_day_idx")]
        constraints = [models.UniqueConstraint(fields=["org", "for_date", "slot"],
                                               name="uniq_growth_topic_slot")]

    def __str__(self) -> str:
        return f"{self.org.slug} {self.for_date} #{self.slot}: {self.title[:40]}"


class ProfileAudit(TimeStamps):
    """One profile-optimization audit. kind mobile audits the in-app business
    profile; kind linkedin audits the connected LinkedIn profile."""

    KINDS = (("mobile", "Mobile business profile"), ("linkedin", "LinkedIn profile"))
    STATUSES = (("draft", "Draft"), ("applied", "Applied"), ("dismissed", "Dismissed"))

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="profile_audits")
    kind = models.CharField(max_length=12, choices=KINDS, default="mobile", db_index=True)
    score = models.PositiveSmallIntegerField(default=0, help_text="0-100 optimization score.")
    previous_score = models.PositiveSmallIntegerField(null=True, blank=True)
    strengths = models.JSONField(default=list, blank=True)
    issues = models.JSONField(default=list, blank=True, help_text='[{"field":"about","severity":"high","problem":"…"}]')
    recommendations = models.JSONField(default=list, blank=True,
                                       help_text='[{"field":"tagline","current":"…","suggested":"…","why":"…"}]')
    summary = models.TextField(blank=True, default="")
    status = models.CharField(max_length=12, choices=STATUSES, default="draft", db_index=True)
    applied_at = models.DateTimeField(null=True, blank=True)
    model = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        db_table = "growth_profile_audit"
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"audit:{self.org.slug}/{self.kind} score={self.score} ({self.status})"


class CompetitorWatch(TimeStamps):
    """A competitor the radar observes. ONLY public data is collected:
    LinkedIn organization posts (vanity name) or the competitor's public
    mobile profile. No scraping beyond official APIs."""

    PLATFORMS = (("linkedin", "LinkedIn"), ("mobile", "AetherSchedule mobile feed"))

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="competitor_watches")
    name = models.CharField(max_length=200)
    platform = models.CharField(max_length=12, choices=PLATFORMS, default="linkedin")
    vanity_name = models.CharField(max_length=120, blank=True, default="", help_text="LinkedIn vanity slug.")
    mobile_org = models.ForeignKey("orgs.Organization", null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="watched_by", help_text="Their in-platform org, if public.")
    notes = models.TextField(blank=True, default="")
    active = models.BooleanField(default=True, db_index=True)

    class Meta:
        db_table = "growth_competitor_watch"
        ordering = ("name",)
        constraints = [models.UniqueConstraint(fields=["org", "platform", "name"],
                                               name="uniq_growth_watch")]

    def __str__(self) -> str:
        return f"{self.org.slug} watches {self.name} ({self.platform})"


class RadarDigest(TimeStamps):
    """One per-day radar output for an org: per-competitor cadence, detected
    content gaps and the AI narrative."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="radar_digests")
    for_date = models.DateField(db_index=True)
    cadence = models.JSONField(default=list, blank=True,
                               help_text='[{"competitor":"…","posts_last_14d":3,"themes":["…"],"top_times":["…"]}]')
    gaps = models.JSONField(default=list, blank=True,
                            help_text='[{"theme":"…","days_since_seen":14,"opportunity":"…"}]')
    narrative = models.TextField(blank=True, default="")
    model = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        db_table = "growth_radar_digest"
        ordering = ("-for_date",)
        constraints = [models.UniqueConstraint(fields=["org", "for_date"],
                                               name="uniq_growth_radar_day")]

    def __str__(self) -> str:
        return f"radar:{self.org.slug} {self.for_date}"


class PredictiveSlot(TimeStamps):
    """Learned engagement score for (content_type, weekday, hour) in the
    org's audience. score = engagement per impression, smoothed."""

    CONTENT_TYPES = (("video", "Video post"), ("ad", "Ad post"), ("story", "Story"),
                     ("linkedin", "LinkedIn topic"))

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="predictive_slots")
    content_type = models.CharField(max_length=12, choices=CONTENT_TYPES, default="video")
    day_of_week = models.PositiveSmallIntegerField(default=0, help_text="0=Monday … 6=Sunday.")
    hour = models.PositiveSmallIntegerField(default=0, help_text="0-23 UTC.")
    score = models.FloatField(default=0.0)
    sample = models.PositiveIntegerField(default=0, help_text="Impressions behind this score.")
    model_version = models.CharField(max_length=24, default="v1")

    class Meta:
        db_table = "growth_predictive_slot"
        ordering = ("-score",)
        indexes = [models.Index(fields=["org", "content_type"], name="growth_slot_org_ct_idx")]
        constraints = [models.UniqueConstraint(fields=["org", "content_type", "day_of_week", "hour"],
                                               name="uniq_growth_slot")]

    def __str__(self) -> str:
        return f"{self.org.slug}/{self.content_type} d{self.day_of_week}h{self.hour} = {self.score:.4f}"


class OutcomeLink(TimeStamps):
    """A short trackable link (/g/<token>) bound to one business CTA. Every
    Ad Post CTA and published topic link can carry one; all downstream
    clicks, leads, bookings and revenue roll up through it."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="outcome_links")
    token = models.CharField(max_length=16, unique=True)
    label = models.CharField(max_length=120, blank=True, default="")
    target_url = models.CharField(max_length=500)
    post = models.ForeignKey("mobile.VideoPost", null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="outcome_links")
    topic = models.ForeignKey(DailyTopic, null=True, blank=True, on_delete=models.SET_NULL,
                              related_name="outcome_links")
    clicks = models.PositiveIntegerField(default=0)
    leads = models.PositiveIntegerField(default=0)
    conversions = models.PositiveIntegerField(default=0)
    revenue_minor = models.PositiveIntegerField(default=0, help_text="USD minor units (cents).")
    last_click_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "growth_outcome_link"
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"/g/{self.token} → {self.target_url[:60]}"


class OutcomeEvent(TimeStamps):
    """One attributed interaction. kind: click | lead | booking | revenue."""

    KINDS = (("click", "Link click"), ("lead", "Lead captured"), ("booking", "Booking made"),
             ("revenue", "Revenue attributed"))

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    link = models.ForeignKey(OutcomeLink, on_delete=models.CASCADE, related_name="events")
    kind = models.CharField(max_length=12, choices=KINDS, db_index=True)
    ref = models.CharField(max_length=120, blank=True, default="", help_text="Booking id / Paystack ref / lead id.")
    amount_minor = models.PositiveIntegerField(default=0)
    meta = models.JSONField(default=dict, blank=True)
    occurred_at = models.DateTimeField(default=utcnow, db_index=True)

    class Meta:
        db_table = "growth_outcome_event"
        ordering = ("-occurred_at",)
        indexes = [models.Index(fields=["link", "kind"], name="growth_event_link_kind_idx")]

    def __str__(self) -> str:
        return f"{self.kind}:{self.link.token}"


class OutcomeSnapshot(TimeStamps):
    """Weekly rollup + AI narrative — the "outcome AI" proof layer."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="outcome_snapshots")
    period_start = models.DateField(db_index=True)
    period_end = models.DateField()
    posts_tracked = models.PositiveIntegerField(default=0)
    clicks = models.PositiveIntegerField(default=0)
    leads = models.PositiveIntegerField(default=0)
    conversions = models.PositiveIntegerField(default=0)
    revenue_minor = models.PositiveIntegerField(default=0)
    best_link = models.ForeignKey(OutcomeLink, null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name="snapshot_mentions")
    narrative = models.TextField(blank=True, default="")
    model = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        db_table = "growth_outcome_snapshot"
        ordering = ("-period_start",)
        constraints = [models.UniqueConstraint(fields=["org", "period_start"],
                                               name="uniq_growth_snapshot_week")]

    def __str__(self) -> str:
        return f"{self.org.slug} week {self.period_start}"
