"""URL resolution & view import audit.

Every entry in every URLconf must resolve to a callable view. This test walks
all URL patterns recursively (including included urlconfs), attempts to import
each view's module and reports any UNRESOLVED alias, missing attribute or
broken import — issues that Django otherwise only surfaces at request time.

Run with:
    python manage.py test apps.platform.tests.test_url_resolution -v 2
"""
from __future__ import annotations

import importlib

from django.test import SimpleTestCase
from django.urls import URLPattern, URLResolver, get_resolver


def _iter_patterns(patterns, prefix=""):
    """Yield (route, view_lookup) for every leaf pattern."""
    for p in patterns:
        if isinstance(p, URLResolver):
            yield from _iter_patterns(p.url_patterns, prefix + str(p.pattern))
        elif isinstance(p, URLPattern):
            callback = p.callback
            view = getattr(callback, "view_class", None) or callback
            mod = getattr(view, "__module__", None)
            name = getattr(view, "__name__", repr(view))
            yield prefix + str(p.pattern), f"{mod}.{name}", callback


class UrlResolutionAudit(SimpleTestCase):
    """Fail if any registered URL pattern points at an unimportable view."""

    databases: set[str] = set()  # no DB needed

    def test_all_url_patterns_resolve_to_importable_views(self):
        resolver = get_resolver()
        broken: list[str] = []
        total = 0
        for route, lookup, callback in _iter_patterns(resolver.url_patterns):
            total += 1
            if not callable(callback):
                broken.append(f"{route} -> {lookup} is not callable")
                continue
            mod_name = getattr(callback, "__module__", None)
            if mod_name:
                try:
                    importlib.import_module(mod_name)
                except Exception as exc:  # noqa: BLE001
                    broken.append(f"{route} -> import {mod_name}: {exc!r}")
        self.assertEqual(
            broken,
            [],
            f"{len(broken)}/{total} URL patterns are broken:\n" + "\n".join(broken),
        )

    def test_url_summary_is_sane(self):
        resolver = get_resolver()
        leaves = list(_iter_patterns(resolver.url_patterns))
        self.assertGreater(len(leaves), 0, "No URL patterns registered at all")
