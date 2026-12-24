"""django-allauth adapters — bridge allauth flows onto the JWT SPA contract.

The SPA authenticates with the AetherSchedule JWT pair, so a completed social
login issues a single-use exchange code and redirects the browser to
{FRONTEND_URL}/auth/social/callback?code=... — see apps/accounts/social.py
docs. Provider enablement lives in apps/accounts/social_registry.py.
"""
from allauth.account.adapter import DefaultAccountAdapter
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter


class AetherAccountAdapter(DefaultAccountAdapter):
    """Redirects completed social auth (and any allauth flow) to the SPA."""

    def get_login_redirect_url(self, request) -> str:
        return _exchange_redirect(request)

    def get_signup_redirect_url(self, request) -> str:
        return _exchange_redirect(request)

    def get_logout_redirect_url(self, request) -> str:
        return (os.environ.get("FRONTEND_URL") or "/").rstrip("/")


def _exchange_redirect(request) -> str:
    """Issue a single-use exchange code and redirect the SPA with it."""
    from django.conf import settings

    user = getattr(request, "user", None)
    frontend = (os.environ.get("FRONTEND_URL") or settings.FRONTEND_URL or "/").rstrip("/")
    if user is None or not getattr(user, "is_authenticated", False):
        return f"{frontend}/login?social=failed"
    try:
        from django.utils import timezone

        from aether_shared.utils import utcnow
        from aether_shared.utils import hash_token as _hash
        import secrets as _secrets

        from apps.accounts.models import AuthToken

        raw = _secrets.token_urlsafe(32)
        AuthToken.objects.create(
            user=user, purpose="social_exchange", token_hash=_hash(raw),
            expires_at=utcnow() + timezone.timedelta(minutes=5))
        return f"{frontend}/auth/social/callback?code={raw}"
    except Exception:
        return f"{frontend}/login?social=failed"


class AetherSocialAccountAdapter(DefaultSocialAccountAdapter):
    """Social signup/linking policy.

    Duplicate-account prevention: when a provider-verified email matches an
    existing AetherSchedule account, allauth (with SOCIALACCOUNT_EMAIL_
    AUTHENTICATION configured in settings) authenticates that existing user
    instead of creating a second record. Unverified provider emails never
    link or sign up.
    """

    def is_open_for_signup(self, request, sociallogin):
        email = (getattr(sociallogin, "account", None) and (sociallogin.account.user and sociallogin.account.user.email)) or ""
        # Provider must state the email is verified for a brand-new signup.
        email_addr = getattr(sociallogin, "user", None) and getattr(sociallogin.user, "email", "")
        if email_addr:
            return bool(sociallogin.email_addresses and
                        any(a.email == email_addr and a.verified for a in sociallogin.email_addresses))
        return False
