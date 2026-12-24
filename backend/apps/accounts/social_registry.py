"""django-allauth social authentication — environment-driven provider registry.

The SPA authenticates with the AetherSchedule JWT pair (Bearer tokens), so
the social OAuth dance finishes with a short single-use exchange code:

  1. the user clicks "Sign in with <Provider>" → Django redirects to the
     provider consent screen (allauth provider login URL);
  2. allauth completes the OAuth handshake and, via
     ``AetherAccountAdapter.get_login_redirect_url``, issues a single-use
     ``AuthToken(purpose="social_exchange")`` and redirects the browser to
     ``{FRONTEND_URL}/auth/social/callback?code=...``;
  3. the SPA POSTs the code to ``/api/v1/auth/social/exchange`` which
     consumes the token and returns the normal {access, refresh, user}
     session payload — the same contract as email/password login.

Account linking rules (duplicate-account prevention):
  * an email address already registered AND verified links the social
    account onto that existing user (SOCIALACCOUNT_EMAIL_AUTHENTICATION);
  * provider emails are trusted only when the provider reports them verified;
  * users can view and disconnect social accounts via /api/v1/auth/social/*.

Provider enablement is fully environment-driven: a provider app + OAuth
client entry is only added when its credentials exist in the environment, so
the frontend never shows a login button that cannot work.

This module MUST stay importable without Django's app registry loaded
(settings.py imports it at boot) — no allauth imports here.
"""
from __future__ import annotations

import os


# Supported social providers (all bundled with django-allauth 65.x).
# Each entry maps to: allauth app path, env credential names, and scope config.
SOCIAL_PROVIDER_CATALOG = {
    "google": {"app": "allauth.socialaccount.providers.google",
               "client_id_env": "GOOGLE_OAUTH_CLIENT_ID", "secret_env": "GOOGLE_OAUTH_CLIENT_SECRET",
               "scopes": ["openid", "email", "profile"], "label": "Google"},
    "microsoft": {"app": "allauth.socialaccount.providers.microsoft",
                  "client_id_env": "MICROSOFT_OAUTH_CLIENT_ID", "secret_env": "MICROSOFT_OAUTH_CLIENT_SECRET",
                  "extra": {"LOGIN_URL": os.environ.get("MICROSOFT_OAUTH_LOGIN_URL", "")},
                  "label": "Microsoft"},
    "github": {"app": "allauth.socialaccount.providers.github",
               "client_id_env": "GITHUB_OAUTH_CLIENT_ID", "secret_env": "GITHUB_OAUTH_CLIENT_SECRET",
               "scopes": ["user:email"], "label": "GitHub"},
    "apple": {"app": "allauth.socialaccount.providers.apple",
              "client_id_env": "APPLE_OAUTH_CLIENT_ID", "secret_env": "APPLE_OAUTH_CLIENT_SECRET",
              "requires": ["APPLE_OAUTH_TEAM_ID", "APPLE_OAUTH_KEY_ID", "APPLE_OAUTH_CERT_KEY"],
              "label": "Apple"},
    "facebook": {"app": "allauth.socialaccount.providers.facebook",
                 "client_id_env": "FACEBOOK_OAUTH_CLIENT_ID", "secret_env": "FACEBOOK_OAUTH_CLIENT_SECRET",
                 "requires": ["FACEBOOK_OAUTH_APP_VERSION"],
                 "label": "Facebook"},
    "linkedin": {"app": "allauth.socialaccount.providers.linkedin_oauth2",
                 "client_id_env": "LINKEDIN_OAUTH_CLIENT_ID", "secret_env": "LINKEDIN_OAUTH_CLIENT_SECRET",
                 "label": "LinkedIn"},
    "discord": {"app": "allauth.socialaccount.providers.discord",
                "client_id_env": "DISCORD_OAUTH_CLIENT_ID", "secret_env": "DISCORD_OAUTH_CLIENT_SECRET",
                "label": "Discord"},
    "twitter": {"app": "allauth.socialaccount.providers.twitter_oauth2",
                "client_id_env": "X_OAUTH_CLIENT_ID", "secret_env": "X_OAUTH_CLIENT_SECRET",
                "label": "X (Twitter)"},
    "gitlab": {"app": "allauth.socialaccount.providers.gitlab",
               "client_id_env": "GITLAB_OAUTH_CLIENT_ID", "secret_env": "GITLAB_OAUTH_CLIENT_SECRET",
               "label": "GitLab"},
    "bitbucket": {"app": "allauth.socialaccount.providers.bitbucket_oauth2",
                  "client_id_env": "BITBUCKET_OAUTH_CLIENT_ID", "secret_env": "BITBUCKET_OAUTH_CLIENT_SECRET",
                  "label": "Bitbucket"},
    "amazon": {"app": "allauth.socialaccount.providers.amazon",
               "client_id_env": "AMAZON_OAUTH_CLIENT_ID", "secret_env": "AMAZON_OAUTH_CLIENT_SECRET",
               "label": "Amazon"},
    "spotify": {"app": "allauth.socialaccount.providers.spotify",
                "client_id_env": "SPOTIFY_OAUTH_CLIENT_ID", "secret_env": "SPOTIFY_OAUTH_CLIENT_SECRET",
                "label": "Spotify"},
    "reddit": {"app": "allauth.socialaccount.providers.reddit",
               "client_id_env": "REDDIT_OAUTH_CLIENT_ID", "secret_env": "REDDIT_OAUTH_CLIENT_SECRET",
               "label": "Reddit"},
    "slack": {"app": "allauth.socialaccount.providers.slack",
              "client_id_env": "SLACK_OAUTH_CLIENT_ID", "secret_env": "SLACK_OAUTH_CLIENT_SECRET",
              "label": "Slack"},
    "twitch": {"app": "allauth.socialaccount.providers.twitch",
               "client_id_env": "TWITCH_OAUTH_CLIENT_ID", "secret_env": "TWITCH_OAUTH_CLIENT_SECRET",
               "label": "Twitch"},
}

