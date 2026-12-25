"""Users, sessions, login attempts, email tokens, 2FA storage.

Passwords use Argon2id (settings.AUTH_PASSWORD_HASHERS). TOTP secrets are
encrypted at rest with Fernet (FERNET_KEY). Verification/reset tokens are
stored as SHA-256 hashes — the raw token never touches the database.
"""
from __future__ import annotations

import uuid

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from core.pg_compat import GinIndex
from django.db import models
from django.utils import timezone

from aether_shared.utils import utcnow

from django.conf import settings


class UserManager(BaseUserManager):
    use_in_migrations = True

    def create_user(self, email: str, password: str | None = None, **extra):
        email = self.normalize_email(email).lower()
        user = self.model(email=email, **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email: str, password: str, **extra):
        extra.setdefault("is_platform_admin", True)
        extra.setdefault("is_staff", True)
        extra.setdefault("is_superuser", True)
        extra.setdefault("email_verified", True)
        return self.create_user(email, password, **extra)


class User(AbstractBaseUser, PermissionsMixin):
    """Email-as-username custom user. Timezone is IANA, DST-correct."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(unique=True, db_index=True)
    full_name = models.CharField(max_length=120, blank=True, default="")
    display_name = models.CharField(max_length=120, blank=True, default="")
    avatar = models.CharField(max_length=255, blank=True, default="")  # relative path under var/uploads
    bio = models.TextField(blank=True, default="")
    contact_email = models.EmailField(blank=True, default="")
    phone = models.CharField(max_length=32, blank=True, default="")
    job_title = models.CharField(max_length=120, blank=True, default="")
    company = models.CharField(max_length=120, blank=True, default="")

    timezone = models.CharField(max_length=64, default="UTC")
    tz_source = models.CharField(max_length=32, default="profile")  # server-truth: profile|ip_geo|org|utc|hint_pending_verification
    language = models.CharField(max_length=12, default="en")
    date_format = models.CharField(max_length=12, default="iso")       # iso | us | eu
    time_format = models.CharField(max_length=4, default="24h")        # 12h | 24h
    week_start = models.SmallIntegerField(default=1)                   # 0=Sunday, 1=Monday
    profile_visibility = models.CharField(max_length=12, default="public")  # public | org | private

    email_verified = models.BooleanField(default=False)
    is_2fa_enabled = models.BooleanField(default=False)
    twofa_secret_enc = models.BinaryField(null=True, blank=True)       # Fernet-encrypted
    twofa_confirmed_at = models.DateTimeField(null=True, blank=True)
    recovery_codes = models.JSONField(default=list, blank=True)        # list of sha256 hashes

    is_platform_admin = models.BooleanField(default=False, db_index=True)
    # Console role for platform staff (is_platform_admin=True):
    #   superadmin — full control incl. env dashboard, system settings, operators
    #   operator   — day-to-day support: users, orgs, bookings, audit, moderation
    OPERATOR_ROLE_CHOICES = (("superadmin", "superadmin"), ("operator", "operator"))
    operator_role = models.CharField(
        max_length=16, choices=OPERATOR_ROLE_CHOICES, default="operator", db_index=True,
        help_text="Control-plane role. Only meaningful when is_platform_admin=True.")
    is_staff = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    # --- two-sided identity (Directive 4) -----------------------------------
    # consumer: the "Me" side (social feed, booking, chat). business: unlocked
    # after web-based business verification — unlocks the Business tab, AI,
    # ad posts and external profile links. Carried in the JWT `account_type`
    # claim so both sides share one session.
    ACCOUNT_TYPE_CHOICES = (("consumer", "Consumer"), ("business", "Business"))
    account_type = models.CharField(max_length=10, choices=ACCOUNT_TYPE_CHOICES,
                                    default="consumer", db_index=True)
    business_verified_at = models.DateTimeField(null=True, blank=True)
    is_suspended = models.BooleanField(default=False)
    suspended_at = models.DateTimeField(null=True, blank=True)
    suspension_reason = models.CharField(max_length=255, blank=True, default="")

    tos_accepted_at = models.DateTimeField(null=True, blank=True)
    privacy_accepted_at = models.DateTimeField(null=True, blank=True)
    calendar_feed_token = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    public_slug = models.SlugField(max_length=80, unique=True, null=True, blank=True)  # /book/<org>/<user-slug>

    failed_login_count = models.IntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(default=utcnow, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    objects = UserManager()
    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["full_name"]

    class Meta:
        db_table = "users"
        indexes = [
            models.Index(fields=["is_platform_admin"], name="users_platform_admin_idx"),
            GinIndex(fields=["recovery_codes"], name="users_recovery_gin"),
        ]

    def __str__(self) -> str:
        return self.email

    @property
    def name_for_display(self) -> str:
        return self.display_name or self.full_name or self.email.split("@")[0]


class UserSession(models.Model):
    """Refresh-token rotation chain. Reuse of a revoked token kills the family."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="sessions")
    family_id = models.UUIDField(default=uuid.uuid4, editable=False, db_index=True)
    refresh_token_hash = models.CharField(max_length=64, unique=True)
    device = models.CharField(max_length=120, blank=True, default="")
    user_agent = models.CharField(max_length=400, blank=True, default="")
    ip = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(default=utcnow, editable=False)
    last_seen_at = models.DateTimeField(default=utcnow)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    replaced_by = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        db_table = "user_sessions"
        indexes = [
            models.Index(fields=["user", "created_at"], name="user_sessions_user_idx"),
            models.Index(fields=["family_id"], name="user_sessions_family_idx"),
        ]


class UserLoginAttempt(models.Model):
    REASONS = (
        ("ok", "ok"), ("bad_password", "bad_password"), ("locked", "locked"),
        ("disabled", "disabled"), ("2fa_failed", "2fa_failed"), ("suspended", "suspended"),
    )
    id = models.BigAutoField(primary_key=True)
    email = models.CharField(max_length=255, db_index=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=400, blank=True, default="")
    success = models.BooleanField(default=False)
    reason = models.CharField(max_length=32, choices=REASONS, default="bad_password")
    created_at = models.DateTimeField(default=utcnow, editable=False, db_index=True)

    class Meta:
        db_table = "user_login_attempts"
        indexes = [models.Index(fields=["email", "created_at"], name="login_attempts_email_idx")]


class UserAuditEvent(models.Model):
    id = models.BigAutoField(primary_key=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="audit_events")
    action = models.CharField(max_length=64)
    metadata = models.JSONField(default=dict, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=400, blank=True, default="")
    created_at = models.DateTimeField(default=utcnow, editable=False, db_index=True)

    class Meta:
        db_table = "user_audit_events"
        indexes = [models.Index(fields=["user", "created_at"], name="user_audit_user_idx")]


class AuthToken(models.Model):
    """Single-use expiring tokens: email verification + password recovery."""

    PURPOSES = (("verify_email", "verify_email"), ("reset_password", "reset_password"),
                ("social_exchange", "social_exchange"))
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="auth_tokens")
    purpose = models.CharField(max_length=24, choices=PURPOSES)
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "auth_tokens"
        indexes = [models.Index(fields=["user", "purpose", "created_at"], name="auth_tokens_user_idx")]

    @property
    def is_expired(self) -> bool:
        return self.expires_at < timezone.now() or self.used_at is not None
