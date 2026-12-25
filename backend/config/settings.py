"""Django settings — environment-driven single module.

Production behavior (DEBUG off, secure cookies, HSTS) activates automatically
when DEBUG=0. Environment variables are documented in
``docs/ENVIRONMENT_VARIABLES.md``. No secrets live in source code.
"""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# --- Bootstrap-store initialization -------------------------------------------
# The bootstrap store (gitignored, chmod 600, /data/aether/bootstrap.json or
# backend/var/bootstrap.json) is the ONLY non-Postgres configuration source.
# It seeds os.environ; every operational setting thereafter is read from the
# runtime config service (apps.envcontrol / aether_shared.runtime_config).
from aether_shared.bootstrap_store import load_bootstrap as _load_bootstrap  # noqa: E402

_load_bootstrap(apply_to_environ=True)


def env(key: str, default: str | None = None, *, cast: type | None = None):
    raw = os.environ.get(key, default)
    if raw is None:
        return None
    if cast is bool:
        return raw.strip().lower() in ("1", "true", "yes", "on")
    if cast is int:
        return int(raw)
    return raw


# --- core ---------------------------------------------------------------
# SECURITY POSTURE (4.1): every default is now the production-safe one. Local
# development goes through scripts/bootstrap_setup.py / docker-compose.override
# (which set DEBUG=1 explicitly); a bare boot without configuration refuses to
# start with weak secrets instead of silently serving DEBUG + wildcard hosts.
SECRET_KEY = env("SECRET_KEY", "insecure-dev-key-change-me")
DEBUG = env("DEBUG", "0", cast=bool)
ALLOWED_HOSTS = [h.strip() for h in (env("ALLOWED_HOSTS", "") or "").split(",") if h.strip()]
SITE_URL = env("SITE_URL", "http://localhost:8000") or ""
FRONTEND_URL = env("FRONTEND_URL", SITE_URL) or ""
JWT_SECRET = env("JWT_SECRET", SECRET_KEY) or ""
FERNET_KEY = env("FERNET_KEY") or None
FERNET_PREVIOUS_KEYS = env("FERNET_PREVIOUS_KEYS", "") or ""

# --- production boot guard ---------------------------------------------------
# Fallback secrets/hosts are acceptable ONLY in DEBUG. A production boot with
# default secrets or a wildcard host must fail loudly instead of serving with
# weak crypto silently (previously the dev default key leaked into prod boots).
if not DEBUG:
    _weak = (
        not SECRET_KEY
        or SECRET_KEY == "insecure-dev-key-change-me"
        or not JWT_SECRET
        or JWT_SECRET == SECRET_KEY == "insecure-dev-key-change-me"
        or not FERNET_KEY
        or (not ALLOWED_HOSTS and os.environ.get("CONTROL_PLANE") != "1")
        or "*" in ALLOWED_HOSTS
    )
    if _weak:
        raise RuntimeError(
            "Refusing to boot with DEBUG=0 and insecure defaults: set SECRET_KEY, "
            "JWT_SECRET, FERNET_KEY and an explicit ALLOWED_HOSTS (bootstrap_setup.py "
            "creates all of them)."
        )
else:
    # Debug boots with weak defaults are allowed ONLY for local development —
    # log loudly so an accidental DEBUG=1 in a shared environment is visible.
    import logging as _logging

    _logging.getLogger("aether.boot").warning(
        "DEBUG=1 boot with development defaults (SECRET_KEY=%s, ALLOWED_HOSTS=%s) — "
        "never expose this instance to a public network.",
        "default" if SECRET_KEY == "insecure-dev-key-change-me" else "custom",
        ALLOWED_HOSTS or "empty",
    )
VAR_DIR = Path(env("VAR_DIR", str(BASE_DIR / "var")) or "")
UPLOADS_DIR = VAR_DIR / "uploads"
REPORTS_DIR = VAR_DIR / "reports"
BACKUP_DIR = Path(env("BACKUP_DIR", str(BASE_DIR / "backups")) or "")
for _d in (VAR_DIR, VAR_DIR / "logs", UPLOADS_DIR, UPLOADS_DIR / "avatars", REPORTS_DIR, BACKUP_DIR):
    try:
        _d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

