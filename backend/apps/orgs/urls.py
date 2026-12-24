"""orgs.api URL wiring — included from config/urls.py with prefix /api/v1/.

Path shapes follow docs/CONTRACTS.md "orgs.api" exactly. The org kwarg MUST be
named ``org_slug`` (slug converter) so core.api resolves request.org. Role
keys contain ':' (e.g. "custom:sales-ops"), hence the plain ``str`` converter
for <key>.
"""
from django.urls import path

from apps.orgs import api

urlpatterns = [
    # organizations
    path("orgs", api.orgs_collection),
    path("orgs/<slug:org_slug>", api.org_detail_route),
    # members
    path("orgs/<slug:org_slug>/members", api.members_list),
    path("orgs/<slug:org_slug>/members/<uuid:membership_id>", api.member_detail),
    path("orgs/<slug:org_slug>/members/<uuid:membership_id>/remove", api.member_remove),
    # invitations (org-scoped)
    path("orgs/<slug:org_slug>/invitations", api.invitations_route),
    path("orgs/<slug:org_slug>/invitations/<uuid:invitation_id>/resend", api.invitation_resend),
    path("orgs/<slug:org_slug>/invitations/<uuid:invitation_id>/revoke", api.invitation_revoke),
    # invitations (any authenticated user)
    path("invitations/accept", api.invitation_accept),
    path("invitations/decline", api.invitation_decline),
    # teams
    path("orgs/<slug:org_slug>/teams", api.teams_route),
    path("orgs/<slug:org_slug>/teams/<slug:team_slug>", api.team_detail),
    path("orgs/<slug:org_slug>/teams/<slug:team_slug>/members", api.team_members),
    path("orgs/<slug:org_slug>/teams/<slug:team_slug>/members/<uuid:user_id>", api.team_member_detail),
    # roles
    path("orgs/<slug:org_slug>/roles", api.roles_route),
    path("orgs/<slug:org_slug>/roles/<str:key>", api.role_detail),
    # audit / export / ownership / onboarding
    path("orgs/<slug:org_slug>/audit", api.audit_list),
    path("orgs/<slug:org_slug>/audit/export", api.audit_export),
    path("orgs/<slug:org_slug>/security", api.org_security),
    path("orgs/<slug:org_slug>/export", api.org_export_view),
    path("orgs/<slug:org_slug>/transfer-ownership", api.transfer_ownership_view),
    path("orgs/<slug:org_slug>/onboarding", api.onboarding_detail),
    path("orgs/<slug:org_slug>/onboarding/complete", api.onboarding_complete),
]
