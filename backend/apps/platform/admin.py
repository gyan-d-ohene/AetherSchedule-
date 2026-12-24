from django.contrib import admin

from apps.platform.models import (
    AnalyticsEvent,
    ApiKey,
    AuditLog,
    CmsTestimonial,
    FeatureFlag,
    GeneratedReport,
    LegalPage,
    Notification,
    NotificationTemplate,
    OutboxEvent,
    PaymentRecord,
    PricingPlan,
    ScheduledReport,
    SystemSetting,
    Webhook,
    WebhookDelivery,
)


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("action", "org", "actor_user", "target_type", "target_id", "ip", "created_at")
    search_fields = ("action", "target_id", "org__name", "actor_user__email")
    list_filter = ("action",)
    readonly_fields = ("metadata", "ip", "user_agent")


@admin.register(FeatureFlag)
class FeatureFlagAdmin(admin.ModelAdmin):
    list_display = ("key", "is_enabled_globally", "updated_at")
    search_fields = ("key", "description")


@admin.register(SystemSetting)
class SystemSettingAdmin(admin.ModelAdmin):
    list_display = ("key", "updated_at")


@admin.register(LegalPage)
class LegalPageAdmin(admin.ModelAdmin):
    list_display = ("slug", "title", "updated_at")


@admin.register(PricingPlan)
class PricingPlanAdmin(admin.ModelAdmin):
    list_display = ("name", "price_cents", "currency", "is_active", "sort_order")


@admin.register(CmsTestimonial)
class CmsTestimonialAdmin(admin.ModelAdmin):
    list_display = ("author", "org_name", "is_published", "sort_order")


@admin.register(Webhook)
class WebhookAdmin(admin.ModelAdmin):
    list_display = ("org", "url", "is_active", "created_at")
    readonly_fields = ("secret_hash",)


@admin.register(WebhookDelivery)
class WebhookDeliveryAdmin(admin.ModelAdmin):
    list_display = ("webhook", "event_type", "response_status", "attempts", "delivered_at")
    readonly_fields = ("payload", "response_body")


@admin.register(ApiKey)
class ApiKeyAdmin(admin.ModelAdmin):
    list_display = ("name", "org", "key_prefix", "revoked_at", "last_used_at")
    readonly_fields = ("key_hash",)


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("user", "type", "title", "read_at", "created_at")
    search_fields = ("user__email", "title")


@admin.register(NotificationTemplate)
class NotificationTemplateAdmin(admin.ModelAdmin):
    list_display = ("key", "locale", "subject", "updated_at")


@admin.register(PaymentRecord)
class PaymentRecordAdmin(admin.ModelAdmin):
    list_display = ("org", "amount_cents", "currency", "status", "provider", "created_at")
    list_filter = ("status",)


@admin.register(AnalyticsEvent)
class AnalyticsEventAdmin(admin.ModelAdmin):
    list_display = ("event_type", "org", "user", "created_at")
    readonly_fields = ("properties",)


@admin.register(ScheduledReport)
class ScheduledReportAdmin(admin.ModelAdmin):
    list_display = ("org", "report_type", "format", "schedule_cron", "next_run_at")


@admin.register(GeneratedReport)
class GeneratedReportAdmin(admin.ModelAdmin):
    list_display = ("org", "report_type", "format", "row_count", "created_at")


@admin.register(OutboxEvent)
class OutboxEventAdmin(admin.ModelAdmin):
    list_display = ("event_type", "status", "attempts", "created_at", "processed_at")
    list_filter = ("status",)


# --- 4.1: previously unregistered models -------------------------------------

from apps.platform.models import (  # noqa: E402
    AetherAutonomousAction,
    AetherAutonomousRule,
    AetherChatMessage,
    AetherChatSession,
    CalendarSyncState,
    ConnectedAccount,
    ExternalBusyBlock,
    IntegrationErrorLog,
    MigrationImport,
    SmsUsage,
    WhatsAppSession,
    WorkflowRun,
)


@admin.register(ConnectedAccount)
class ConnectedAccountAdmin(admin.ModelAdmin):
    list_display = ("provider", "org", "user", "provider_email", "status", "source", "last_health_at")
    search_fields = ("provider_email", "org__name", "user__email")
    list_filter = ("provider", "status", "source")

    def get_exclude(self, request, obj=None):
        return ("access_token_enc", "refresh_token_enc")


@admin.register(IntegrationErrorLog)
class IntegrationErrorLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "provider", "kind", "org", "message")
    search_fields = ("provider", "kind", "org__name")
    list_filter = ("provider", "kind")


@admin.register(CalendarSyncState)
class CalendarSyncStateAdmin(admin.ModelAdmin):
    list_display = ("account", "external_calendar_id", "name", "is_primary", "check_conflicts", "last_synced_at")
    search_fields = ("external_calendar_id", "name")


@admin.register(ExternalBusyBlock)
class ExternalBusyBlockAdmin(admin.ModelAdmin):
    list_display = ("user", "source", "starts_at", "ends_at", "title")
    search_fields = ("user__email", "title")
    list_filter = ("source",)


@admin.register(AetherChatSession)
class AetherChatSessionAdmin(admin.ModelAdmin):
    list_display = ("user", "org", "title", "pinned", "created_at")
    search_fields = ("user__email", "title")


@admin.register(AetherChatMessage)
class AetherChatMessageAdmin(admin.ModelAdmin):
    list_display = ("session", "role", "created_at")
    list_filter = ("role",)


@admin.register(AetherAutonomousRule)
class AetherAutonomousRuleAdmin(admin.ModelAdmin):
    list_display = ("org", "kind", "is_enabled", "last_run_at")
    list_filter = ("kind", "is_enabled")


@admin.register(AetherAutonomousAction)
class AetherAutonomousActionAdmin(admin.ModelAdmin):
    list_display = ("org", "action_type", "status", "rule", "created_at", "undone_at")
    list_filter = ("status",)


@admin.register(WhatsAppSession)
class WhatsAppSessionAdmin(admin.ModelAdmin):
    list_display = ("org", "phone", "booking", "updated_at")
    search_fields = ("phone", "org__name")


@admin.register(SmsUsage)
class SmsUsageAdmin(admin.ModelAdmin):
    list_display = ("org", "period", "sent", "updated_at")
    search_fields = ("org__name", "period")


@admin.register(WorkflowRun)
class WorkflowRunAdmin(admin.ModelAdmin):
    list_display = ("org", "booking", "step_key", "channel", "status", "scheduled_at", "sent_at")
    list_filter = ("step_key", "channel", "status")


@admin.register(MigrationImport)
class MigrationImportAdmin(admin.ModelAdmin):
    list_display = ("org", "user", "source", "imported_event_types", "imported_schedules", "created_at")
    list_filter = ("source",)