# --- applications -------------------------------------------------------
INSTALLED_APPS = [
    # Hardened platform administrator (custom AdminSite) — replaces the retired
    # operator console + /ctl/* control plane. Provides the default admin site
    # instance every @admin.register attaches to.
    "apps.control.admin_config.AetherAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    "django.contrib.humanize",
    "corsheaders",
    "allauth",
    "allauth.account",
    "allauth.socialaccount",
    "apps.accounts",
    "apps.orgs",
    "apps.scheduling",
    "apps.staff",
    "apps.platform",
    "apps.devplatform",
    "apps.aether2050",
    "apps.envcontrol",
    "apps.control",
    "apps.mobile",
    "apps.aetherai",
    "apps.billing",
    "apps.customer_close",
    "apps.lead_scout",
    "apps.support_automation",
    "apps.marketplace",
    "apps.growth",
]

# django-allauth — social authentication. Provider apps are added at boot for
# every provider whose OAuth credentials exist in the environment (see
# apps/accounts/social_registry.py). Providers without credentials stay disabled.
from apps.accounts.social_registry import social_providers_enabled as _social_providers

INSTALLED_APPS += list(_social_providers()["apps"])

AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]

# --- allauth behaviour ----------------------------------------------------
ACCOUNT_ADAPTER = "apps.accounts.social.AetherAccountAdapter"
SOCIALACCOUNT_ADAPTER = "apps.accounts.social.AetherSocialAccountAdapter"
ACCOUNT_LOGIN_METHODS = {"email"}
ACCOUNT_SIGNUP_FIELDS = ["email*"]  # email-based signup; no username field on this user model
ACCOUNT_EMAIL_VERIFICATION = env("ACCOUNT_EMAIL_VERIFICATION", "none")  # the SPA verifies emails itself
SOCIALACCOUNT_EMAIL_AUTHENTICATION = env("SOCIALACCOUNT_EMAIL_AUTHENTICATION", "1", cast=bool)
SOCIALACCOUNT_EMAIL_AUTHENTICATION_AUTO_CONNECT = env("SOCIALACCOUNT_EMAIL_AUTHENTICATION_AUTO_CONNECT", "1", cast=bool)
SOCIALACCOUNT_EMAIL_REQUIRED = True
SOCIALACCOUNT_STORE_TOKENS = False  # social login tokens are session-scoped; never persisted
SOCIALACCOUNT_LOGIN_ON_GET = True   # GET /accounts/<provider>/login/ goes straight to consent
ACCOUNT_EMAIL_VERIFICATION_BY_CODE_ENABLED = False
SOCIALACCOUNT_PROVIDERS = _social_providers()["providers"]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "core.middleware.NoIndexMiddleware",
    "core.middleware.RequestIDMiddleware",
    "core.middleware.MaintenanceModeMiddleware",
    "apps.envcontrol.middleware.KillSwitchMiddleware",
    "apps.envcontrol.middleware.ConfigVersionMiddleware",
    "apps.billing.middleware.SubscriptionGateMiddleware",
]

# allauth middleware must run AFTER SessionMiddleware (session store is what
# the adapter reads) and BEFORE AuthenticationMiddleware.
MIDDLEWARE.insert(
    MIDDLEWARE.index("django.contrib.sessions.middleware.SessionMiddleware") + 1,
    "allauth.account.middleware.AccountMiddleware",
)

ROOT_URLCONF = "config.urls"
LOGIN_REDIRECT_URL = FRONTEND_URL or SITE_URL
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# --- database (PostgreSQL 16 in production — the system of record) -----
# DB_ENGINE=sqlite switches to a local file database for CI, unit tests and
# throwaway sandboxes; production deployments always run PostgreSQL.
_db_engine = (env("DB_ENGINE", "postgres") or "postgres").strip().lower()
_pg_host = env("POSTGRES_HOST", "localhost") or "localhost"
_pg_port = env("POSTGRES_PORT", "5432") or "5432"
_pg_db = env("POSTGRES_DB", "aether") or "aether"
_pg_user = env("POSTGRES_USER", "aether") or "aether"
_pg_password = env("POSTGRES_PASSWORD", "") or ""
if _db_engine == "sqlite":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": env("SQLITE_PATH", str(VAR_DIR / "aether.sqlite3")) or "aether.sqlite3",
            "CONN_MAX_AGE": 0,
            "OPTIONS": {"timeout": 20},
        }
    }
