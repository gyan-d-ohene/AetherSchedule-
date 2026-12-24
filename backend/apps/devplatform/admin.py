"""Django admin registration for the developer platform (4.1).

Previously none of the devplatform models were registered, so operators had
no back-office window into OAuth apps, request logs, webhooks or marketplace
state. Registration is read-mostly: secrets never display (excluded via
get_exclude), and security-sensitive rows are managed through their live API
flows rather than deleted here."""
from django.contrib import admin

from apps.devplatform.models import (
    ApiKeyAnomaly,
    ApiRequestLog,
    AppUsageDaily,
    ChangelogEntry,
    CircuitBreakerState,
    ConsentRecord,
    Coupon,
    DeveloperProfile,
    EventSchema,
    IdempotencyRecord,
    JwtSigningKey,
    MaintenanceWindow,
    MarketplaceInstall,
    McpActionLog,
    McpConnector,
    OAuthAccessToken,
    OAuthApplication,
    OAuthGrant,
    OveragePeriod,
    PayoutEntry,
    PendingConfirmation,
    QuotaAlert,
    RetryPolicy,
    SchedulingLink,
    SandboxBooking,
    SlotHold,
    StatusIncident,
    UptimeSample,
    UsageHour,
    WebhookEventOutbox,
)


@admin.register(OAuthApplication)
class OAuthApplicationAdmin(admin.ModelAdmin):
    list_display = ("name", "org", "client_id", "app_type", "status", "is_verified", "install_count")
    search_fields = ("name", "client_id", "org__name")
    list_filter = ("status", "app_type", "is_verified")

    def get_exclude(self, request, obj=None):
        return ("client_secret_hash", "client_secret_enc")


@admin.register(OAuthAccessToken)
class OAuthAccessTokenAdmin(admin.ModelAdmin):
    list_display = ("id", "application", "user", "token_prefix", "token_type", "mode", "expires_at", "revoked_at")
    search_fields = ("application__name", "user__email", "token_prefix")
    list_filter = ("token_type", "mode")

    def get_exclude(self, request, obj=None):
        return ("token_hash", "refresh_hash", "previous_token_hash")


@admin.register(OAuthGrant)
class OAuthGrantAdmin(admin.ModelAdmin):
    list_display = ("application", "user", "scopes", "expires_at", "consumed_at")
    search_fields = ("user__email", "application__name")

    def get_exclude(self, request, obj=None):
        return ("code_hash",)


@admin.register(JwtSigningKey)
class JwtSigningKeyAdmin(admin.ModelAdmin):
    list_display = ("kid", "algorithm", "status", "activated_at", "retired_at")
    list_filter = ("status",)

    def get_exclude(self, request, obj=None):
        return ("private_enc",)


@admin.register(McpConnector)
class McpConnectorAdmin(admin.ModelAdmin):
    list_display = ("name", "org", "status", "agent_kind", "require_confirmation", "bookings_created", "last_used_at")
    search_fields = ("name", "org__name")
    list_filter = ("status", "agent_kind")

    def get_exclude(self, request, obj=None):
        return ("token_hash", "token_enc", "slack_signing_secret_enc")


@admin.register(ApiRequestLog)
class ApiRequestLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "method", "path", "status", "duration_ms", "mode")
    search_fields = ("path", "org__name")
    list_filter = ("method", "mode")


@admin.register(UsageHour)
class UsageHourAdmin(admin.ModelAdmin):
    list_display = ("org", "hour", "endpoint_group", "calls", "errors", "mode")
    search_fields = ("org__name",)


@admin.register(ConsentRecord)
class ConsentRecordAdmin(admin.ModelAdmin):
    list_display = ("subject", "subject_name", "actor_type", "action", "created_at")
    list_filter = ("subject", "action")


@admin.register(DeveloperProfile)
class DeveloperProfileAdmin(admin.ModelAdmin):
    list_display = ("org", "display_name", "verified", "badge", "onboarded_at")
    search_fields = ("org__name", "display_name")


@admin.register(MarketplaceInstall)
class MarketplaceInstallAdmin(admin.ModelAdmin):
    list_display = ("app", "org", "status", "created_at", "uninstalled_at", "data_deleted_at")
    search_fields = ("app__name", "org__name")
    list_filter = ("status",)


@admin.register(AppUsageDaily)
class AppUsageDailyAdmin(admin.ModelAdmin):
    list_display = ("app", "day", "api_calls", "active_orgs", "installs", "uninstalls")
    search_fields = ("app__name",)


@admin.register(PayoutEntry)
class PayoutEntryAdmin(admin.ModelAdmin):
    list_display = ("app", "org", "period_start", "period_end", "amount_micros", "status", "paid_at")
    search_fields = ("app__name", "org__name")
    list_filter = ("status",)


@admin.register(EventSchema)
class EventSchemaAdmin(admin.ModelAdmin):
    list_display = ("event", "version", "deprecated", "sunset_at")
    search_fields = ("event",)


@admin.register(StatusIncident)
class StatusIncidentAdmin(admin.ModelAdmin):
    list_display = ("title", "severity", "status", "started_at", "resolved_at")
    list_filter = ("severity", "status")


@admin.register(UptimeSample)
class UptimeSampleAdmin(admin.ModelAdmin):
    list_display = ("service", "hour", "checks", "failures")
    list_filter = ("service",)


@admin.register(MaintenanceWindow)
class MaintenanceWindowAdmin(admin.ModelAdmin):
    list_display = ("title", "start_at", "end_at")


@admin.register(ChangelogEntry)
class ChangelogEntryAdmin(admin.ModelAdmin):
    list_display = ("version", "title", "breaking", "published_at")
    search_fields = ("version", "title")


@admin.register(ApiKeyAnomaly)
class ApiKeyAnomalyAdmin(admin.ModelAdmin):
    list_display = ("org", "kind", "severity", "created_at", "acknowledged_at")
    list_filter = ("kind", "severity")


@admin.register(CircuitBreakerState)
class CircuitBreakerStateAdmin(admin.ModelAdmin):
    list_display = ("name", "state", "failures", "opened_at", "updated_at")
    list_filter = ("state",)


admin.site.register(OveragePeriod,
                    list_display=("org", "period_start", "period_end", "status", "amount_micros"),
                    list_filter=("status",))
admin.site.register(QuotaAlert,
                    list_display=("org", "threshold", "period_start", "used_calls", "included_calls"))
admin.site.register(IdempotencyRecord,
                    list_display=("key", "endpoint", "response_status", "expires_at"))
admin.site.register(McpActionLog,
                    list_display=("connector", "action", "result_status", "booking_id", "created_at"),
                    list_filter=("result_status",))
admin.site.register(PendingConfirmation,
                    list_display=("connector", "expires_at", "consumed_at"))
admin.site.register(SandboxBooking,
                    list_display=("org", "event_type_name", "start", "status", "source"),
                    list_filter=("source", "status"))
admin.site.register(SchedulingLink,
                    list_display=("slug", "org", "event_type", "max_uses", "uses", "expires_at"))
admin.site.register(SlotHold,
                    list_display=("org", "event_type", "start", "expires_at", "released_at"))
admin.site.register(Coupon,
                    list_display=("code", "org", "kind", "value", "active", "redemptions", "max_redemptions"),
                    search_fields=("code",))
admin.site.register(WebhookEventOutbox,
                    list_display=("org", "event", "delivered", "attempts", "available_at"))
admin.site.register(RetryPolicy,
                    list_display=("name", "max_attempts", "is_default"))
