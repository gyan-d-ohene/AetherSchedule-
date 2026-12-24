from django.apps import AppConfig


class Aether2050Config(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.aether2050"
    verbose_name = "Aether 2050 (AI-proof layer)"

    def ready(self) -> None:
        # Register the 2050 webhook events into the platform registry (idempotent)
        # so schema endpoints, plan gating and tool manifests see them.
        try:
            from apps.aether2050.events import register_2050_events

            register_2050_events()
        except Exception:  # noqa: BLE001
            # during early migrations the devplatform registry may not be importable
            pass