elif _pg_host.startswith("/"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": _pg_db,
            "USER": _pg_user,
            "PASSWORD": _pg_password,
            "HOST": _pg_host,
            "PORT": _pg_port,  # socket name is .s.PGSQL.<port> — must match the server
            "CONN_MAX_AGE": 60,
            "OPTIONS": {"sslmode": "disable"} if not env("POSTGRES_SSL") else {},
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": _pg_db,
            "USER": _pg_user,
            "PASSWORD": _pg_password,
            "HOST": _pg_host,
            "PORT": _pg_port,
            "CONN_MAX_AGE": 60,
            "OPTIONS": {"sslmode": "disable"} if not env("POSTGRES_SSL") else {},
        }
    }
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- auth ---------------------------------------------------------------
AUTH_USER_MODEL = "accounts.User"
AUTH_PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
]
# 4.1: validators are enforced on EVERY password-set path now (Django admin,
# createsuperuser, management commands) — previously only the API endpoints
# applied the policy while admin/commands accepted weak passwords.
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
     "OPTIONS": {"min_length": 10}},
    {"NAME": "core.validators.DjangoPasswordPolicyValidator"},
]

PASSWORD_BREACH_FILE = BASE_DIR / "core" / "data" / "common_passwords.txt"

# --- redis / cache / celery ----------------------------------------------
REDIS_URL = env("REDIS_URL", "redis://localhost:6379/0") or ""
if _db_engine == "sqlite":
    # CI/test runs have no Redis: use the in-memory cache and eager Celery.
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "KEY_PREFIX": "aether"}}
    CELERY_TASK_ALWAYS_EAGER = True
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_URL,
            "KEY_PREFIX": "aether",
        }
    }
CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = REDIS_URL
CELERY_TASK_EAGER_PROPAGATES = True
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_TIMEZONE = "UTC"
CELERY_BEAT_SCHEDULE_FILENAME = str(VAR_DIR / "celerybeat-schedule")

# --- i18n / tz ------------------------------------------------------------
LANGUAGE_CODE = env("DEFAULT_LOCALE", "en") or "en"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True
LANGUAGES = [
    ("en", "English"),
    ("zh-hans", "简体中文"),
    ("es", "Español"),
    ("fr", "Français"),
    ("de", "Deutsch"),
    ("ja", "日本語"),
]

# --- email ----------------------------------------------------------------
SMTP_HOST = env("SMTP_HOST", "") or ""
EMAIL_BACKEND = (
    "django.core.mail.backends.console.EmailBackend"
    if not SMTP_HOST and DEBUG
    else "django.core.mail.backends.smtp.EmailBackend"
)
EMAIL_HOST = SMTP_HOST
EMAIL_PORT = env("SMTP_PORT", "1025", cast=int) or 1025
EMAIL_HOST_USER = env("SMTP_USER", "") or ""
EMAIL_HOST_PASSWORD = env("SMTP_PASSWORD", "") or ""
EMAIL_USE_TLS = env("SMTP_TLS", "0", cast=bool)
EMAIL_TIMEOUT = 15
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "AetherSchedule <no-reply@aetherschedule.local>") or ""
SUPPORT_EMAIL = env("SUPPORT_EMAIL", "support@aetherschedule.local") or ""

# --- static / files ---------------------------------------------------------
STATIC_URL = "static/"
STATIC_ROOT = VAR_DIR / "static"
MEDIA_URL = "uploads/"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}

# --- CORS / security --------------------------------------------------------
CORS_ALLOWED_ORIGINS = [u for u in (env("CORS_ORIGINS", "") or "").split(",") if u] or [
    FRONTEND_URL,
    "http://localhost:5173",
    "http://localhost:8080",
]
CORS_ALLOW_CREDENTIALS = True
CSRF_TRUSTED_ORIGINS = [FRONTEND_URL, SITE_URL]

