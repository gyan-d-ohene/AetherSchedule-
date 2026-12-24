"""Django admin registration for the envcontrol app (4.1 — previously the
five control-plane models had no admin exposure). Secrets are excluded from
every view; RuntimeConfig/SystemState rows are edited through the live
.env Dashboard APIs rather than here."""
from django.contrib import admin

from apps.envcontrol.models import (
    ConfigAuditLog,
    RuntimeConfig,
    SurfaceSwitch,
    SystemState,
    UiStateSnapshot,
)


@admin.register(RuntimeConfig)
class RuntimeConfigAdmin(admin.ModelAdmin):
    list_display = ("key", "category", "is_secret", "version", "updated_by", "updated_at")
    search_fields = ("key", "category")
    list_filter = ("category", "is_secret")

    def get_exclude(self, request, obj=None):
        return ("value_enc",)

    def has_add_permission(self, request):
        return False  # runtime config is managed through the envcontrol API

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SystemState)
class SystemStateAdmin(admin.ModelAdmin):
    list_display = ("id", "master_kill", "kill_all", "setup_mode", "config_version", "updated_at")
    readonly_fields = ("surfaces_json", "config_version")

    def has_add_permission(self, request):
        return False  # singleton row — managed through the kill-switch APIs


@admin.register(SurfaceSwitch)
class SurfaceSwitchAdmin(admin.ModelAdmin):
    list_display = ("name", "label", "default_value", "danger_level", "order")
    list_filter = ("danger_level",)


@admin.register(ConfigAuditLog)
class ConfigAuditLogAdmin(admin.ModelAdmin):
    list_display = ("timestamp", "actor", "action_type", "key", "ip")
    search_fields = ("actor", "key")
    list_filter = ("action_type",)

    def has_add_permission(self, request):
        return False  # append-only audit trail

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(UiStateSnapshot)
class UiStateSnapshotAdmin(admin.ModelAdmin):
    list_display = ("user_id", "session_id", "created_at", "restored_at")
    search_fields = ("user_id",)
