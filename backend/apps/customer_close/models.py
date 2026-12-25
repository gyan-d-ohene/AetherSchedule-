"""Customer Close agent — data models. STRICTLY INTERNAL.

This app is the platform's autonomous revenue engine: lead hunting, deep
research, voice cloning profiles, negotiation and deal closing. It runs on
deepseek-reasoner ONLY and is accessible EXCLUSIVELY to platform
administrators (IsPlatformAdmin). No end-user, mobile, or marketplace
surface ever touches these models.

  CcVault      grounding corpus — the agent's private knowledge base
               (prospect intel, offer decks, objection scripts, pricing
               psychology). RAG source for every prompt (Directive 1:
               grounded in live business data, never raw LLM guesses).
  CrmLead      hunted + researched prospects and their pipeline state.
  CcDeal       negotiation state machine: contact → qualified → negotiating
               → closed_won / closed_lost.
  CcRun        one autonomous agent run (hunt | research | negotiate |
               close_check) with the reasoner's plan + outcome.
  CcVoiceProfile registered voice-clone profiles for outbound voice
               negotiation (samples never leave the server; Coqui TTS).
"""
from __future__ import annotations

import uuid

from django.db import models

from aether_shared.utils import utcnow

from core.deepseek_client import EMBED_DIM


def _default_vector() -> list[float]:
    return [0.0] * EMBED_DIM


class TimeStamps(models.Model):
    created_at = models.DateTimeField(default=utcnow, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class CcVault(TimeStamps):
    """The agent's private grounding vault. kind: intel | offer | objection |
    pricing_psychology | market_note | script | transcript."""

    KINDS = (
        ("intel", "Prospect intel"),
        ("offer", "Offer / package"),
        ("objection", "Objection + counter"),
        ("pricing_psychology", "Pricing psychology"),
        ("market_note", "Market note"),
        ("script", "Closing script"),
        ("transcript", "Call transcript"),
    )
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=24, choices=KINDS, default="intel", db_index=True)
    title = models.CharField(max_length=200)
    content = models.TextField()
    keywords = models.CharField(max_length=400, blank=True, default="")
    embedding = models.JSONField(default=_default_vector)
    lead = models.ForeignKey("CrmLead", null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="vault_entries")
    source = models.CharField(max_length=120, blank=True, default="")  # url, call, operator note
    confidential = models.BooleanField(default=True)

    class Meta:
        db_table = "cc_vault"
        ordering = ("-updated_at",)
        indexes = [models.Index(fields=["kind", "lead"], name="cc_vault_kind_lead_idx")]

    def __str__(self) -> str:
        return f"[{self.kind}] {self.title}"


class CrmLead(TimeStamps):
    """A hunted prospect. status: new | researching | qualified | contact |
    negotiating | won | lost | disqualified. owner is the platform (internal)
    — no org FK on purpose: this engine belongs to the HOUSE, not to users."""

    STATUSES = (
        ("new", "New"), ("researching", "Researching"), ("qualified", "Qualified"),
        ("contact", "Contacted"), ("negotiating", "Negotiating"),
        ("won", "Won"), ("lost", "Lost"), ("disqualified", "Disqualified"),
    )
    SOURCES = (("hunt", "Autonomous hunt"), ("manual", "Operator"), ("inbound", "Inbound"))

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    business_name = models.CharField(max_length=200)
    domain = models.CharField(max_length=200, blank=True, default="")
    contact_name = models.CharField(max_length=120, blank=True, default="")
    contact_email = models.EmailField(blank=True, default="")
    contact_phone = models.CharField(max_length=40, blank=True, default="")
    segment = models.CharField(max_length=80, blank=True, default="")  # salon, clinic, ...
    region = models.CharField(max_length=80, blank=True, default="")
    status = models.CharField(max_length=16, choices=STATUSES, default="new", db_index=True)
    source = models.CharField(max_length=12, choices=SOURCES, default="hunt")
    fit_score = models.PositiveSmallIntegerField(default=0)  # 0..100 reasoner-assessed
    est_monthly_value = models.PositiveIntegerField(default=0)  # USD
    pain_points = models.JSONField(default=list, blank=True)
    research_json = models.JSONField(default=dict, blank=True)  # deep-research dump
    next_action_at = models.DateTimeField(null=True, blank=True)
    assigned_operator = models.ForeignKey("accounts.User", null=True, blank=True,
                                          on_delete=models.SET_NULL, related_name="cc_leads")

    class Meta:
        db_table = "cc_lead"
        ordering = ("-fit_score", "-updated_at")
        indexes = [models.Index(fields=["status", "-fit_score"], name="cc_lead_status_fit_idx")]

    def __str__(self) -> str:
        return f"{self.business_name} ({self.status}, fit={self.fit_score})"


