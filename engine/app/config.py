"""Engine configuration loaded from the process environment."""
from __future__ import annotations

from functools import lru_cache
from urllib.parse import quote_plus

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Bootstrap-store configuration is loaded into the process environment
    # by the entrypoint (see
    # aether_shared.bootstrap_store); operational settings come from the
    # runtime config service, not from this pydantic model.
    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    app_name: str = "AetherSchedule Engine"

    # secrets (shared with Django)
    secret_key: str = "insecure-dev-key"
    jwt_secret: str = "insecure-dev-key"

    # postgres
    postgres_host: str = "postgres"
    postgres_port: int = 5432
    postgres_db: str = "aether"
    postgres_user: str = "aether"
    postgres_password: str = ""

    # redis
    redis_url: str = "redis://redis:6379/0"

    # v3.2 developer platform (feature 93): optional READ-REPLICA DSN used
    # ONLY for slot-listing reads when a read replica is configured.
    # Empty = everything runs on the primary. Writes and all other routes
    # always use the primary — see app.db.get_read_engine.
    replica_dsn: str = ""

    site_url: str = "http://localhost:8000"

    # 4.1: dev-mode flag for the engine. When false (production default), the
    # hardcoded localhost SPA origins are dropped from CORS — an engine
    # deployed behind nginx must not answer preflights for arbitrary local
    # dev servers. Set ENGINE_DEBUG=1 in local development only.
    engine_debug: bool = False

    # scheduling defaults
    hold_ttl_minutes: int = 10

    @property
    def sqlalchemy_dsn(self) -> str:
        """Primary (read/write) DSN. Credentials are URL-quoted so passwords
        containing '/', '@', ':' etc. cannot corrupt the URI."""
        if self.postgres_host.startswith("/"):
            return (
                f"postgresql+psycopg:///{self.postgres_db}"
                f"?host={quote_plus(self.postgres_host)}&user={quote_plus(self.postgres_user)}"
            )
        return (
            f"postgresql+psycopg://{quote_plus(self.postgres_user)}:{quote_plus(self.postgres_password)}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
