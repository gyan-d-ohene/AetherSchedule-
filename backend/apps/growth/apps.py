"""Growth Engine app config."""
from __future__ import annotations

from django.apps import AppConfig


class GrowthConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.growth"
    verbose_name = "Growth Engine (Self-Driving Profile, Radar, Outcome AI)"