class CcDeal(TimeStamps):
    """Negotiation + close state for one lead. value is the agreed monthly
    contract (USD minor units)."""

    STAGES = (
        ("contact", "Contact"), ("qualified", "Qualified"), ("proposal", "Proposal"),
        ("negotiating", "Negotiating"), ("verbal", "Verbal yes"),
        ("closed_won", "Closed won"), ("closed_lost", "Closed lost"),
    )
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    lead = models.OneToOneField(CrmLead, on_delete=models.CASCADE, related_name="deal")
    stage = models.CharField(max_length=16, choices=STAGES, default="contact", db_index=True)
    value_monthly = models.PositiveIntegerField(default=0)  # USD cents-free integer dollars
    commission_pct = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    notes = models.JSONField(default=list, blank=True)  # negotiation log entries
    won_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "cc_deal"

    def __str__(self) -> str:
        return f"deal {self.lead.business_name}: {self.stage} (${self.value_monthly}/mo)"


class CcRun(TimeStamps):
    """One autonomous run. kind: hunt | research | negotiate | close_check |
    voice_draft. The reasoner's plan + outcome are persisted for audit and
    so operators can supervise the agent's behaviour."""

    KINDS = (("hunt", "Lead hunt"), ("research", "Deep research"),
             ("negotiate", "Negotiation"), ("close_check", "Close readiness"),
             ("voice_draft", "Voice script draft"),
             ("linkedin_research", "LinkedIn research"),
             ("linkedin_topic", "LinkedIn daily topic"),
             ("profile_audit", "LinkedIn profile audit"))
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=20, choices=KINDS, db_index=True)
    lead = models.ForeignKey(CrmLead, null=True, blank=True, on_delete=models.CASCADE,
                             related_name="runs")
    prompt_tokens = models.PositiveIntegerField(default=0)
    completion_tokens = models.PositiveIntegerField(default=0)
    plan = models.JSONField(default=dict, blank=True)     # reasoner reasoning digest
    outcome = models.JSONField(default=dict, blank=True)  # structured result
    status = models.CharField(max_length=12, default="ok")  # ok | failed
    error = models.TextField(blank=True, default="")
    duration_ms = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "cc_run"
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.kind} run ({self.status})"


# ======================================================================================
# Close-pipeline schema (psych → persuasion → draft → review → deliver, voice,
# operator SDK). This is the model set the services package and its offline
# test-suite are written against; the hunt/negotiate engine above (CrmLead /
# CcDeal / CcRun) stays untouched and remains the reasoner's hunting ground.
# ======================================================================================

