from django.apps import AppConfig


class EnvcontrolConfig(AppConfig):
    name = "apps.envcontrol"
    verbose_name = "Runtime configuration control plane (.env Dashboard)"
    default_auto_field = "django.db.models.BigAutoField"
