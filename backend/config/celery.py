"""Celery application — background jobs and periodic scheduling.

Tasks live next to the app that owns the domain:
  apps.accounts.tasks, apps.scheduling.tasks, apps.platform.tasks
Periodic schedule is defined in config.celery:beat_schedule.
"""
from __future__ import annotations

import os

from celery import Celery
from celery.schedules import crontab

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("aether")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

app.conf.beat_schedule = {
    "process-outbox": {
        "task": "platform.process_outbox",
        "schedule": 30.0,
    },
    "hold-expiry-sweep": {
        "task": "scheduling.hold_expiry_sweep",
        "schedule": 60.0,
    },
    "waitlist-sweep": {
        "task": "scheduling.waitlist_sweep",
        "schedule": 300.0,
    },
    "booking-reminders": {
        "task": "scheduling.booking_reminders",
        "schedule": 600.0,
    },
    "series-expand": {
        "task": "scheduling.series_expand",
        "schedule": crontab(hour=3, minute=10),
    },
    "purge-soft-deleted": {
        "task": "platform.purge_soft_deleted",
        "schedule": crontab(hour=3, minute=30),
    },
    "cleanup-expired-sessions": {
        "task": "accounts.cleanup_expired_sessions",
        "schedule": crontab(hour=4, minute=0),
    },
    "anomaly-scan": {
        "task": "platform.anomaly_scan",
        "schedule": crontab(minute=0),
    },
    "scheduled-reports-runner": {
        "task": "platform.scheduled_reports_runner",
        "schedule": 300.0,
    },
    # --- platform evolution queues ---------------------------------------------------
    "support-email-poll": {
        "task": "support.poll_email",
        "schedule": 60.0,
    },
    "support-escalation-sweep": {
        "task": "support.follow_up_escalations",
        "schedule": 900.0,
    },
    "billing-credit-expiry": {
        "task": "billing.expire_credits",
        "schedule": 300.0,
    },
    "billing-usage-digest": {
        "task": "billing.daily_usage_digest",
        "schedule": crontab(minute=5),
    },
    "cc-research-queue": {
        "task": "cc.research_queue",
        "schedule": crontab(minute=15),
    },
    "marketplace-escrow-release": {
        "task": "marketplace.release_escrow",
        "schedule": crontab(hour=2, minute=20),
    },
    "aether-x-autonomous": {
        "task": "platform.aether_x_autonomous",
        "schedule": 900.0,
    },
    "poll-consensus-sweep": {
        "task": "platform.poll_consensus_sweep",
        "schedule": 120.0,
    },
    # --- Runtime configuration control plane ---
    "envcontrol-midnight-rotation-sweep": {
        "task": "envcontrol.midnight_rotation_sweep",
        "schedule": 60.0,  # per-user: rotate ONLY users whose verified local 00:00 just passed
    },
    "envcontrol-expire-grace-windows": {
        "task": "envcontrol.expire_grace_windows",
        "schedule": 300.0,
    },
    # --- v3.3 aether 2050 (AI-proof layer) ---
    "a2050-superposition-sweep": {
        "task": "aether2050.superposition_sweep",
        "schedule": 60.0,  # observe_before passed: auto-collapse or expire
    },
    "a2050-freeze-expiry-sweep": {
        "task": "aether2050.freeze_expiry_sweep",
        "schedule": 60.0,
    },
    "a2050-lottery-draw-sweep": {
        "task": "aether2050.lottery_draw_sweep",
        "schedule": 60.0,
    },
    "a2050-intent-sweep": {
        "task": "aether2050.intent_sweep",
        "schedule": 300.0,
    },
    "a2050-negotiation-sweep": {
        "task": "aether2050.negotiation_sweep",
        "schedule": 300.0,  # expiry + escrow refunds
    },
    "a2050-trust-rescore": {
        "task": "aether2050.trust_rescore",
        "schedule": 3600.0,
    },
    # --- v3.2 developer platform ---
    "devplatform-usage-flush": {
        "task": "devplatform.usage_flush",
        "schedule": 300.0,  # Redis metering counters -> hourly rollups
    },
    "devplatform-quota-alerts": {
        "task": "devplatform.quota_alerts_sweep",
        "schedule": 600.0,  # 80%/100% alerts + quota.exceeded events
    },
    "devplatform-trial-sweep": {
        "task": "devplatform.trial_sweep",
        "schedule": 3600.0,  # trial keys -> auto-downgrade
    },
    "devplatform-anomaly-scan": {
        "task": "devplatform.anomaly_scan_keys",
        "schedule": 3600.0,  # leaked keys / volume spikes / error storms
    },
    "devplatform-uptime-sample": {
        "task": "devplatform.uptime_sample",
        "schedule": 300.0,  # internal probes -> uptime history
    },
    "devplatform-hold-expiry": {
        "task": "devplatform.hold_expiry_sweep",
        "schedule": 60.0,  # logical expiry of dev slot holds
    },
    "devplatform-daily-rollups": {
        "task": "devplatform.daily_rollups",
        "schedule": crontab(hour=2, minute=15),  # app analytics + overage periods
    },
    "devplatform-event-schema-sync": {
        "task": "devplatform.sync_event_schemas",
        "schedule": crontab(hour=4, minute=40),
    },
    "devplatform-request-log-retention": {
        "task": "devplatform.request_log_retention",
        "schedule": crontab(hour=3, minute=50),  # plan-based retention purge
    },
    # --- v4 security maintenance ---
    "security-jwt-key-rotation": {
        "task": "devplatform.rotate_jwt_signing_keys",
        "schedule": crontab(hour=3, minute=10),  # retire 30d-old keys, revoke 90d-old
    },
    "security-user-audit-retention": {
        "task": "platform.prune_user_audit_events",
        "schedule": crontab(hour=3, minute=30),  # per-tenant retention policy
    },
    # --- v5 mobile app maintenance ---
    "mobile-story-purge": {
        "task": "mobile.purge_expired_stories",
        "schedule": crontab(minute=15),  # hourly: stories expire after 24h
    },
    "mobile-feed-maintenance": {
        "task": "mobile.feed_maintenance",
        "schedule": crontab(hour=4, minute=20),  # daily: prune old feed impressions
    },
    # --- Growth Engine (Self-Driving Profile, radar, predictive, outcome) ---
    "growth-daily-topics": {
        "task": "growth.daily_topics",
        "schedule": crontab(minute=25, hour="*"),  # hourly sweep; per-org topic_hour_utc
    },
    "growth-radar-sweep": {
        "task": "growth.radar_sweep",
        "schedule": crontab(hour=6, minute=40),  # daily competitor digest
    },
    "growth-predictive-rebuild": {
        "task": "growth.predictive_rebuild",
        "schedule": crontab(minute=45),  # hourly: relearn slots + reschedule topics
    },
    "growth-profile-audits": {
        "task": "growth.profile_audits",
        "schedule": crontab(hour=5, minute=20, day_of_week="sat"),  # weekly audit sweep
    },
    "growth-outcome-rollup": {
        "task": "growth.outcome_rollup",
        "schedule": crontab(hour=5, minute=5, day_of_week="mon"),  # weekly revenue narrative
    },
    # --- Customer Close × LinkedIn (house growth, internal) ---
    "cc-linkedin-daily-topic": {
        "task": "cc.linkedin_daily_topic",
        "schedule": crontab(hour=6, minute=30),  # the house account's daily post
    },
    "cc-linkedin-profile-audit": {
        "task": "cc.linkedin_profile_audit",
        "schedule": crontab(hour=6, minute=50, day_of_week="sun"),  # weekly house audit
    },
    "cc-linkedin-research-queue": {
        "task": "cc.linkedin_research_queue",
        "schedule": crontab(minute=35),  # hourly: enrich queued leads
    },
    # --- Support handoff: keep the one-tap queue ready ---
    "support-handoff-suggestions": {
        "task": "support.handoff_suggestion_sweep",
        "schedule": crontab(minute="10,25,40,55"),  # every 15 minutes
    },
}