SESSION_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_SECURE = not DEBUG
SECURE_SSL_REDIRECT = False  # TLS termination handled by nginx
SECURE_HSTS_SECONDS = 0 if DEBUG else 63072000
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG
SECURE_HSTS_PRELOAD = not DEBUG
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
X_FRAME_OPTIONS = "DENY"
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# --- integrations + SSO hardening ----------------------------------------
ZOOM_WEBHOOK_SECRET = env("ZOOM_WEBHOOK_SECRET", "") or ""
# SAML Responses must be signed with the IdP certificate from the metadata
# (production default 1; set 0 only for local development against stub IdPs).
SSO_REQUIRE_SIGNED_RESPONSES = env("SSO_REQUIRE_SIGNED_RESPONSES", "1", cast=bool)

# --- Aether AI: DeepSeek API — the platform's ONLY AI provider ----------------
# The API key itself is NOT set here. It lives in the encrypted RuntimeConfig
# store and is managed from the administrator panel (Configuration → AI);
# core.deepseek_client reads it at call time. These knobs are deployment
# defaults; operators override them from the Admin Dashboard.
DEEPSEEK_BASE_URL = env("DEEPSEEK_BASE_URL", "https://api.deepseek.com") or "https://api.deepseek.com"
DEEPSEEK_CHAT_MODEL = env("DEEPSEEK_CHAT_MODEL", "deepseek-chat") or "deepseek-chat"        # flash variant — all user-facing surfaces
DEEPSEEK_REASONER_MODEL = env("DEEPSEEK_REASONER_MODEL", "deepseek-reasoner") or "deepseek-reasoner"  # internal CC agent ONLY
DEEPSEEK_TEMPERATURE = float(env("DEEPSEEK_TEMPERATURE", "0.3") or 0.3)
DEEPSEEK_TIMEOUT = env("DEEPSEEK_TIMEOUT", "120", cast=int) or 120
# Deep-memory / knowledge retrieval tuning (apps.aetherai)
AETHER_AI_MAX_MEMORIES = env("AETHER_AI_MAX_MEMORIES", "8", cast=int) or 8
AETHER_AI_MAX_KNOWLEDGE = env("AETHER_AI_MAX_KNOWLEDGE", "6", cast=int) or 6
AETHER_AI_KNOWLEDGE_TTL_HOURS = env("AETHER_AI_KNOWLEDGE_TTL_HOURS", "24", cast=int) or 24

# --- AI governance (Directive 7) ------------------------------------------------
AI_CONTEXT_TOKEN_CAP = env("AI_CONTEXT_TOKEN_CAP", "500", cast=int) or 500      # max RAG context tokens sent to DeepSeek
AI_SESSION_TURN_LIMIT = env("AI_SESSION_TURN_LIMIT", "20", cast=int) or 20      # hard turns per conversation, then auto-archive
AI_FILE_MAX_BYTES = env("AI_FILE_MAX_BYTES", str(5 * 1024 * 1024)) or str(5 * 1024 * 1024)  # 5 MB
AI_FILE_MAX_PAGES = env("AI_FILE_MAX_PAGES", "50", cast=int) or 50
AI_TOOL_ROUNDS_MAX = env("AI_TOOL_ROUNDS_MAX", "4", cast=int) or 4

