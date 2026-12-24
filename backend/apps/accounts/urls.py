"""URL wiring for apps.accounts — contract table docs/CONTRACTS.md §accounts.api.

Routes live under /api/v1 (included from config.urls with no nested prefix);
paths match the contract exactly, no trailing slashes. /me/notifications is
owned by the platform app and intentionally absent here.
"""
from __future__ import annotations

from django.urls import path

from apps.accounts import api

urlpatterns = [
    # --- auth lifecycle ---
    path("auth/register", api.auth_register),
    path("captcha/challenge", api.auth_captcha_challenge),
    path("auth/verify-email", api.auth_verify_email),
    path("auth/resend-verification", api.auth_resend_verification),
    path("auth/login", api.auth_login),
    path("auth/2fa/challenge", api.auth_2fa_challenge),
    path("auth/token/refresh", api.auth_token_refresh),
    path("auth/logout", api.auth_logout),
    # --- social authentication (django-allauth) ---
    path("auth/social/providers", api.social_providers),
    path("auth/social/exchange", api.social_exchange),
    path("auth/social/accounts", api.social_accounts),
    path("auth/social/accounts/<str:account_id>", api.social_account_disconnect),
    # NOTE: provider login/callback live on allauth's own routes:
    #   /accounts/<provider>/login/  and  /accounts/<provider>/login/callback/
    # (see docs/INTEGRATIONS.md); this file keeps the JWT contract endpoints.
    path("auth/forgot-password", api.auth_forgot_password),
    path("auth/reset-password", api.auth_reset_password),
    # --- profile / account ---
    path("me", api.me_profile),
    path("me/overview", api.me_overview),
    path("me/export", api.me_export),
    path("me/delete-account", api.me_delete_account),
    path("me/password", api.me_password),
    path("me/login-history", api.me_login_history),
    path("me/avatar", api.me_avatar),
    path("me/calendar-feed/rotate", api.me_calendar_feed_rotate),
    # --- sessions ---
    path("me/sessions", api.me_sessions),
    path("me/sessions/revoke-others", api.me_sessions_revoke_others),
    path("me/sessions/<uuid:session_id>", api.me_session_revoke),
    # --- 2FA ---
    path("me/2fa/enroll", api.me_2fa_enroll),
    path("me/2fa/activate", api.me_2fa_activate),
    path("me/2fa/disable", api.me_2fa_disable),
    path("me/2fa/recovery-codes/regenerate", api.me_2fa_recovery_codes_regenerate),
]
