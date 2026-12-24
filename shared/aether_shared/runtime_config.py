"""Runtime configuration service — the single source of truth for every
operational setting, kill switch and rotating secret (v3.0 ".env Dashboard").

One implementation, three consumers: Django (writes + reads), the FastAPI
engine (reads), Celery workers (reads + task guards). No one imports Django
here; Postgres is reached with SQLAlchemy Core (psycopg driver) and cache/
propagation goes through Redis.

Design:

  Postgres          aether_runtime_config      key -> value_json / value_enc
                    aether_system_state        master kill, surfaces, version
                    aether_surface_switch      granular surface registry
  Redis cache       aether:cfg:version         global monotonically-increasing
                    aether:cfg:state           JSON blob of SystemState
                    aether:cfg:items           JSON blob of non-secret items
                    aether:cfg:sec:<key>       encrypted secret values
  Propagation       writers bump the version, publish "config:changed" on
                    pub/sub; readers subscribe AND check the version on every
                    request (belt and braces — a missed pub/sub still heals on
                    the next request).
  Secrets           MultiFernet([primary, previous...]) from the bootstrap
                    ring; stored encrypted (value_enc), returned NEVER to the
                    client — only masked fingerprints.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any

log = logging.getLogger("aether.runtime_config")

REDIS_PREFIX = "aether:cfg"
PUBSUB_CHANNEL = "config:changed"
GRACE_SECONDS = 600  # old rotating-secret grace window (10 min)

SURFACES = (
    "public_site", "host_app", "api", "operator_console", "admin",
    "webhooks", "workers", "notifications", "registration",
)

DORMANT_STATE = {
    "master_kill": True,          # SYSTEM_ACTIVE=false — dormant boot
    "kill_all": False,
    "surfaces": {s: False for s in SURFACES},
    "maintenance_message": "AetherSchedule is being set up. Please check back shortly.",
    "config_version": 1,
    "setup_mode": True,
    "updated_at": None,
}

# --------------------------------------------------------------------------------------
# low-level connections (lazy, no framework imports)
# --------------------------------------------------------------------------------------

_engine = None
_redis = None
_lock = threading.RLock()


def _sqla_engine():
    global _engine
    with _lock:
        if _engine is None:
            from sqlalchemy import create_engine

            url = _bootstrap_dsn()
            _engine = create_engine(url, pool_pre_ping=True, future=True)
        return _engine


def _bootstrap_dsn() -> str:
    import os

    from aether_shared.bootstrap_store import load_bootstrap

    load_bootstrap()
    if os.environ.get("DATABASE_URL"):
        return os.environ["DATABASE_URL"].replace("postgres://", "postgresql://", 1)
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    db = os.environ.get("POSTGRES_DB", "aether")
    user = os.environ.get("POSTGRES_USER", "aether")
    pw = os.environ.get("POSTGRES_PASSWORD", "")
    if host.startswith("/"):
        # unix socket: file name is .s.PGSQL.<port>, so the port must ride along
        return f"postgresql:///{db}?host={host}&port={port}&user={user}"
    from urllib.parse import quote_plus

    return f"postgresql://{quote_plus(user)}:{quote_plus(pw)}@{host}:{port}/{db}"


def cfg_redis():
    global _redis
    with _lock:
        if _redis is None:
            import os

            import redis as redislib

            from aether_shared.bootstrap_store import load_bootstrap

            load_bootstrap()
            _redis = redislib.Redis.from_url(
                os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
                decode_responses=True,
                socket_connect_timeout=2,
                socket_timeout=2,
            )
        return _redis


# --------------------------------------------------------------------------------------
# secret encryption (MultiFernet ring from bootstrap)
# --------------------------------------------------------------------------------------

def _fernet():
    global _FERNET
    if _FERNET is None:
        import os

        from cryptography.fernet import Fernet, MultiFernet

        from aether_shared.bootstrap_store import load_bootstrap

        load_bootstrap()
        keys = []
        primary = os.environ.get("FERNET_KEY") or os.environ.get("AETHER_FERNET_KEY") or os.environ.get("BOOTSTRAP_FERNET_KEY")
        if primary:
            keys.append(Fernet(primary))
        extra = os.environ.get("FERNET_PREVIOUS_KEYS", "")
        for k in [x.strip() for x in extra.split(",") if x.strip()]:
            keys.append(Fernet(k))
        if not keys:
            # No ephemeral fallback: a per-boot random key silently destroyed
            # every encrypted value at the next restart. Rotation of runtime
            # secrets simply stays disabled until a FERNET_KEY is configured.
            raise RuntimeError(
                "No FERNET_KEY configured — runtime secret encryption unavailable. "
                "Run scripts/bootstrap_setup.py to create one."
            )
        _FERNET = MultiFernet(keys)
    return _FERNET


_FERNET = None


def encrypt_secret(plaintext: str) -> str:
    return _fernet().encrypt(plaintext.encode()).decode()


def decrypt_secret(token: str) -> str:
    return _fernet().decrypt(token.encode(), ttl=None).decode()


def mask_secret(value: str | None, keep: int = 4) -> str:
    if not value:
        return ""
    if len(value) <= keep:
        return "*" * len(value)
    return "…" + value[-keep:]


# --------------------------------------------------------------------------------------
# SQL (tables created by Django migration 0001; readers tolerate absence)
# --------------------------------------------------------------------------------------

def _ensure_tables(engine) -> None:
    from sqlalchemy import text

    with engine.connect() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS aether_system_state (
                id smallint PRIMARY KEY DEFAULT 1 CHECK (id = 1),
                master_kill boolean NOT NULL DEFAULT true,
                kill_all boolean NOT NULL DEFAULT false,
                surfaces_json jsonb NOT NULL DEFAULT '{}'::jsonb,
                maintenance_message text NOT NULL DEFAULT '',
                setup_mode boolean NOT NULL DEFAULT true,
                config_version bigint NOT NULL DEFAULT 1,
                updated_at timestamptz NOT NULL DEFAULT now()
            )"""))
        conn.execute(text("""
            INSERT INTO aether_system_state
                (id, master_kill, kill_all, surfaces_json, maintenance_message,
                 setup_mode, config_version, updated_at)
            VALUES (1, true, false, '{}'::jsonb, '', true, 1, now())
            ON CONFLICT (id) DO NOTHING"""))
        # Django migrations create these columns WITHOUT database-level
        # defaults, so a bare "INSERT (id)" row would violate NOT NULL before
        # the conflict guard ever fires. Insert the complete default row.
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS aether_runtime_config (
                key varchar(128) PRIMARY KEY,
                value_json jsonb,
                value_enc text,
                is_secret boolean NOT NULL DEFAULT false,
                category varchar(48) NOT NULL DEFAULT 'general',
                description text NOT NULL DEFAULT '',
                updated_by varchar(128) NOT NULL DEFAULT 'system',
                updated_at timestamptz NOT NULL DEFAULT now(),
                version bigint NOT NULL DEFAULT 1
            )"""))
        conn.commit()


# --------------------------------------------------------------------------------------
# reads (cached)
# --------------------------------------------------------------------------------------

def get_config_version() -> int:
    """Per-request version check — cheap; cache heals when versions differ."""
    try:
        r = cfg_redis()
        v = r.get(f"{REDIS_PREFIX}:version")
        if v is not None:
            return int(v)
    except Exception:  # noqa: BLE001
        pass
    state = _db_state()
    _cache_state(state)
    return int(state.get("config_version", 1))


def get_system_state(*, force: bool = False) -> dict:
    try:
        if not force:
            raw = cfg_redis().get(f"{REDIS_PREFIX}:state")
            if raw:
                return json.loads(raw)
    except Exception:  # noqa: BLE001
        pass
    state = _db_state()
    _cache_state(state)
    return state


def _db_state() -> dict:
    try:
        engine = _sqla_engine()
        _ensure_tables(engine)
        from sqlalchemy import text

        with engine.connect() as conn:
            row = conn.execute(text(
                "SELECT master_kill, kill_all, surfaces_json, maintenance_message, "
                "setup_mode, config_version, updated_at FROM aether_system_state WHERE id=1"
            )).mappings().first()
        if not row:
            return dict(DORMANT_STATE)
        return {
            "master_kill": bool(row["master_kill"]),
            "kill_all": bool(row["kill_all"]),
            "surfaces": row["surfaces_json"] if isinstance(row["surfaces_json"], dict) else json.loads(row["surfaces_json"] or "{}"),
            "maintenance_message": row["maintenance_message"] or "",
            "setup_mode": bool(row["setup_mode"]),
            "config_version": int(row["config_version"] or 1),
            "updated_at": str(row["updated_at"]) if row["updated_at"] else None,
        }
    except Exception as exc:  # noqa: BLE001
        log.warning("runtime_config: state read failed (%s) — fail-closed dormant", type(exc).__name__)
        return dict(DORMANT_STATE)


def _cache_state(state: dict) -> None:
    try:
        pipe = cfg_redis().pipeline()
        pipe.set(f"{REDIS_PREFIX}:state", json.dumps(state, default=str))
        pipe.set(f"{REDIS_PREFIX}:version", int(state.get("config_version", 1)))
        pipe.execute()
    except Exception:  # noqa: BLE001
        pass


def is_surface_open(surface: str) -> bool:
    """Full-shutdown semantics: KILL_ALL closes everything except nothing;
    MASTER_KILL (SYSTEM_ACTIVE=false) closes everything except the operator
    console path used for the emergency unlock (handled at middleware level)."""
    state = get_system_state()
    if state.get("kill_all"):
        return False
    if state.get("master_kill"):
        return False
    return bool(state.get("surfaces", {}).get(surface, False))


def is_enabled(flag: str, default: bool = False) -> bool:
    """Feature flag lookup. The API-surface gate is enforced centrally in the
    Django/FastAPI middleware (not per-flag here); worker-side flags such as
    ``worker_jobs`` additionally short-circuit when the master kill is on, so
    stopped systems really stop doing background work."""
    if flag == "worker_jobs":
        state = get_system_state()
        if state.get("kill_all") or state.get("master_kill"):
            return False
    val = get_config(f"flag:{flag}", default)
    return bool(val)


def get_config(key: str, default: Any = None) -> Any:
    cache = _items_cache()
    if key in cache:
        return cache[key]
    val = _db_get(key)
    if val is None:
        return default
    return val


def _items_cache() -> dict:
    try:
        raw = cfg_redis().get(f"{REDIS_PREFIX}:items")
        if raw:
            return json.loads(raw)
    except Exception:  # noqa: BLE001
        pass
    items = _db_items()
    try:
        cfg_redis().set(f"{REDIS_PREFIX}:items", json.dumps(items, default=str), ex=3600)
    except Exception:  # noqa: BLE001
        pass
    return items


def _db_items() -> dict:
    try:
        engine = _sqla_engine()
        _ensure_tables(engine)
        from sqlalchemy import text

        with engine.connect() as conn:
            rows = conn.execute(text(
                "SELECT key, value_json FROM aether_runtime_config "
                "WHERE is_secret = false AND value_json IS NOT NULL"
            )).all()
        return {k: v if isinstance(v, (dict, list)) else _maybe_json(v) for k, v in rows}
    except Exception:  # noqa: BLE001
        return {}


def _maybe_json(v):
    try:
        return json.loads(v) if isinstance(v, str) else v
    except Exception:  # noqa: BLE001
        return v


def _db_get(key: str) -> Any:
    try:
        engine = _sqla_engine()
        _ensure_tables(engine)
        from sqlalchemy import text

        with engine.connect() as conn:
            row = conn.execute(text(
                "SELECT value_json FROM aether_runtime_config WHERE key = :k"
            ), {"k": key}).scalar()
        return _maybe_json(row) if row is not None else None
    except Exception:  # noqa: BLE001
        return None


def get_secret(key: str, default: str = "") -> str:
    """Decrypt-on-read for RuntimeConfig secrets; falls back to bootstrap
    env keys for BOOTSTRAP_* names (those never live in Postgres)."""
    import os

    if key.startswith("BOOTSTRAP_"):
        return os.environ.get(key, default)
    try:
        enc = cfg_redis().get(f"{REDIS_PREFIX}:sec:{key}")
        if enc is None:
            engine = _sqla_engine()
            _ensure_tables(engine)
            from sqlalchemy import text

            with engine.connect() as conn:
                enc = conn.execute(text(
                    "SELECT value_enc FROM aether_runtime_config WHERE key = :k AND is_secret"
                ), {"k": key}).scalar()
            if enc:
                cfg_redis().set(f"{REDIS_PREFIX}:sec:{key}", enc, ex=3600)
        if not enc:
            return default
        return decrypt_secret(enc)
    except Exception:  # noqa: BLE001
        return default


# --------------------------------------------------------------------------------------
# writes (Postgres -> bump version -> publish)
# --------------------------------------------------------------------------------------

def put_config(key: str, value: Any, *, is_secret: bool = False,
               category: str = "general", description: str = "",
               updated_by: str = "system") -> dict:
    engine = _sqla_engine()
    _ensure_tables(engine)
    from sqlalchemy import text

    enc = encrypt_secret(str(value)) if is_secret else None
    vj = None if is_secret else json.dumps(value)
    with engine.begin() as conn:
        row = conn.execute(text(
            "INSERT INTO aether_runtime_config "
            "  (key, value_json, value_enc, is_secret, category, description, updated_by, version) "
            "VALUES (:k, :vj, :ve, :s, :c, :d, :u, 1) "
            "ON CONFLICT (key) DO UPDATE SET "
            "  value_json = :vj, value_enc = :ve, is_secret = :s, category = :c, "
            "  description = :d, updated_by = :u, version = aether_runtime_config.version + 1, "
            "  updated_at = now() RETURNING version"
        ), {"k": key, "vj": vj, "ve": enc, "s": is_secret, "c": category,
            "d": description, "u": updated_by}).scalar()
    _invalidate(key, is_secret)
    return {"key": key, "version": int(row)}


def delete_config(key: str) -> None:
    engine = _sqla_engine()
    from sqlalchemy import text

    with engine.begin() as conn:
        conn.execute(text("DELETE FROM aether_runtime_config WHERE key = :k"), {"k": key})
    _invalidate(key, True)
    _invalidate(key, False)


def put_state(*, master_kill: bool | None = None, kill_all: bool | None = None,
              surfaces: dict | None = None, maintenance_message: str | None = None,
              setup_mode: bool | None = None) -> dict:
    engine = _sqla_engine()
    _ensure_tables(engine)
    from sqlalchemy import text

    with engine.begin() as conn:
        if master_kill is not None:
            conn.execute(text("UPDATE aether_system_state SET master_kill = :v WHERE id=1"), {"v": master_kill})
        if kill_all is not None:
            conn.execute(text("UPDATE aether_system_state SET kill_all = :v WHERE id=1"), {"v": kill_all})
        if surfaces is not None:
            conn.execute(text(
                "UPDATE aether_system_state SET surfaces_json = CAST(:s AS jsonb) WHERE id=1"
            ), {"s": json.dumps(surfaces)})
        if maintenance_message is not None:
            conn.execute(text("UPDATE aether_system_state SET maintenance_message = :m WHERE id=1"),
                         {"m": maintenance_message})
        if setup_mode is not None:
            conn.execute(text("UPDATE aether_system_state SET setup_mode = :v WHERE id=1"), {"v": setup_mode})
        row = conn.execute(text(
            "UPDATE aether_system_state SET config_version = config_version + 1, updated_at = now() "
            "WHERE id=1 RETURNING config_version"
        )).scalar()
        state = conn.execute(text(
            "SELECT master_kill, kill_all, surfaces_json, maintenance_message, setup_mode, "
            "config_version, updated_at FROM aether_system_state WHERE id=1"
        )).mappings().first()
    surfaces_json = state["surfaces_json"]
    out = {
        "master_kill": bool(state["master_kill"]),
        "kill_all": bool(state["kill_all"]),
        "surfaces": surfaces_json if isinstance(surfaces_json, dict) else json.loads(surfaces_json or "{}"),
        "maintenance_message": state["maintenance_message"],
        "setup_mode": bool(state["setup_mode"]),
        "config_version": int(state["config_version"]),
        "updated_at": str(state["updated_at"]),
    }
    _cache_state(out)
    publish_change()
    return out


def _invalidate(key: str, is_secret: bool) -> None:
    try:
        r = cfg_redis()
        if is_secret:
            r.delete(f"{REDIS_PREFIX}:sec:{key}")
        else:
            r.delete(f"{REDIS_PREFIX}:items")
        publish_change()
    except Exception:  # noqa: BLE001
        pass


def publish_change() -> None:
    """Notify all subscribers (Django / engine / celery) that config changed."""
    try:
        cfg_redis().publish(PUBSUB_CHANNEL, str(int(time.time())))
    except Exception:  # noqa: BLE001
        pass


# --------------------------------------------------------------------------------------
# subscriber helpers (engine / workers)
# --------------------------------------------------------------------------------------

class ConfigWatcher:
    """Background pub/sub listener: keeps local caches warm and lets callers
    register callbacks that fire on every config change (zero-restart live
    propagation). Falls back to periodic polling if pub/sub is unavailable."""

    def __init__(self, poll_seconds: float = 15.0):
        self.poll_seconds = poll_seconds
        self.callbacks: list = []
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._last_version = -1

    def on_change(self, fn) -> None:
        self.callbacks.append(fn)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="aether-config-watcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _fire(self) -> None:
        for fn in self.callbacks:
            try:
                fn()
            except Exception:  # noqa: BLE001
                log.exception("config watcher callback failed")

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                r = cfg_redis()
                pubsub = r.pubsub(ignore_subscribe_messages=True)
                pubsub.subscribe(PUBSUB_CHANNEL)
                pubsub.get_message(timeout=self.poll_seconds)
                self._fire()
                while not self._stop.is_set():
                    msg = pubsub.get_message(timeout=self.poll_seconds)
                    if msg:
                        self._fire()
                    else:
                        # heartbeat version check heals missed messages
                        v = get_config_version()
                        if self._last_version != -1 and v != self._last_version:
                            self._fire()
                        self._last_version = v
            except Exception:  # noqa: BLE001
                if self._stop.wait(self.poll_seconds):
                    return


_watcher: ConfigWatcher | None = None


def start_watcher() -> ConfigWatcher:
    global _watcher
    if _watcher is None:
        _watcher = ConfigWatcher()
        _watcher.start()
    return _watcher
