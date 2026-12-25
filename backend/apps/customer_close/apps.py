from django.apps import AppConfig


class CustomerCloseConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.customer_close"
    verbose_name = "Customer Close agent (INTERNAL)"

    def ready(self) -> None:
        # Register the cc_* tools into core.local_ai's tool registry so every
        # AI calling surface can discover and execute them.
        try:
            from apps.customer_close import registry

            registry.register_all()
        except Exception:  # noqa: BLE001 — never block app boot
            pass
