"""RBAC permission matrix and platform constants — shared by both backends."""

PERMISSIONS = [
    "org.view", "org.edit", "org.delete", "org.owner_transfer",
    "org.members.invite", "org.members.remove", "org.roles.edit",
    "org.audit.view", "org.export", "org.billing.view", "org.branding",
    "teams.manage", "teams.view",
    "event_types.manage", "event_types.view",
    "bookings.view_all", "bookings.manage_all",
    "resources.manage", "resources.view",
    "analytics.view", "reports.manage",
    "webhooks.manage", "api_keys.manage",
    "availability.manage_org",
    "staff.view", "staff.manage",
]

ROLE_PERMISSIONS = {
    "owner": PERMISSIONS,
    "org_admin": [p for p in PERMISSIONS if p not in ("org.delete", "org.owner_transfer")],
    "team_manager": [
        "org.view", "teams.view", "teams.manage",
        "event_types.view", "bookings.view_all", "bookings.manage_all",
        "resources.view", "analytics.view",
        "staff.view", "staff.manage",
    ],
    "member": ["org.view", "teams.view", "event_types.view", "resources.view"],
    "guest": [],
}

PLATFORM_ADMIN_PERMISSIONS = ["platform.*"]

# Team round-robin defaults
DEFAULT_ROUND_ROBIN = {
    "window_days": 30,
    "max_per_period": None,      # None = uncapped
    "weights": {},               # user_id -> weight (default 1)
}

# Scheduling defaults
DEFAULT_STEP_MINUTES = 15
DEFAULT_BOOKING_HORIZON_DAYS = 60
DEFAULT_MINIMUM_NOTICE_MINUTES = 60
DEFAULT_BUFFER_MINUTES = 0
DEFAULT_SOLVER_WEIGHTS = {
    "circadian": 0.25,
    "fragmentation": 0.25,
    "fairness": 0.15,
    "lead_time": 0.15,
    "preference": 0.20,
}

# Auth defaults (overridable via system settings)
DEFAULT_ACCESS_TTL_MINUTES = 15
DEFAULT_REFRESH_TTL_DAYS = 7
DEFAULT_REMEMBER_REFRESH_TTL_DAYS = 30
DEFAULT_LOCKOUT_THRESHOLD = 5
DEFAULT_LOCKOUT_WINDOW_MINUTES = 15
HOLD_TTL_MINUTES = 10
WAITLIST_OFFER_TTL_MINUTES = 30
AVATAR_MAX_BYTES = 2 * 1024 * 1024

# Redis key prefixes
RKEY_RATE = "rl"
RKEY_LOCK_HOST = "lock:host"
RKEY_LOCK_RESOURCE = "lock:res"
RKEY_HOLD = "hold"
RKEY_PUBSUB = "aether:events"
RKEY_ORG_CACHE = "orgperm"
RKEY_SSE = "sse"

# Public settings keys (system_settings table)
SETTING_KEYS = {
    "site_name": "AetherSchedule",
    "site_logo": None,
    "site_favicon": None,
    "support_email": "support@aetherschedule.local",
    "registration_open": True,
    "maintenance_mode": False,
    "announcement_banner": {"enabled": False, "message": ""},
    "default_timezone": "UTC",
    "default_locale": "en",
    "default_week_start": 1,
    "default_currency": "USD",
    "access_ttl_minutes": DEFAULT_ACCESS_TTL_MINUTES,
    "refresh_ttl_days": DEFAULT_REFRESH_TTL_DAYS,
    "lockout_threshold": DEFAULT_LOCKOUT_THRESHOLD,
    "lockout_window_minutes": DEFAULT_LOCKOUT_WINDOW_MINUTES,
    "audit_retention_days": 365,
    "booking_step_minutes": DEFAULT_STEP_MINUTES,
    "solver_weights": DEFAULT_SOLVER_WEIGHTS,
    "impersonation_enabled": True,
}
