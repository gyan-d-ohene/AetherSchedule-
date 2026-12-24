"""Thin client for Django views to proxy mutations to the FastAPI engine
(reschedule/cancel/booking lifecycle). Forwards the caller's credentials."""
from __future__ import annotations

import os

import httpx

from core.api import ApiError

ENGINE_URL = os.environ.get("ENGINE_URL", "http://localhost:8001")


def engine_request(
    method: str,
    path: str,
    *,
    json_body: dict | None = None,
    params: dict | None = None,
    request=None,
    timeout: float = 15.0,
) -> dict:
    headers = {}
    if request is not None:
        auth = request.META.get("HTTP_AUTHORIZATION")
        if auth:
            headers["Authorization"] = auth
        api_key = request.META.get("HTTP_X_API_KEY")
        if api_key:
            headers["X-API-Key"] = api_key
    try:
        with httpx.Client(base_url=ENGINE_URL, timeout=timeout) as client:
            resp = client.request(
                method.upper(), f"/api/v1/sched{path}",
                json=json_body, params=params, headers=headers, timeout=timeout,
            )
    except httpx.HTTPError as exc:
        raise ApiError(502, "engine_unavailable", f"Scheduling engine unreachable: {exc}") from exc
    if resp.status_code >= 400:
        detail = None
        try:
            payload = resp.json()
            detail = payload.get("error") or payload.get("detail")
        except Exception:
            detail = resp.text[:300]
        raise ApiError(resp.status_code, detail.get("code", "engine_error") if isinstance(detail, dict) else "engine_error",
                       detail.get("message", "Engine error") if isinstance(detail, dict) else str(detail))
    if resp.status_code == 204 or not resp.content:
        return {}
    return resp.json()
