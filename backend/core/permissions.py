"""RBAC resolution: membership -> role -> permission set (custom roles supported).

System roles are defined in aether_shared.constants.ROLE_PERMISSIONS; orgs may
define custom roles in the ``roles`` table whose permissions replace the base
set. Resolution is cached in Redis for 60 seconds and invalidated on change.
"""
from __future__ import annotations

import json

from aether_shared.constants import ROLE_PERMISSIONS

from core.ratelimit import redis_client

CACHE_TTL = 60


def _cache_key(org_id: str, role_key: str) -> str:
    return f"orgperm:{org_id}:{role_key}"


def resolve_permissions(org_id: str | None, role_key: str) -> list[str]:
    if org_id is None:
        return []
    if role_key in ROLE_PERMISSIONS:
        return list(ROLE_PERMISSIONS[role_key])

    r = redis_client()
    cached = r.get(_cache_key(org_id, role_key))
    if cached:
        return json.loads(cached)

    from apps.orgs.models import Role

    perms: list[str] = []
    role = Role.objects.filter(org_id=org_id, key=role_key).first()
    if role:
        perms = list(role.permissions or [])
    r.setex(_cache_key(org_id, role_key), CACHE_TTL, json.dumps(perms))
    return perms


def invalidate_role_cache(org_id: str | None = None, role_key: str | None = None) -> None:
    r = redis_client()
    if org_id and role_key:
        r.delete(_cache_key(org_id, role_key))
    elif org_id:
        for key in r.scan_iter(f"orgperm:{org_id}:*"):
            r.delete(key)
    else:
        for key in r.scan_iter("orgperm:*"):
            r.delete(key)


def has_permission(role_key: str, org_id: str | None, perm: str) -> bool:
    perms = resolve_permissions(org_id, role_key)
    if "platform.*" in perms:
        return True
    return perm in perms


def has_any_permission(role_key: str, org_id: str | None, perms: list[str]) -> bool:
    resolved = set(resolve_permissions(org_id, role_key))
    if "platform.*" in resolved:
        return True
    return bool(resolved.intersection(perms))