class CC_Lead(TimeStamps):
    """A close-pipeline prospect. stage: new → researched → qualified →
    profiled → contacted → negotiating → won / lost."""

    STAGES = (
        ("new", "New"), ("researched", "Researched"), ("qualified", "Qualified"),
        ("profiled", "Profiled"), ("contacted", "Contacted"),
        ("negotiating", "Negotiating"), ("won", "Won"), ("lost", "Lost"),
        ("disqualified", "Disqualified"),
    )
    SOURCES = (("manual", "Operator"), ("scout", "Lead Scout"), ("signal", "Signal"),
               ("inbound", "Inbound"))
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.CharField(max_length=200)
    domain = models.CharField(max_length=200, blank=True, default="")
    contact_name = models.CharField(max_length=120, blank=True, default="")
    contact_email = models.EmailField(blank=True, default="")
    profile_url = models.CharField(max_length=500, blank=True, default="")
    research_notes = models.TextField(blank=True, default="")
    research_md = models.TextField(blank=True, default="")  # crawled markdown digest
    stage = models.CharField(max_length=16, choices=STAGES, default="new", db_index=True)
    source = models.CharField(max_length=12, choices=SOURCES, default="manual")
    score = models.PositiveSmallIntegerField(default=0)  # scout qualification 0..100
    score_reasons = models.JSONField(default=dict, blank=True)
    signal_strength = models.PositiveSmallIntegerField(default=0)  # 0..3 corroborations
    psych_state = models.JSONField(default=dict, blank=True)
    intent_score = models.PositiveSmallIntegerField(default=0)  # 0..100
    last_contacted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "cc_pipeline_lead"
        ordering = ("-updated_at",)

    def __str__(self) -> str:
        return f"{self.company} ({self.stage})"


class CC_Conversation(TimeStamps):
    """One communication thread (email / chat / voice) with a lead."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    lead = models.ForeignKey(CC_Lead, on_delete=models.CASCADE,
                             related_name="conversations")
    channel = models.CharField(max_length=16, default="email")

    class Meta:
        db_table = "cc_conversation"

    def __str__(self) -> str:
        return f"{self.lead.company}/{self.channel}"


class CC_Message(TimeStamps):
    """A single inbound or outbound message in a conversation."""

    DIRECTIONS = (("in", "Inbound"), ("out", "Outbound"))
    STATUSES = (("draft", "Draft"), ("ready", "Ready"), ("sent", "Sent"),
                ("failed", "Failed"))

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    conversation = models.ForeignKey(CC_Conversation, on_delete=models.CASCADE,
                                     related_name="messages")
    direction = models.CharField(max_length=4, choices=DIRECTIONS, default="out")
    status = models.CharField(max_length=10, choices=STATUSES, default="draft")
    channel = models.CharField(max_length=16, default="email")
    subject = models.CharField(max_length=200, blank=True, default="")
    body = models.TextField(blank=True, default="")
    rationale = models.TextField(blank=True, default="")   # psych + persuasion trace
    model_used = models.CharField(max_length=80, blank=True, default="")

    class Meta:
        db_table = "cc_message"
        ordering = ("created_at",)

    def __str__(self) -> str:
        return f"{self.direction} {self.channel}: {self.subject[:40]}"


class CC_PsychMetrics(TimeStamps):
    """One Sales-Psychologist snapshot for a lead (VADER/TextBlob + intent
    taxonomy + Cialdini plan)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    lead = models.ForeignKey(CC_Lead, on_delete=models.CASCADE,
                             related_name="psych_metrics")
    texts_analyzed = models.PositiveIntegerField(default=0)
    sentiment_compound = models.FloatField(default=0.0)
    sentiment_pos = models.FloatField(default=0.0)
    sentiment_neu = models.FloatField(default=0.0)
    sentiment_neg = models.FloatField(default=0.0)
    polarity = models.FloatField(default=0.0)
    subjectivity = models.FloatField(default=0.0)
    engine = models.CharField(max_length=32, blank=True, default="")
    intents = models.JSONField(default=dict, blank=True)
    primary_intent = models.CharField(max_length=32, default="information")
    urgency_index = models.PositiveSmallIntegerField(default=0)
    trust_index = models.PositiveSmallIntegerField(default=50)
    authority_index = models.PositiveSmallIntegerField(default=50)
    price_sensitivity = models.PositiveSmallIntegerField(default=50)
    persuasion_plan = models.JSONField(default=dict, blank=True)
    notes = models.TextField(blank=True, default="")

    class Meta:
        db_table = "cc_psych_metrics"
        ordering = ("-created_at",)

    @classmethod
    def latest_for(cls, lead) -> "CC_PsychMetrics | None":
        return cls.objects.filter(lead=lead).order_by("-created_at").first()

    def __str__(self) -> str:
        return f"psych {self.lead.company}: {self.primary_intent}"


