from django.contrib import admin

from apps.orgs.models import Membership, Organization, OrganizationInvitation, Role, Team, TeamMembership


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "plan", "status", "owner", "created_at")
    search_fields = ("name", "slug", "custom_domain")
    list_filter = ("plan", "status")


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ("org", "user", "role", "status", "joined_at")
    search_fields = ("org__name", "user__email", "role")


@admin.register(OrganizationInvitation)
class OrganizationInvitationAdmin(admin.ModelAdmin):
    list_display = ("org", "email", "role", "expires_at", "accepted_at", "declined_at")
    search_fields = ("org__name", "email")
    readonly_fields = ("token_hash",)


@admin.register(Team)
class TeamAdmin(admin.ModelAdmin):
    list_display = ("name", "org", "manager", "status", "created_at")
    search_fields = ("name", "org__name")


@admin.register(TeamMembership)
class TeamMembershipAdmin(admin.ModelAdmin):
    list_display = ("team", "user", "role", "created_at")


@admin.register(Role)
class RoleAdmin(admin.ModelAdmin):
    list_display = ("key", "name", "org", "is_system")
    search_fields = ("key", "name", "org__name")


# --- 4.1: previously unregistered model --------------------------------------

from apps.orgs.models import SsoConfig  # noqa: E402


@admin.register(SsoConfig)
class SsoConfigAdmin(admin.ModelAdmin):
    list_display = ("org", "protocol", "is_enabled", "verified_domain", "domain_verified_at", "updated_at")
    list_filter = ("protocol", "is_enabled")

    def get_exclude(self, request, obj=None):
        return ("client_secret_enc", "idp_metadata_xml")
