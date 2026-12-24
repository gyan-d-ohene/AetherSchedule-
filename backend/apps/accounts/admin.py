from django.contrib import admin

from apps.accounts.models import AuthToken, User, UserAuditEvent, UserLoginAttempt, UserSession


@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    list_display = ("email", "full_name", "is_platform_admin", "email_verified", "is_2fa_enabled", "is_suspended", "created_at")
    list_filter = ("is_platform_admin", "email_verified", "is_2fa_enabled", "is_suspended")
    search_fields = ("email", "full_name", "display_name")
    readonly_fields = ("password", "twofa_secret_enc", "recovery_codes", "calendar_feed_token", "created_at", "updated_at", "last_login")
    ordering = ("-created_at",)


@admin.register(UserSession)
class UserSessionAdmin(admin.ModelAdmin):
    list_display = ("user", "device", "ip", "created_at", "expires_at", "revoked_at")
    search_fields = ("user__email", "ip", "device")
    readonly_fields = ("refresh_token_hash",)


@admin.register(UserLoginAttempt)
class UserLoginAttemptAdmin(admin.ModelAdmin):
    list_display = ("email", "ip", "success", "reason", "created_at")
    list_filter = ("success", "reason")
    search_fields = ("email", "ip")


@admin.register(UserAuditEvent)
class UserAuditEventAdmin(admin.ModelAdmin):
    list_display = ("user", "action", "ip", "created_at")
    search_fields = ("user__email", "action")
    readonly_fields = ("metadata",)


@admin.register(AuthToken)
class AuthTokenAdmin(admin.ModelAdmin):
    list_display = ("user", "purpose", "expires_at", "used_at", "created_at")
    search_fields = ("user__email",)
    readonly_fields = ("token_hash",)
