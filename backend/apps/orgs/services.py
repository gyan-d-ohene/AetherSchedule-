"""Organization services: slugs, invitations, ownership transfer, data export."""
from __future__ import annotations

import secrets
from datetime import timedelta

from django.db import transaction

from aether_shared.constants import ROLE_PERMISSIONS
from aether_shared.utils import hash_token, new_token, slugify, utcnow

from apps.orgs.models import Membership, Organization, OrganizationInvitation, Team, TeamMembership
from core.audit import audit
from core.permissions import invalidate_role_cache


class OrgError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def unique_org_slug(base: str) -> str:
    candidate = slugify(base) or "org"
    while Organization.objects.filter(slug=candidate).exists():
        candidate = f"{slugify(base)}-{secrets.token_hex(2)}"
    return candidate


def unique_team_slug(org: Organization, base: str) -> str:
    candidate = slugify(base) or "team"
    while Team.objects.filter(org=org, slug=candidate, deleted_at__isnull=True).exists():
        candidate = f"{slugify(base)}-{secrets.token_hex(2)}"
    return candidate


def create_org(*, owner, name: str, slug_base: str | None = None, **extra) -> Organization:
    org = Organization.objects.create(
        name=name,
        slug=unique_org_slug(slug_base or name),
        owner=owner,
        **extra,
    )
    Membership.objects.get_or_create(org=org, user=owner, defaults={"role": "owner", "status": "active"})
    # every business immediately has a consumer-facing profile on the mobile
    # app (searchable, bookable) — this is what makes orgs app-native in V5
    from apps.mobile.services import ensure_business_profile

    ensure_business_profile(org)
    audit("org.created", actor_id=str(owner.id), org_id=str(org.id), target_type="org", target_id=str(org.id))
    return org


@transaction.atomic
def invite_member(*, org: Organization, email: str, role: str, invited_by, ttl_days: int = 7) -> OrganizationInvitation:
    if role not in ("org_admin", "team_manager", "member"):
        raise OrgError(400, "invalid_role", "Role must be org_admin, team_manager or member.")
    email = email.strip().lower()
    if Membership.objects.filter(org=org, user__email=email, status="active").exists():
        raise OrgError(409, "already_member", "This user is already a member.")
    raw = new_token(24)
    inv = OrganizationInvitation.objects.create(
        org=org, email=email, role=role, invited_by=invited_by,
        token_hash=hash_token(raw), expires_at=utcnow() + timedelta(days=ttl_days),
    )
    audit("member.invited", actor_id=str(invited_by.id), org_id=str(org.id),
          target_type="invitation", target_id=str(inv.id), metadata={"email": email, "role": role})
    inv.raw_token = raw
    return inv


def accept_invitation(raw_token: str, user) -> Membership:
    from core.mail import queue_email

    inv = OrganizationInvitation.objects.filter(token_hash=hash_token(raw_token)).select_related("org").first()
    if not inv:
        raise OrgError(404, "invalid_invitation", "Invitation not found.")
    if inv.accepted_at or inv.declined_at:
        raise OrgError(409, "invitation_used", "This invitation was already used.")
    if inv.expires_at < utcnow():
        raise OrgError(410, "invitation_expired", "This invitation has expired.")
    membership, created = Membership.objects.get_or_create(
        org=inv.org, user=user, defaults={"role": inv.role, "status": "active"}
    )
    if not created and membership.status != "active":
        # re-invited former member: reactivate with the invited role
        membership.role = inv.role
        membership.status = "active"
        membership.save(update_fields=["role", "status"])
    inv.accepted_at = utcnow()
    inv.save(update_fields=["accepted_at"])
    audit("member.joined", actor_id=str(user.id), org_id=str(inv.org.id), target_type="membership", target_id=str(membership.id))
    queue_email(key="welcome_sequence", to_email=user.email,
                context={"name": user.display_name or user.full_name or user.email}, locale=user.language,
                user_id=str(user.id))
    return membership


