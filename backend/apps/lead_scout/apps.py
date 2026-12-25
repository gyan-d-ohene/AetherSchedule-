from django.apps import AppConfig


class LeadScoutConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.lead_scout"
    verbose_name = "Lead Scout (Hunter)"

    def ready(self) -> None:
        # Register the scout tools with the shared local-AI tool registry
        # (lazy import to avoid touching the DB at boot).
        try:
            from apps.lead_scout import registry  # noqa: F401
        except Exception:  # noqa: BLE001 — a broken registry must never block boot
            import logging

            logging.getLogger("aether.scout").exception("lead_scout tool registry failed to load")
