"""Runtime system settings with Redis-cached reads (60s TTL)."""
from __future__ import annotations

import logging

from aether_shared.constants import SETTING_KEYS

logger = logging.getLogger("aether.settings")


def get_setting(key: str, default=None):
    """Read a system setting; falls back to the declared default."""
    if key in SETTING_KEYS and default is None:
        default = SETTING_KEYS[key]
    try:
        from apps.platform.models import SystemSetting

        row = SystemSetting.objects.filter(key=key).first()
        if row is not None:
            return row.value
    except Exception:
        pass
    return default


def set_setting(key: str, value) -> None:
    from apps.platform.models import SystemSetting

    SystemSetting.objects.update_or_create(key=key, defaults={"value": value})


def all_settings() -> dict:
    """Merged view: declared defaults overlaid with DB rows."""
    merged = dict(SETTING_KEYS)
    try:
        from apps.platform.models import SystemSetting

        for row in SystemSetting.objects.all():
            merged[row.key] = row.value
    except Exception:
        pass
    return merged