@transaction.atomic
def transfer_ownership(org: Organization, new_owner, actor) -> None:
    Membership.objects.filter(org=org, role="owner").update(role="org_admin")
    Membership.objects.filter(org=org, user=new_owner).update(role="owner")
    org.owner = new_owner
    org.save(update_fields=["owner"])
    invalidate_role_cache(str(org.id))
    audit("org.owner_transferred", actor_id=str(actor.id), org_id=str(org.id),
          target_type="org", target_id=str(org.id), metadata={"new_owner": str(new_owner.id)})


@transaction.atomic
def set_member_role(org: Organization, membership: Membership, role: str, actor) -> None:
    if role not in ROLE_PERMISSIONS and not role.startswith("custom:"):
        raise OrgError(400, "invalid_role", "Unknown role.")
    if membership.role == "owner":
        raise OrgError(400, "owner_immutable", "Transfer ownership instead of editing the owner role.")
    membership.role = role
    membership.save(update_fields=["role"])
    invalidate_role_cache(str(org.id), role)
    audit("member.role_changed", actor_id=str(actor.id), org_id=str(org.id),
          target_type="membership", target_id=str(membership.id), metadata={"role": role})


def org_export(org: Organization) -> dict:
    """GDPR-style full org export."""
    from apps.scheduling.models import Booking, EventType, Resource
    from apps.platform.models import AuditLog

    return {
        "organization": {
            "name": org.name, "slug": org.slug, "plan": "standard",
            "created_at": org.created_at.isoformat(), "currency": org.currency,
            "default_timezone": org.default_timezone,
        },
        "members": [
            {"email": m.user.email, "role": m.role, "joined_at": m.joined_at.isoformat()}
            for m in Membership.objects.filter(org=org).select_related("user")
        ],
        "teams": [
            {"name": t.name, "slug": t.slug}
            for t in Team.objects.filter(org=org, deleted_at__isnull=True)
        ],
        "event_types": [
            {"name": e.name, "slug": e.slug, "duration_minutes": e.duration_minutes,
             "capacity": e.capacity, "visibility": e.visibility}
            for e in EventType.objects.filter(org=org, deleted_at__isnull=True)
        ],
        "bookings": [
            {"event_type": b.event_type.name, "starts_at": b.starts_at.isoformat(),
             "status": b.status, "attendee_email": b.attendee_email}
            for b in Booking.objects.filter(org=org).select_related("event_type")[:5000]
        ],
        "resources": [
            {"name": r.name, "type": r.type} for r in Resource.objects.filter(org=org, deleted_at__isnull=True)
        ],
        "audit_log_count": AuditLog.objects.filter(org=org).count(),
        "exported_at": utcnow().isoformat(),
    }


def prune_expired_data(org: Organization) -> dict:
    """Apply the org's retention policy to the audit trails.

    audit_retention_days governs the org's AuditLog trail; data_retention_days
    governs the UserAuditEvent stream of the org's active members (0 = keep
    forever). Returns the deleted-row counts so the retention task can log
    them; the prune itself is audited when anything was actually deleted."""
    from apps.accounts.models import UserAuditEvent
    from apps.platform.models import AuditLog

    counts = {"audit_logs": 0, "user_audit_events": 0}
    if org.audit_retention_days:
        cutoff = utcnow() - timedelta(days=org.audit_retention_days)
        deleted, _ = AuditLog.objects.filter(org=org, created_at__lt=cutoff).delete()
        counts["audit_logs"] = deleted
    if org.data_retention_days:
        cutoff = utcnow() - timedelta(days=org.data_retention_days)
        member_ids = list(
            Membership.objects.filter(org=org, status="active").values_list("user_id", flat=True)
        )
        if member_ids:
            deleted, _ = UserAuditEvent.objects.filter(
                user_id__in=member_ids, created_at__lt=cutoff
            ).delete()
            counts["user_audit_events"] = deleted
    if counts["audit_logs"] or counts["user_audit_events"]:
        audit("org.data_pruned", org_id=str(org.id), target_type="org",
              target_id=str(org.id), metadata=counts)
    return counts