# --- Subscription tiers (Directive 5) ------------------------------------------
# Monthly token allowances per tier; -1 = unlimited. Managed pricing lives in
# apps.billing (single source of truth); these env knobs are deployment
# defaults the billing service reads on boot.
SUBSCRIPTION_TIERS = {
    # The feature matrix is the complete entitlement contract — rendered on
    # the pricing page and enforced by apps.billing.tiers.require_feature.
    # Semantics: -1 unlimited, 0 disabled. outcome_attribution: 0 none,
    # 1 basic (clicks + leads), 2 full (clicks + leads + revenue).
    "free": {
        "label": "Free", "price_usd_month": 0, "ai_tokens_month": 0, "ai_enabled": False,
        "features": {
            "topics_per_day": 0, "profile_audits_per_month": 0, "competitor_radar_rivals": 0,
            "predictive_scheduling": False, "outcome_attribution": 0, "human_handoffs_per_month": 0,
            "content_channels": 1, "ad_posts": False, "external_links": False, "seats": 1,
            "marketplace_seller": False, "dev_api": False, "white_label": False, "sso": False,
            "priority_support": False, "sla": False,
        },
    },
    "growth": {
        "label": "Growth", "price_usd_month": 29, "ai_tokens_month": 10_000, "ai_enabled": True,
        "features": {
            "topics_per_day": 3, "profile_audits_per_month": 1, "competitor_radar_rivals": 1,
            "predictive_scheduling": False, "outcome_attribution": 1, "human_handoffs_per_month": 50,
            "content_channels": 5, "ad_posts": True, "external_links": True, "seats": 3,
            "marketplace_seller": True, "dev_api": False, "white_label": False, "sso": False,
            "priority_support": False, "sla": False,
        },
    },
    "dominance": {
        "label": "Dominance", "price_usd_month": 199, "ai_tokens_month": 100_000,
        "ai_enabled": True, "priority_support": True,
        "features": {
            "topics_per_day": 10, "profile_audits_per_month": 4, "competitor_radar_rivals": 5,
            "predictive_scheduling": True, "outcome_attribution": 2, "human_handoffs_per_month": -1,
            "content_channels": 15, "ad_posts": True, "external_links": True, "seats": 10,
            "marketplace_seller": True, "dev_api": True, "white_label": False, "sso": False,
            "priority_support": True, "sla": False,
        },
    },
    "enterprise": {
        "label": "Enterprise", "price_usd_month": 999, "ai_tokens_month": -1,
        "ai_enabled": True, "priority_support": True, "sla": True, "custom": True,
        "features": {
            "topics_per_day": -1, "profile_audits_per_month": -1, "competitor_radar_rivals": -1,
            "predictive_scheduling": True, "outcome_attribution": 2, "human_handoffs_per_month": -1,
            "content_channels": -1, "ad_posts": True, "external_links": True, "seats": -1,
            "marketplace_seller": True, "dev_api": True, "white_label": True, "sso": True,
            "priority_support": True, "sla": True,
        },
    },
}
AI_TOPUP_UNIT_PRICE_PER_1K = float(env("AI_TOPUP_UNIT_PRICE_PER_1K", "0.05") or 0.05)  # $ per 1,000 requests
AI_USAGE_WARNING_LEVELS = (0.75, 0.90, 1.00)  # yellow / orange / hard-block thresholds

# --- rate limits --------------------------------------------------------------
RATE_LIMIT_LOGIN = env("RATE_LIMIT_LOGIN", "30/300") or "30/300"
RATE_LIMIT_REGISTER = env("RATE_LIMIT_REGISTER", "10/3600") or "10/3600"
RATE_LIMIT_BOOKING = env("RATE_LIMIT_BOOKING", "60/60") or "60/60"
AUTO_CREATE_PERSONAL_ORG = env("AUTO_CREATE_PERSONAL_ORG", "1", cast=bool)

# --- logging (structured JSON with correlation IDs) -----------------------------
_LOG_LEVEL = env("LOG_LEVEL", "INFO") or "INFO"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "json": {
            "()": "core.jsonlog.JsonFormatter",
            "fmt": '{"ts":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":"%(message)s"}',
        },
        "plain": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "json" if not DEBUG else "plain",
        },
        "rotate": {
            "class": "logging.handlers.RotatingFileHandler",
            "filename": str(VAR_DIR / "logs" / "aether.log"),
            "maxBytes": 10 * 1024 * 1024,
            "backupCount": 7,
            "formatter": "json",
        },
    },
    "root": {"handlers": ["console"], "level": _LOG_LEVEL},
    "loggers": {
        "django": {"handlers": ["console"], "level": _LOG_LEVEL, "propagate": False},
        "django.request": {"handlers": ["console"], "level": _LOG_LEVEL, "propagate": False},
        "aether": {"handlers": ["console", "rotate"], "level": _LOG_LEVEL, "propagate": False},
        "celery": {"handlers": ["console"], "level": _LOG_LEVEL, "propagate": False},
    },
}

# Email links embedded in messages and ICS use SITE_URL
MANAGEMENT_LINK_BASE = f"{SITE_URL}/booking"
PUBLIC_BOOKING_BASE = f"{SITE_URL}/book"

