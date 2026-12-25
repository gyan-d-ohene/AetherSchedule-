"""Support automation suite — data models.

Three specialised bots (email, WhatsApp, voice) share ONE DeepSeek client
and ONE unified memory: every conversation lands in SupportTicket /
SupportMessage regardless of channel, so context is shared across channels
via the database (Directive 2). DeliveryLog gives per-message auditability.

  SupportTicket    a customer conversation (channel: email|whatsapp|voice|web)
  SupportMessage   one turn in the ticket (human or bot, any channel)
  DeliveryLog      every outbound send (channel, provider, ok, ticket ref)
  BotRunLog        background bot cycles (imap poll, webhook, call)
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


class SupportTicket(TimeStamps):
    """Unified cross-channel support memory. status: new | in_progress |
    waiting_customer | resolved | escalated. priority: low|normal|high|urgent."""

    CHANNELS = (("email", "Email"), ("whatsapp", "WhatsApp"), ("voice", "Voice call"),
                ("web", "Web"))
    STATUSES = (("new", "New"), ("in_progress", "In progress"), ("waiting_customer", "Waiting customer"),
                ("resolved", "Resolved"), ("escalated", "Escalated"))
    PRIORITIES = (("low", "Low"), ("normal", "Normal"), ("high", "High"), ("urgent", "Urgent"))

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    reference = models.CharField(max_length=20, unique=True)
    channel = models.CharField(max_length=12, choices=CHANNELS, db_index=True)
    subject = models.CharField(max_length=200, blank=True, default="")
    status = models.CharField(max_length=16, choices=STATUSES, default="new", db_index=True)
    priority = models.CharField(max_length=8, choices=PRIORITIES, default="normal")

    requester_name = models.CharField(max_length=120, blank=True, default="")
    requester_email = models.EmailField(blank=True, default="")
    requester_phone = models.CharField(max_length=40, blank=True, default="")
    org = models.ForeignKey("orgs.Organization", null=True, blank=True,
                            on_delete=models.SET_NULL, related_name="support_tickets")
    assigned_operator = models.ForeignKey("accounts.User", null=True, blank=True,
                                          on_delete=models.SET_NULL,
                                          related_name="support_assignments")

    intent = models.CharField(max_length=40, blank=True, default="")   # classified by DeepSeek
    sentiment = models.CharField(max_length=16, blank=True, default="")
    ai_handled = models.BooleanField(default=False)                    # closed end-to-end by a bot
    escalated = models.BooleanField(default=False)
    external_ref = models.CharField(max_length=120, blank=True, default="", db_index=True,
                                    help_text="IMAP message-id / WA chat id / Twilio call sid")
    last_activity_at = models.DateTimeField(default=utcnow, db_index=True)

    # --- AI → human handoff (One-inbox Human Handoff) ----------------------
    HANDOFF_STATUSES = (("none", "AI handling"), ("flagged", "Flagged for human"),
                        ("claimed", "Human claimed"), ("resolved", "Human resolved"))
    needs_human = models.BooleanField(default=False, db_index=True)
    handoff_status = models.CharField(max_length=12, choices=HANDOFF_STATUSES,
                                      default="none", db_index=True)
    handoff_reason = models.CharField(max_length=200, blank=True, default="")
    handoff_by = models.ForeignKey("accounts.User", null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name="support_handoffs")
    handoff_claimed_at = models.DateTimeField(null=True, blank=True)
    suggested_reply = models.TextField(blank=True, default="",
                                       help_text="AI-suggested reply for the one-tap send.")
    suggested_reply_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "support_ticket"
        ordering = ("-last_activity_at",)
        indexes = [models.Index(fields=["channel", "status"], name="support_ticket_ch_st_idx")]

    def __str__(self) -> str:
        return f"{self.reference} [{self.channel}] {self.subject or self.requester_email}"

    def save(self, *args, **kwargs):
        if not self.reference:
            import secrets

            self.reference = f"TK-{secrets.token_hex(4).upper()}"
        self.last_activity_at = utcnow()
        super().save(*args, **kwargs)


class SupportMessage(TimeStamps):
    ROLES = (("customer", "Customer"), ("bot", "Bot"), ("operator", "Operator"),
             ("system", "System"))

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    ticket = models.ForeignKey(SupportTicket, on_delete=models.CASCADE, related_name="messages")
    role = models.CharField(max_length=10, choices=ROLES)
    channel = models.CharField(max_length=12, choices=SupportTicket.CHANNELS)
    body = models.TextField()
    external_ref = models.CharField(max_length=120, blank=True, default="")
    meta = models.JSONField(default=dict, blank=True)  # model, tokens, stt/tts details…

    class Meta:
        db_table = "support_message"
        ordering = ("created_at",)

    def __str__(self) -> str:
        return f"{self.role}@{self.channel}: {self.body[:40]}"


class DeliveryLog(TimeStamps):
    """One row per outbound send across ALL channels (Directive 8: every
    delivery is logged for auditability)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    ticket = models.ForeignKey(SupportTicket, null=True, blank=True,
                               on_delete=models.SET_NULL, related_name="deliveries")
    channel = models.CharField(max_length=12)
    provider = models.CharField(max_length=32, blank=True, default="")
    destination = models.CharField(max_length=200, blank=True, default="")
    subject = models.CharField(max_length=200, blank=True, default="")
    ok = models.BooleanField(default=False)
    detail = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(default=utcnow, db_index=True)

    class Meta:
        db_table = "support_delivery_log"
        ordering = ("-created_at",)


class BotRunLog(TimeStamps):
    """Background bot cycle log (imap poll, whatsapp webhook, voice call)."""

    BOTS = (("email", "Email bot"), ("whatsapp", "WhatsApp bot"), ("voice", "Voice bot"))
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    bot = models.CharField(max_length=12, choices=BOTS)
    action = models.CharField(max_length=40)            # poll | classify | reply | transcribe …
    ok = models.BooleanField(default=True)
    processed = models.PositiveIntegerField(default=0)
    detail = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(default=utcnow, db_index=True)

    class Meta:
        db_table = "support_bot_run_log"
        ordering = ("-created_at",)
