"""Domain enums shared by both backends. Values are strings stored in DB."""

BOOKING_STATUSES = ("hold", "pending_approval", "confirmed", "pending_payment", "completed", "cancelled", "no_show")
ACTIVE_BOOKING_STATUSES = ("hold", "pending_approval", "confirmed", "pending_payment")

ORG_ROLES = ("owner", "org_admin", "team_manager", "member", "guest")
TEAM_ROLES = ("manager", "member")

ORG_STATUSES = ("active", "suspended", "deleted")
USER_SUSPEND_REASONS = ("manual", "tos_violation", "payment", "spam")

LOCATION_TYPES = ("in_person", "video", "phone", "custom")
EVENT_MODES = ("single", "round_robin", "collective")
VIDEO_PROVIDERS = ("none", "google_meet", "ms_teams", "zoom")
CANCELLATION_FEE_KINDS = ("none", "percent", "fixed")

# Integration providers (ConnectedAccount.provider)
INTEGRATION_PROVIDERS = (
    "google", "microsoft", "zoom", "caldav", "hubspot", "salesforce", "slack", "whatsapp",
)

CONNECTED_ACCOUNT_STATUSES = ("connected", "expired", "revoking", "error")
EVENT_VISIBILITY = ("public", "private", "hidden")
EVENT_STATUSES = ("active", "archived", "deleted")

QUESTION_TYPES = (
    "short_text", "long_text", "single_select", "multi_select",
    "checkbox", "number", "date", "phone", "email", "consent",
)

RESOURCE_TYPES = ("room", "equipment", "staff", "other")

WAITLIST_STATUSES = ("waiting", "promoted", "claimed", "expired", "declined", "cancelled")

MEMBERSHIP_INVITE_STATUSES = ("pending", "accepted", "declined", "expired", "revoked")

NOTIFICATION_TYPES = (
    "booking_created", "booking_cancelled", "booking_rescheduled", "booking_reminder",
    "booking_no_show", "waitlist_promoted", "org_invitation", "anomaly_alert", "system",
)

ANALYTICS_FUNNEL_EVENTS = ("booking_page_view", "slot_view", "booking_started", "booking_completed")

WEBHOOK_EVENTS = (
    "booking.created", "booking.confirmed", "booking.rescheduled",
    "booking.cancelled", "booking.completed", "booking.no_show", "waitlist.promoted",
    "payment.succeeded",
)

PAYMENT_STATUSES = ("pending", "paid", "failed", "refunded", "cancelled")

REPORT_TYPES = ("bookings", "users", "teams", "cancellations", "revenue", "org_export")
REPORT_FORMATS = ("csv", "json")

BOOKING_EVENT_TYPES = (
    "created", "hold_created", "confirmed", "rescheduled", "cancelled",
    "completed", "no_show", "note_added", "attendee_removed", "reassigned", "reminder_sent",
)

AUDIT_ACTIONS = (
    "auth.login", "auth.login_failed", "auth.logout", "auth.register", "auth.2fa_enabled",
    "auth.2fa_disabled", "auth.password_changed", "auth.password_reset", "auth.email_verified",
    "auth.locked_out", "auth.session_revoked", "auth.recovery_codes_regenerated",
    "auth.impersonation_started", "auth.impersonation_stopped",
    "user.suspended", "user.unsuspended", "user.deleted", "user.updated",
    "org.created", "org.updated", "org.suspended", "org.unsuspended", "org.deleted",
    "org.owner_transferred", "org.settings_changed",
    "member.invited", "member.joined", "member.removed", "member.role_changed",
    "team.created", "team.updated", "team.deleted", "team.member_added", "team.member_removed",
    "event_type.created", "event_type.updated", "event_type.archived", "event_type.deleted",
    "booking.created", "booking.cancelled", "booking.rescheduled", "booking.no_show",
    "booking.completed", "booking.note", "booking.reassigned",
    "resource.created", "resource.updated", "resource.deleted",
    "webhook.created", "webhook.updated", "webhook.deleted", "api_key.created", "api_key.revoked",
    "feature_flag.toggled", "system.settings_changed", "legal_page.updated",
    "export.requested", "report.generated", "security.event",
)
