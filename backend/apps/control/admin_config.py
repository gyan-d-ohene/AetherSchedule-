"""AdminConfig wiring — INSTALLED_APPS entry replacing 'django.contrib.admin'.

Lives in its own module so apps.control.apps keeps exactly ONE default
AppConfig (ControlConfig) for the plain 'apps.control' entry.
"""
from django.contrib.admin.apps import AdminConfig


class AetherAdminConfig(AdminConfig):
    """Mounts the hardened AetherAdminSite (apps.control.admin_site) as THE
    admin site instance; every @admin.register in the codebase attaches to
    it. default_site is a string reference, resolved lazily after app
    loading — admin_site.py imports no app models at module level."""
    default_site = "apps.control.admin_site.AetherAdminSite"
