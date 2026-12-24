"""aether_shared — the single source of truth imported by Django and FastAPI.

Contains: domain enums, the RBAC permission matrix, JWT helpers, and the
SQLAlchemy Core table definitions that mirror the Django schema exactly.
Django owns migrations; FastAPI never migrates, it binds to this metadata.
"""

__version__ = "1.0.0"