class CC_VoiceProfile(TimeStamps):
    """Registered voice-clone identity (Coqui XTTS v2 reference samples)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    language = models.CharField(max_length=8, default="en")
    engine = models.CharField(max_length=12, default="xtts")  # xtts | espeak | tone
    status = models.CharField(max_length=20, default="pending_samples")
    sample_paths = models.JSONField(default=list, blank=True)
    biometrics_in_vault = models.BooleanField(default=False)
    notes = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        db_table = "cc_voice_profile"

    def __str__(self) -> str:
        return f"voice {self.name} ({self.engine}/{self.status})"


class CC_VoiceMessage(TimeStamps):
    """One synthesis job + its produced audio artifact (auditable)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    profile = models.ForeignKey(CC_VoiceProfile, on_delete=models.CASCADE,
                                related_name="messages")
    text = models.TextField()
    status = models.CharField(max_length=10, default="queued")  # queued|done|failed
    engine_used = models.CharField(max_length=12, blank=True, default="")
    file_path = models.CharField(max_length=400, blank=True, default="")
    duration_seconds = models.FloatField(default=0.0)
    sample_rate = models.PositiveIntegerField(default=0)
    error = models.TextField(blank=True, default="")

    class Meta:
        db_table = "cc_voice_message"

    def __str__(self) -> str:
        return f"voice {self.id} ({self.status})"


class CC_PipelineRun(TimeStamps):
    """One orchestrated close-pipeline execution (LangGraph or fallback)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    lead = models.ForeignKey(CC_Lead, on_delete=models.CASCADE,
                             related_name="pipeline_runs")
    options = models.JSONField(default=dict, blank=True)
    state = models.JSONField(default=dict, blank=True)
    degraded = models.JSONField(default=dict, blank=True)
    engine = models.CharField(max_length=24, default="")
    stages_completed = models.PositiveSmallIntegerField(default=0)
    status = models.CharField(max_length=10, default="running")  # running|done|failed
    error = models.TextField(blank=True, default="")
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "cc_pipeline_run"
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"pipeline {self.lead.company}: {self.status}"


class CC_OperatorSession(TimeStamps):
    """One sandboxed desktop-automation session (Operator SDK)."""

    STATUSES = (("active", "Active"), ("closed", "Closed"), ("killed", "Killed"))

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    goal = models.CharField(max_length=300, blank=True, default="")
    operator = models.ForeignKey("accounts.User", null=True, blank=True,
                                 on_delete=models.SET_NULL, related_name="cc_operator_sessions")
    budget = models.PositiveSmallIntegerField(default=30)
    actions_used = models.PositiveSmallIntegerField(default=0)
    bounds = models.JSONField(default=dict, blank=True)
    observations = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=8, choices=STATUSES, default="active")
    closed_reason = models.CharField(max_length=200, blank=True, default="")

    class Meta:
        db_table = "cc_operator_session"

    def __str__(self) -> str:
        return f"operator {self.id} ({self.status})"


class CC_OperatorAction(TimeStamps):
    """Audit row for one operator action (allowlisted, clamped, budgeted)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    session = models.ForeignKey(CC_OperatorSession, on_delete=models.CASCADE,
                                related_name="actions")
    action = models.CharField(max_length=24)
    args = models.JSONField(default=dict, blank=True)
    ok = models.BooleanField(default=True)
    result = models.CharField(max_length=200, blank=True, default="")

    class Meta:
        db_table = "cc_operator_action"
        ordering = ("created_at",)

    def __str__(self) -> str:
        return f"{self.action} ({'ok' if self.ok else 'rejected'})"


# Import-compatibility aliases (the services package + tests use the CC_ names).
CC_Deal = CcDeal
CC_Vault = CcVault
CC_Run = CcRun