def social_providers_enabled() -> dict:
    """Build allauth provider apps + settings from the environment.

    A provider is enabled only when every credential env var it needs is
    present and non-empty — the UI shows nothing for the rest. Not cached:
    INSTALLED_APPS is fixed at boot, but the providers endpoint reflects the
    current environment.
    """
    apps: list[str] = []
    providers: dict = {}
    enabled: list[dict] = []
    for key, cfg in SOCIAL_PROVIDER_CATALOG.items():
        required = [cfg["client_id_env"], cfg["secret_env"], *cfg.get("requires", [])]
        if not all(os.environ.get(name) for name in required):
            enabled.append({"id": key, "label": cfg["label"], "enabled": False})
            continue
        apps.append(cfg["app"])
        # allauth v65 reads OAuth apps from SOCIALACCOUNT_PROVIDERS[pid]["APP"]
        # (client_id/secret/...) — credentials only ever come from env vars.
        app_entry: dict = {
            "client_id": os.environ[cfg["client_id_env"]],
            "secret": os.environ[cfg["secret_env"]],
        }
        if key == "apple":
            # Apple signs client secrets with the ES256 .p8 key: team id in
            # `key`, key id in `secret`, PEM content in settings.
            app_entry["key"] = os.environ.get("APPLE_OAUTH_TEAM_ID", "")
            app_entry["settings"] = {"certificate_key": os.environ.get("APPLE_OAUTH_CERT_KEY", "")}
        entry: dict = {"APP": app_entry}
        if cfg.get("scopes"):
            entry["AUTHORIZATION_PARAMS"] = {"scope": " ".join(cfg["scopes"])}
        if cfg.get("extra"):
            entry.update({k: v for k, v in cfg["extra"].items() if v})
        providers[key] = {k: v for k, v in entry.items() if v is not None}
        enabled.append({"id": key, "label": cfg["label"], "enabled": True})
    return {"apps": apps, "providers": providers, "catalog": enabled}


