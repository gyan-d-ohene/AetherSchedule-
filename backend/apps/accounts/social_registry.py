"""django-allauth social authentication — GOOGLE ONLY (Directive 8).

Lean-stack rule: exactly ONE identity provider. Google serves both sides:
  * consumer "Me"-side sign-in (instant signup, email+profile scopes only);
  * verified identity for marketplace sellers (domain check on top).

The SPA authenticates with the AetherSchedule JWT pair (Bearer tokens), so
the social OAuth dance finishes with a short single-use exchange code:

  1. the user clicks "Sign in with Google" → Django redirects to the
     provider consent screen (allauth provider login URL);
  2. allauth completes the OAuth handshake and, via
     ``AetherAccountAdapter.get_login_redirect_url``, issues a single-use
     ``AuthToken(purpose="social_exchange")`` and redirects the browser to
     ``{FRONTEND_URL}/auth/social/callback?code=...``;
  3. the SPA POSTs the code to ``/api/v1/auth/social/exchange`` which
     consumes the token and returns the normal {access, refresh, user}
     session payload — the same contract as email/password login.

Account linking rules (duplicate-account prevention):
  * an email address already registered AND verified links the Google
    account onto that existing user (SOCIALACCOUNT_EMAIL_AUTHENTICATION);
  * Google emails are trusted only when reported verified;
  * users can view and disconnect the account via /api/v1/auth/social/*.

Provider enablement is environment-driven: Google is enabled only when its
OAuth credentials exist, so the frontend never shows a button that cannot
work. All other providers were removed in the platform evolution.

This module MUST stay importable without Django's app registry loaded
(settings.py imports it at boot) — no allauth imports here.
"""
from __future__ import annotations

import os

GOOGLE_SCOPES = ["openid", "email", "profile"]  # minimal scopes only (Directive 8)


def social_providers_enabled() -> dict:
    """Build allauth provider settings from the environment — Google only."""
    client_id = os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "")
    secret = os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET", "")
    enabled = bool(client_id and secret)
    catalog = [{
        "id": "google",
        "label": "Google",
        "enabled": enabled,
        "note": "Single sign-on for the consumer side + seller identity for the marketplace.",
    }]
    return {
        "apps": ["allauth.socialaccount.providers.google"] if enabled else [],
        "providers": {
            "google": {
                "APP": {"client_id": client_id, "secret": secret},
                "AUTHORIZATION_PARAMS": {"scope": " ".join(GOOGLE_SCOPES)},
            }
        } if enabled else {},
        "catalog": catalog,
    }
