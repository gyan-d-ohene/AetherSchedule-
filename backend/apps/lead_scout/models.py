"""Lead Scout models — discovery sources, inbound signals and pipeline runs.

The Scout's own tables are bookkeeping only; the actual lead records live in
``apps.customer_close`` (CC_Lead) so the whole funnel reads from one place.
"""
from __future__ import annotations

import uuid

from django.db import models

from aether_shared.utils import utcnow

from apps.customer_close.models import CC_Lead


class TimeStamps(models.Model):
    created_at = models.DateTimeField(default=utcnow, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class ScoutSource(TimeStamps):
    """A configured external discovery source.

    kind:
      tavily       — Tavily AI-optimized search (TAVILY_API_KEY)
      firecrawl    — Firecrawl site crawl / /v1/search (FIRECRAWL_API_KEY)
      deeprsearch  — OpenDeepSearch multi-step research agent
      social       — NAPALM / Inspyder ethical public-profile harvest
      manual       — operator-entered query, no external calls
    """

    KINDS = (
        ("tavily", "Tavily search"),
        ("firecrawl", "Firecrawl crawl"),
        ("deeprsearch", "OpenDeepSearch"),
        ("social", "Social harvest"),
        ("manual", "Manual query"),
    )
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120, unique=True)
    kind = models.CharField(max_length=16, choices=KINDS, default="tavily", db_index=True)
    query = models.CharField(max_length=400, help_text="Search query / seed URL / profile seed.")
    enabled = models.BooleanField(default=True, db_index=True)
    cadence_minutes = models.PositiveIntegerField(
        default=3600, help_text="Minimum minutes between scheduled runs.")
    limit = models.PositiveSmallIntegerField(default=10, help_text="Max candidates per run.")
    icp_keywords = models.JSONField(
        default=list, blank=True,
        help_text='Ideal-customer-profile keywords, e.g. ["clinic", "dental", "multi-location"].')
    config = models.JSONField(default=dict, blank=True, help_text="Adapter-specific options.")
    last_run_at = models.DateTimeField(null=True, blank=True)
    total_leads_found = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("-updated_at",)

    def __str__(self) -> str:
        return f"{self.name} ({self.kind})"


class ScoutSignal(TimeStamps):
    """One inbound buying signal: form fill, webhook ping, email, mention…

    Signals are raw evidence. Intake parses them into CC_Lead rows (when they
    carry enough identity) and always bumps the matched lead's intent score.
    """

    KINDS = (
        ("form", "Form submission"),
        ("webhook", "Webhook"),
        ("email", "Inbound email"),
        ("mention", "Social / web mention"),
        ("manual", "Manual entry"),
    )
    STATUSES = (
        ("new", "New"),
        ("matched", "Matched to lead"),
        ("stored", "Stored (not enough identity)"),
        ("discarded", "Discarded"),
    )
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=12, choices=KINDS, default="webhook", db_index=True)
    source = models.CharField(max_length=120, blank=True, default="")
    payload = models.JSONField(default=dict, blank=True)
    company = models.CharField(max_length=200, blank=True, default="")
    contact_name = models.CharField(max_length=120, blank=True, default="")
    contact_email = models.EmailField(blank=True, default="")
    domain = models.CharField(max_length=200, blank=True, default="", db_index=True)
    status = models.CharField(max_length=12, choices=STATUSES, default="new", db_index=True)
    lead = models.ForeignKey(CC_Lead, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="scout_signals")
    note = models.TextField(blank=True, default="")

    class Meta:
        ordering = ("-created_at",)
        indexes = [models.Index(fields=["status", "-created_at"])]

    def __str__(self) -> str:
        return f"{self.kind}:{self.company or self.domain or self.id}"


class ScoutRun(TimeStamps):
    """One execution of the hunter pipeline (manual, scheduled or signal-borne)."""

    TRIGGERS = (
        ("manual", "Manual"),
        ("scheduled", "Scheduled sweep"),
        ("signal", "Signal-triggered"),
    )
    STATUSES = (
        ("running", "Running"),
        ("done", "Done"),
        ("failed", "Failed"),
    )
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.ForeignKey(ScoutSource, null=True, blank=True, on_delete=models.SET_NULL,
                               related_name="runs")
    trigger = models.CharField(max_length=12, choices=TRIGGERS, default="manual")
    status = models.CharField(max_length=12, choices=STATUSES, default="running", db_index=True)
    query = models.CharField(max_length=400, blank=True, default="")
    candidates_found = models.PositiveIntegerField(default=0)
    leads_created = models.PositiveIntegerField(default=0)
    leads_updated = models.PositiveIntegerField(default=0)
    qualified = models.PositiveIntegerField(default=0)
    # stage log: [{stage, status, adapter, detail, ms}] — one entry per stage,
    # including the stages that degraded (the pipeline keeps going regardless).
    stage_log = models.JSONField(default=list, blank=True)
    error = models.TextField(blank=True, default="")
    started_at = models.DateTimeField(default=utcnow)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-started_at",)
        indexes = [models.Index(fields=["status", "-started_at"])]

    def __str__(self) -> str:
        return f"run {self.id} ({self.status})"

    def log_stage(self, stage: str, status: str, detail: str = "", adapter: str = "",
                  ms: int = 0) -> None:
        self.stage_log = list(self.stage_log) + [{
            "stage": stage, "status": status, "adapter": adapter,
            "detail": str(detail)[:500], "ms": ms,
        }]
        self.save(update_fields=["stage_log", "updated_at"])
