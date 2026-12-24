"""Organizations, invitations, memberships, teams, roles.

Org isolation is enforced at the queryset layer: every org-scoped query must
filter by the caller's memberships (see apps.orgs.services.membership filters
and the per-app queryset helpers). Exactly one owner per organization."""
from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models

from aether_shared.utils import utcnow


class Organization(models.Model):
    PLANS = (("standard", "Standard"), ("free", "Legacy identifier"), ("pro", "Legacy identifier"), ("business", "Legacy identifier"), ("enterprise", "Legacy identifier"))

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=160)
    slug = models.SlugField(max_length=80, unique=True)
    description = models.TextField(blank=True, default="")
    logo = models.CharField(max_length=255, blank=True, default="")
    primary_color = models.CharField(max_length=9, default="#4F46E5")
    secondary_color = models.CharField(max_length=9, default="#0EA5E9")
    favicon = models.CharField(max_length=255, blank=True, default="")
    custom_domain = models.CharField(max_length=253, unique=True, null=True, blank=True)
    default_timezone = models.CharField(max_length=64, default="UTC")
    default_locale = models.CharField(max_length=12, default="en")
    week_start = models.SmallIntegerField(default=1)
    currency = models.CharField(max_length=8, default="USD")
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="owned_orgs")
    plan = models.CharField(max_length=16, choices=PLANS, default="standard")
    # --- v3.2 developer platform ---
    dev_plan = models.CharField(
        max_length=16, blank=True, default="",
        help_text="Legacy developer profile override. Empty = use the organization default profile.")
    quiet_hours = models.JSONField(
        default=list, blank=True,
        help_text='Org-level quiet hours policy agents must respect: [{"days":[0-6],"start":"22:00","end":"07:00","tz":"UTC"}]')
    # --- org security policy (business back-office hardening) ---
    require_2fa = models.BooleanField(
        default=False,
        help_text="Sign-in requires a confirmed 2FA enrollment for every member of this org.")
    ip_allowlist = models.JSONField(
        default=list, blank=True,
        help_text="Sign-in IP allowlist as CIDR strings; empty list = allow all.")
    session_max_days = models.PositiveIntegerField(
        default=30,
        help_text="Upper bound (days) for new session families of this org's members.")
    audit_retention_days = models.PositiveIntegerField(
        default=365,
        help_text="AuditLog rows older than this are pruned by the retention task.")
    data_retention_days = models.PositiveIntegerField(
        default=0,
        help_text="0 = keep forever; prune analytics/user-audit events older than N days.")
    status = models.CharField(max_length=16, default="active")
    onboarding_completed = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=utcnow, editable=False)
    updated_at = models.DateTimeField(auto_now=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "organizations"
        indexes = [models.Index(fields=["status"], name="orgs_status_idx")]

    def __str__(self) -> str:
        return f"{self.name} ({self.slug})"


class OrganizationInvitation(models.Model):
    ROLES = (("org_admin", "org_admin"), ("team_manager", "team_manager"), ("member", "member"))

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="invitations")
    email = models.EmailField(db_index=True)
    role = models.CharField(max_length=32, choices=ROLES, default="member")
    token_hash = models.CharField(max_length=64, unique=True)
    invited_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    declined_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "organization_invitations"
        indexes = [models.Index(fields=["org", "email"], name="org_invites_org_email_idx")]


class Membership(models.Model):
    ROLES = (
        ("owner", "owner"), ("org_admin", "org_admin"), ("team_manager", "team_manager"),
        ("member", "member"), ("guest", "guest"),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField(max_length=64, default="member")
    status = models.CharField(max_length=16, default="active")  # active | removed
    joined_at = models.DateTimeField(default=utcnow, editable=False)
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "memberships"
        constraints = [
            models.UniqueConstraint(fields=["org", "user"], name="memberships_org_user_unique"),
            models.UniqueConstraint(fields=["org"], condition=models.Q(role="owner"), name="one_owner_per_org"),
        ]
        indexes = [
            models.Index(fields=["user"], name="memberships_user_idx"),
            models.Index(fields=["org"], name="memberships_org_idx"),
        ]


class Team(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="teams")
    name = models.CharField(max_length=160)
    slug = models.SlugField(max_length=80)
    description = models.TextField(blank=True, default="")
    color = models.CharField(max_length=9, default="#0EA5E9")
    manager = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="managed_teams")
    round_robin_config = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=16, default="active")  # active | archived
    created_at = models.DateTimeField(default=utcnow, editable=False)
    updated_at = models.DateTimeField(auto_now=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "teams"
        constraints = [
            models.UniqueConstraint(fields=["org", "slug"], condition=models.Q(deleted_at__isnull=True), name="team_slug_unique_active"),
        ]
        indexes = [models.Index(fields=["org", "status"], name="teams_org_status_idx")]


class TeamMembership(models.Model):
    ROLES = (("manager", "manager"), ("member", "member"))

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="team_memberships")
    role = models.CharField(max_length=16, choices=ROLES, default="member")
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "team_memberships"
        constraints = [models.UniqueConstraint(fields=["team", "user"], name="team_memberships_unique")]
        indexes = [models.Index(fields=["user"], name="team_memberships_user_idx")]


class Role(models.Model):
    """Custom roles per org. System templates have org=NULL."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey(Organization, null=True, blank=True, on_delete=models.CASCADE, related_name="roles")
    key = models.CharField(max_length=64)          # e.g. "custom:sales-ops"
    name = models.CharField(max_length=120)
    permissions = models.JSONField(default=list)
    is_system = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "roles"
        constraints = [
            models.UniqueConstraint(fields=["org", "key"], condition=models.Q(org__isnull=False), name="roles_org_key_unique"),
            models.UniqueConstraint(fields=["key"], condition=models.Q(org__isnull=True), name="roles_system_key_unique"),
        ]


class SsoConfig(models.Model):
    """Per-organization SAML 2.0 / OIDC single sign-on configuration.

    ``idp_metadata`` holds the raw XML (or the URL is set and fetched + cached).
    Domain verification works via a DNS TXT record holding ``txt_token`` for
    ``verified_domain``. JIT provisioning auto-creates users on first SSO login.
    """

    PROTOCOLS = (("saml", "saml"), ("oidc", "oidc"))

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.OneToOneField(Organization, on_delete=models.CASCADE, related_name="sso_config")
    protocol = models.CharField(max_length=8, choices=PROTOCOLS, default="saml")
    idp_entity_id = models.CharField(max_length=500, blank=True, default="")
    idp_metadata_url = models.CharField(max_length=500, blank=True, default="")
    idp_metadata_xml = models.TextField(blank=True, default="")
    idp_sso_url = models.CharField(max_length=500, blank=True, default="")
    client_id = models.CharField(max_length=255, blank=True, default="")           # OIDC
    client_secret_enc = models.BinaryField(null=True, blank=True)                  # Fernet-encrypted
    verified_domain = models.CharField(max_length=253, blank=True, default="")
    txt_token = models.CharField(max_length=64, blank=True, default="")
    domain_verified_at = models.DateTimeField(null=True, blank=True)
    jit_provisioning = models.BooleanField(default=True)
    default_role = models.CharField(max_length=32, default="member")
    is_enabled = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=utcnow, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "sso_configs"
