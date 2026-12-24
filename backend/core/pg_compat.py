"""PostgreSQL feature shims for the SQLite CI/test path.

Production runs PostgreSQL 16 and uses the real classes:
``django.contrib.postgres`` ExclusionConstraint (no-overlap booking guards),
GistIndex, GinIndex and range fields.

CI and unit tests run with ``DB_ENGINE=sqlite`` (no Postgres service in the
CI image). This module swaps in behaviour-preserving substitutes:

  * ExclusionConstraint -> no-op constraint (overlap enforcement falls back
    to the API/engine-level validation, which also runs in production).
  * GistIndex / GinIndex -> ordinary btree indexes (the JSON containment and
    range operators are not exercised in CI).
  * DateTimeRangeField / DateRangeField -> text-backed fields storing the
    canonical ``[start,end)`` string; range SQL is never generated on sqlite.

Import rules: ALWAYS import these four names from core.pg_compat in
apps/* code instead of django.contrib.postgres directly. With
DB_ENGINE=postgres (the default, and what docker-compose sets) the module
re-exports the real django.contrib.postgres classes — zero behaviour change.
"""
from __future__ import annotations

import os


def _is_sqlite() -> bool:
    # settings._db_engine is authoritative; DB_ENGINE env is what settings read.
    return (os.environ.get("DB_ENGINE", "postgres") or "postgres").strip().lower() == "sqlite"


if not _is_sqlite():
    # Production / staging: real PostgreSQL classes, unchanged.
    from django.contrib.postgres.constraints import ExclusionConstraint
    from django.contrib.postgres.fields import DateRangeField, DateTimeRangeField
    from django.contrib.postgres.indexes import GinIndex, GistIndex

    __all__ = ["ExclusionConstraint", "GinIndex", "GistIndex", "DateTimeRangeField", "DateRangeField"]
else:
    from django.db import models
    from django.db.models import Index
    from django.db.models.constraints import CheckConstraint

    class ExclusionConstraint(models.BaseConstraint):
        """CI stand-in: renders no SQL on sqlite.

        Exclusion constraints are a PostgreSQL feature; on the CI engine the
        application-layer overlap validation (engine availability service +
        booking API) remains active, which is what CI tests exercise."""

        def __init__(self, *, name, index_type=None, expressions=None, condition=None, **kwargs):
            super().__init__(name=name)

        def constraint_sql(self, model, schema_editor):
            return None

        def create_sql(self, model, schema_editor):
            return None

        def remove_sql(self, model, schema_editor):
            return ""

        def deconstruct(self):
            path, args, kwargs = super().deconstruct()
            return "core.pg_compat.ExclusionConstraint", args, kwargs

    class _PlainIndex(Index):
        """Gist/Gin index rendered as a plain btree index on sqlite."""

        def __init__(self, *args, **kwargs):
            kwargs.pop("opclasses", None)
            super().__init__(*args, **kwargs)

    def GinIndex(*args, **kwargs):  # noqa: N802  (API-compatible factory)
        fields = kwargs.get("fields") or (args[0] if args else [])
        return _PlainIndex(fields=fields, name=kwargs.get("name"), condition=kwargs.get("condition"))

    def GistIndex(*args, **kwargs):  # noqa: N802
        fields = kwargs.get("fields") or (args[0] if args else [])
        return _PlainIndex(fields=fields, name=kwargs.get("name"), condition=kwargs.get("condition"))

    class _TextRangeField(models.TextField):
        """Stores ranges as '[start,end)' text on sqlite. The scheduling
        engine never runs against sqlite, so no range SQL is generated."""

        empty_strings_allowed = False
        null = True

        def get_prep_value(self, value):
            if value is None:
                return None
            if isinstance(value, str):
                return value
            lower, upper = "", ""
            if hasattr(value, "lower") and hasattr(value, "upper"):
                lower = str(value.lower) if value.lower is not None else ""
                upper = str(value.upper) if value.upper is not None else ""
            return f"[{lower},{upper})"

    class DateTimeRangeField(_TextRangeField):
        pass

    class DateRangeField(_TextRangeField):
        pass

    __all__ = ["ExclusionConstraint", "GinIndex", "GistIndex", "DateTimeRangeField", "DateRangeField"]


# --- vendor-conditional migration operations ------------------------------------------

from django.db.migrations import RunSQL as _RunSQL


class VendorSQL(_RunSQL):
    """RunSQL that executes only on PostgreSQL; a silent no-op on the SQLite
    CI engine (ALTER TABLE ... SET DEFAULT / ::jsonb casts etc. are PG DDL).
    Used by schema-alignment migrations that only matter for the engine."""

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor == "postgresql":
            super().database_forwards(app_label, schema_editor, from_state, to_state)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor == "postgresql":
            super().database_backwards(app_label, schema_editor, from_state, to_state)
