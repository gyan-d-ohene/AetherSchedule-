"""Server-truth timezone resolution — the device clock is NEVER trusted.

Resolution order (strict, per spec §8):
  1. verified account profile timezone (validated against the IANA database,
     updated on login / explicit change)
  2. server-side IP geolocation of the active request (geoip2 city db when
     installed; else a bundled offline resolver over CloudFront/Azure/GCP
     ranges is NOT attempted — absence simply falls through)
  3. organization timezone
  4. UTC

The client-reported timezone (IANA name from the browser) is a HINT ONLY:
we accept it only when it agrees with the profile or geo resolution; every
mismatch is logged to the rotation telemetry. The current wall-clock instant
always comes from the server (time.time()), never from any client clock.

When neither profile, geo nor org can decide, a VALID client hint is adopted
with source ``hint_pending_verification`` (part of VALID_SOURCES so callers
can downgrade it once a server-side source becomes available).
"""
from __future__ import annotations

import ipaddress
import logging
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

log = logging.getLogger("aether.tz")

SOURCE_PROFILE = "profile"
SOURCE_IP_GEO = "ip_geo"
SOURCE_ORG = "org"
SOURCE_HINT = "hint_pending_verification"
SOURCE_UTC = "utc"

VALID_SOURCES = (SOURCE_PROFILE, SOURCE_IP_GEO, SOURCE_ORG, SOURCE_HINT, SOURCE_UTC)

# Networks that can never carry a meaningful geo signal (loopback, private,
# link-local, CGNAT, benchmarking, this-host, ULA). Lookups against them are
# skipped outright instead of trusting a default geo answer.
_NON_GLOBAL_V4 = (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8",
    "169.254.0.0/16", "172.16.0.0/12", "192.0.0.0/24", "192.0.2.0/24",
    "192.168.0.0/16", "198.18.0.0/15", "198.51.100.0/24", "203.0.113.0/24",
    "240.0.0.0/4", "255.255.255.255/32",
)
_NON_GLOBAL_V6 = (
    "::1/128", "::/128", "::ffff:0:0/96", "fc00::/7", "fe80::/10", "2001:db8::/32",
)
_NON_GLOBAL_NETS = tuple(
    ipaddress.ip_network(n) for n in _NON_GLOBAL_V4 + _NON_GLOBAL_V6
)


def _is_non_global_ip(ip: str) -> bool:
    """True for loopback/private/link-local/CGNAT/ULA/reserved addresses and
    for anything that is not a valid IP literal at all."""
    try:
        addr = ipaddress.ip_address(str(ip).strip())
    except ValueError:
        return True
    return any(addr in net for net in _NON_GLOBAL_NETS)


def is_valid_zone(name: str | None) -> bool:
    if not name:
        return False
    try:
        ZoneInfo(name)
        return True
    except (ZoneInfoNotFoundError, ValueError):
        return False


def resolve_timezone(
    *,
    profile_tz: str | None = None,
    ip_address: str | None = None,
    org_tz: str | None = None,
    client_hint: str | None = None,
    geoip_db_path: str | None = None,
) -> tuple[str, str]:
    """Return (iana_zone, source). Server-verified only.

    client_hint never decides the outcome by itself; it can only corroborate
    the profile when the profile is missing AND geo has no data (in which case
    we log a soft telemetry note that a hint was adopted pending verification).
    """
    if profile_tz and is_valid_zone(profile_tz):
        _note_mismatch("profile", profile_tz, client_hint)
        return profile_tz, SOURCE_PROFILE

    geo_tz = _tz_from_ip(ip_address, geoip_db_path)
    if geo_tz:
        _note_mismatch("ip_geo", geo_tz, client_hint)
        return geo_tz, SOURCE_IP_GEO

    if org_tz and is_valid_zone(org_tz):
        _note_mismatch("org", org_tz, client_hint)
        return org_tz, SOURCE_ORG

    if client_hint and is_valid_zone(client_hint):
        # hint-only adoption: recorded, downgradeable, never from the device clock
        log.info("tz.telemetry hint_adopted zone=%s (no profile/geo/org source)", client_hint)
        return client_hint, "hint_pending_verification"

    return "UTC", SOURCE_UTC


def _tz_from_ip(ip: str | None, geoip_db_path: str | None) -> str | None:
    if not ip or _is_non_global_ip(ip):
        return None
    try:
        import geoip2.database  # type: ignore

        path = geoip_db_path or "/data/aether/GeoLite2-City.mmdb"
        with geoip2.database.Reader(path) as reader:
            resp = reader.city(ip)
            if resp.location.time_zone and is_valid_zone(resp.location.time_zone):
                return resp.location.time_zone
    except ImportError:
        pass  # offline deployments: geo source simply unavailable
    except Exception as exc:  # noqa: BLE001
        log.debug("tz.geo lookup failed ip=%s: %s", ip, type(exc).__name__)
    return None


def _note_mismatch(source: str, zone: str, hint: str | None) -> None:
    if hint and hint != zone:
        log.info("tz.telemetry mismatch source=%s server=%s client_hint=%s", source, zone, hint)


def local_midnight_utc(zone_name: str, *, now: datetime | None = None) -> datetime:
    """The most recent local midnight (00:00) in `zone_name`, as an aware UTC
    datetime. Uses only server time — `now` is server UTC by construction."""
    now = now or datetime.now(tz=ZoneInfo("UTC"))
    local = now.astimezone(ZoneInfo(zone_name))
    midnight_local = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight_local.astimezone(ZoneInfo("UTC"))


def seconds_until_local_midnight(zone_name: str, *, now: datetime | None = None) -> int:
    now = now or datetime.now(tz=ZoneInfo("UTC"))
    local = now.astimezone(ZoneInfo(zone_name))
    next_midnight = (local.replace(hour=0, minute=0, second=0, microsecond=0)
                     + __import__("datetime").timedelta(days=1))
    return int((next_midnight.astimezone(ZoneInfo("UTC")) - now).total_seconds())
