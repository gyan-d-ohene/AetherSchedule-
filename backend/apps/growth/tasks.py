"""Growth Engine Celery tasks — the Self-Driving Profile heartbeat."""
from __future__ import annotations

import logging

from config.celery import app

log = logging.getLogger("aether.growth.tasks")


@app.task(name="growth.daily_topics")
def daily_topics(hour_utc: int | None = None) -> dict:
    """Generate topic packs for every org whose automation is ON and whose
    topic_hour matches (or when called with an explicit hour)."""
    from apps.growth import gating, topics as topics_svc
    from apps.growth.models import GrowthSettings
    from apps.billing.tiers import UpgradeRequired

    results = {"generated": 0, "errors": 0}
    qs = GrowthSettings.objects.filter(auto_topics=True)
    for settings in qs.select_related("org"):
        if hour_utc is not None and settings.topic_hour_utc != hour_utc:
            continue
        try:
            items = topics_svc.generate_daily_topics(settings.org)
            results["generated"] += len(items)
            if settings.auto_publish:
                auto_publish_approved.delay(str(settings.org.id))
        except UpgradeRequired:
            settings.auto_topics = False  # tier lost the feature — switch off, don't spam
            settings.save(update_fields=["auto_topics", "updated_at"])
        except Exception:  # noqa: BLE001
            results["errors"] += 1
            log.exception("daily topics failed org=%s", settings.org_id)
    return results


@app.task(name="growth.auto_publish")
def auto_publish_approved(org_id: str) -> int:
    """Publish approved topics (scheduled slot reached or overdue) to the
    org's enabled channels. LinkedIn publishes directly; mobile topics stay
    as approved caption drafts attached to the business's next post."""
    from apps.growth import gating, topics as topics_svc
    from apps.growth.models import DailyTopic
    from aether_shared.utils import utcnow

    from apps.orgs.models import Organization

    org = Organization.objects.filter(id=org_id).first()
    if not org:
        return 0
    channels = gating.settings_for_org(org).channels or ["linkedin"]
    published = 0
    due = DailyTopic.objects.filter(org=org, status__in=("approved", "scheduled")).order_by("slot")
    for topic in due:
        try:
            if "linkedin" in channels and topic.platform in ("linkedin", "both"):
                topics_svc.publish_to_linkedin(org, topic)
                published += 1
            elif topic.scheduled_at and topic.scheduled_at <= utcnow():
                topic.status = "approved"  # slot reached; caption ready for the next video
                topic.save(update_fields=["status", "updated_at"])
        except Exception:  # noqa: BLE001
            log.exception("auto publish failed topic=%s", topic.id)
    return published


@app.task(name="growth.profile_audits")
def profile_audits() -> dict:
    """Weekly audit sweep for orgs with auto_audits ON (weekly cadence; the
    tier quota caps Dominance at 4/month anyway)."""
    from datetime import timedelta

    from aether_shared.utils import utcnow

    from apps.growth import audits as audits_svc, gating
    from apps.growth.models import GrowthSettings

    done, skipped = 0, 0
    for settings in GrowthSettings.objects.filter(auto_audits=True).select_related("org"):
        if settings.last_audit_at and settings.last_audit_at > utcnow() - timedelta(days=7):
            skipped += 1
            continue
        try:
            audits_svc.run_profile_audit(settings.org, kind="mobile")
            done += 1
        except Exception:  # noqa: BLE001
            skipped += 1
            log.exception("audit sweep failed org=%s", settings.org_id)
    return {"audited": done, "skipped": skipped}


@app.task(name="growth.radar_sweep")
def radar_sweep() -> dict:
    """Daily radar digest for orgs with radar_enabled AND the entitlement."""
    from apps.growth import gating, radar
    from apps.growth.models import GrowthSettings

    ok, skipped = 0, 0
    for settings in GrowthSettings.objects.filter(radar_enabled=True).select_related("org"):
        if not (gating.feature(settings.org, "competitor_radar_rivals") or 0):
            skipped += 1
            continue
        try:
            radar.radar_digest(settings.org)
            ok += 1
        except Exception:  # noqa: BLE001
            skipped += 1
            log.exception("radar sweep failed org=%s", settings.org_id)
    return {"digests": ok, "skipped": skipped}


@app.task(name="growth.predictive_rebuild")
def predictive_rebuild() -> int:
    """Hourly: recompute engagement slots + re-schedule approved topics."""
    from apps.growth import gating, predictive
    from apps.growth.models import GrowthSettings

    total = 0
    for settings in GrowthSettings.objects.filter(predictive_enabled=True).select_related("org"):
        try:
            if gating.feature(settings.org, "predictive_scheduling"):
                predictive.rebuild_slots(settings.org)
                total += predictive.schedule_topics(settings.org)
        except Exception:  # noqa: BLE001
            log.exception("predictive rebuild failed org=%s", settings.org_id)
    return total


@app.task(name="growth.outcome_rollup")
def outcome_rollup() -> int:
    """Weekly narrative rollup for every org with any tracked links."""
    from apps.growth.models import OutcomeLink
    from apps.growth.outcome import weekly_rollup
    from apps.orgs.models import Organization

    org_ids = OutcomeLink.objects.values_list("org_id", flat=True).distinct()
    count = 0
    for oid in org_ids:
        org = Organization.objects.filter(id=oid).first()
        if org:
            try:
                weekly_rollup(org)
                count += 1
            except Exception:  # noqa: BLE001
                log.exception("outcome rollup failed org=%s", oid)
    return count
