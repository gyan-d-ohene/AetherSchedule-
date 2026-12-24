"""Bootstrap store — the minimal non-PostgreSQL root of trust.

ONLY these values live outside Postgres, in a gitignored, chmod-600 JSON file:

    DATABASE_URL            or POSTGRES_* parts
    REDIS_URL
    BOOTSTRAP_SECRET_KEY    Django SECRET_KEY at boot
    BOOTSTRAP_JWT_SECRET    JWT signing secret
    BOOTSTRAP_FERNET_KEY    first key of the MultiFernet ring
    CONTROL_HOST / CONSOLE_ORIGIN
    SETUP_TOKEN             one-time token for the first-run setup wizard

Everything operational (provider credentials, kill switches, feature flags,
rotating per-user secrets) lives in Postgres (RuntimeConfig / SystemState /
SurfaceSwitch) and rotates without ever touching this file.

The file is written ATOMICALLY (tmp + os.replace + fsync) with mode 0600 by
the first-run setup wizard (scripts/bootstrap_setup.py, loopback-only or a
one-time setup token). It is never committed: ``.gitignore`` covers it. The
repository does not include a `.env` or `.env.example` file.

Location resolution order:
    $AETHER_BOOTSTRAP_PATH
    /data/aether/bootstrap.json           (production, docker volume)
    <repo>/backend/var/bootstrap.json     (local dev)
"""
from __future__ import annotations

import json
import os
import secrets
import stat
import tempfile
from pathlib import Path

BOOTSTRAP_KEYS = (
    "DATABASE_URL", "POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_DB",
    "POSTGRES_USER", "POSTGRES_PASSWORD",
    "REDIS_URL",
    "BOOTSTRAP_SECRET_KEY", "BOOTSTRAP_JWT_SECRET", "BOOTSTRAP_FERNET_KEY",
    "CONTROL_HOST", "CONSOLE_ORIGIN", "SETUP_TOKEN",
)

# Canonical names the settings modules read. The store writes the BOOTSTRAP_*
# names; load_bootstrap() aliases them so that BOTH Django and the FastAPI
# engine self-configure from the store alone (no compose-required secrets).
_BOOTSTRAP_ALIASES = {
    "BOOTSTRAP_SECRET_KEY": ("SECRET_KEY", "BOOTSTRAP_SECRET_KEY"),
    "BOOTSTRAP_JWT_SECRET": ("JWT_SECRET", "SECRET_KEY"),
    "BOOTSTRAP_FERNET_KEY": ("FERNET_KEY",),
}

_CANDIDATES = ("/data/aether/bootstrap.json",)


def _repo_backend_var() -> Path:
    """<repo>/backend/var resolved from this file's location (cwd-independent)."""
    # bootstrap_store.py lives at <repo>/shared/aether_shared/
    repo = Path(__file__).resolve().parents[2]
    return repo / "backend" / "var"


def bootstrap_path() -> Path:
    env = os.environ.get("AETHER_BOOTSTRAP_PATH")
    if env:
        return Path(env)
    for cand in _CANDIDATES:
        if Path(cand).exists():
            return Path(cand)
    # dev fallbacks (checked in order, cwd-independent first):
    #   <repo>/backend/var/bootstrap.json   — Django settings VAR_DIR
    #   <cwd>/backend/var/bootstrap.json    — tools run from the repo root
    #   <cwd>/var/bootstrap.json            — tools run from backend/
    for cand in (_repo_backend_var() / "bootstrap.json",
                 Path.cwd() / "backend" / "var" / "bootstrap.json",
                 Path.cwd() / "var" / "bootstrap.json"):
        if cand.exists():
            return cand
    # nothing exists yet — default to the Django settings VAR_DIR when
    # importable (so the wizard writes where Django will read), else <repo>
    try:
        import config.settings as _s  # noqa: PLC0415

        return Path(str(_s.VAR_DIR)) / "bootstrap.json"
    except Exception:  # noqa: BLE001
        return _repo_backend_var() / "bootstrap.json"


def bootstrap_exists() -> bool:
    return bootstrap_path().exists()


def load_bootstrap(*, apply_to_environ: bool = True) -> dict:
    """Read the bootstrap store; optionally seed os.environ with its keys.

    os.environ wins for keys already set in the real environment (container
    env can still override the file) — the file is the fallback root of trust.
    BOOTSTRAP_SECRET_KEY / BOOTSTRAP_JWT_SECRET / BOOTSTRAP_FERNET_KEY are
    additionally aliased to the canonical SECRET_KEY / JWT_SECRET / FERNET_KEY
    names when those are unset, so every consumer (Django settings, FastAPI
    engine, shared JWT/ALTCHA helpers) resolves the same secrets.
    """
    path = bootstrap_path()
    data: dict = {}
    if path.exists():
        try:
            data = json.loads(path.read_text())
        except (json.JSONDecodeError, OSError):
            # A corrupt store must not take the whole stack down with an
            # unhandled exception inside settings import; env vars still work.
            data = {}
    if apply_to_environ:
        for key in BOOTSTRAP_KEYS:
            if key in data and not os.environ.get(key):
                os.environ[key] = str(data[key])
        for source, targets in _BOOTSTRAP_ALIASES.items():
            value = data.get(source)
            if value:
                for target in targets:
                    if not os.environ.get(target):
                        os.environ[target] = str(value)
        # final coherence: mirror Django's JWT_SECRET -> SECRET_KEY default
        if not os.environ.get("JWT_SECRET") and os.environ.get("SECRET_KEY"):
            os.environ["JWT_SECRET"] = os.environ["SECRET_KEY"]
    return data


def generate_bootstrap_values(*, include_setup_token: bool = True) -> dict:
    """Cryptographically fresh bootstrap secrets for a first run."""
    fernet_key = _fresh_fernet_key()
    data = {
        "DATABASE_URL": "",
        "POSTGRES_HOST": "postgres",
        "POSTGRES_PORT": "5432",
        "POSTGRES_DB": "aether",
        "POSTGRES_USER": "aether",
        "POSTGRES_PASSWORD": secrets.token_urlsafe(24),
        "REDIS_URL": "redis://redis:6379/0",
        "BOOTSTRAP_SECRET_KEY": secrets.token_urlsafe(48),
        "BOOTSTRAP_JWT_SECRET": secrets.token_urlsafe(48),
        "BOOTSTRAP_FERNET_KEY": fernet_key,
        "CONTROL_HOST": "admin.aetherschedule.local",
        "CONSOLE_ORIGIN": "https://admin.aetherschedule.local",
    }
    if include_setup_token:
        data["SETUP_TOKEN"] = secrets.token_urlsafe(24)
    return data


def _fresh_fernet_key() -> str:
    from cryptography.fernet import Fernet

    return Fernet.generate_key().decode()


def write_bootstrap(data: dict) -> Path:
    """Atomically persist the bootstrap store.

    Permissions: 0600 owned by the invoking user normally. When the script
    runs as ROOT (the documented first-run flow on a server), the store is
    made group-readable by the container's non-root application user
    (gid 1000, mode 0640) so the hardened uid-1000 app containers can seed
    their environment from it — world access stays closed."""
    path = bootstrap_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    clean = {k: v for k, v in data.items() if k in BOOTSTRAP_KEYS and v not in (None, "")}
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".bootstrap-", suffix=".tmp")
    try:
        os.fchmod(fd, stat.S_IRUSR | stat.S_IWUSR)  # 0600 before any content lands
        with os.fdopen(fd, "w") as fh:
            json.dump(clean, fh, indent=2, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            try:
                os.chown(path, 0, 1000)
                os.chmod(path, stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP)  # 0640
            except OSError:
                pass  # keep 0600 root-owned if chown is impossible
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
    return path


def consume_setup_token(token: str) -> bool:
    """One-time setup token: valid exactly once, then removed from the file.

    Atomic pop: the row-level race of two concurrent consumers both reading
    the token before it is removed is closed by holding the file write under
    an exclusive lock file in the same directory."""
    lock_path = bootstrap_path().with_suffix(".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    import fcntl

    with open(lock_path, "w") as lock_fh:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        try:
            data = load_bootstrap(apply_to_environ=False)
            expected = data.get("SETUP_TOKEN") or ""
            if not expected or not token or not secrets.compare_digest(token, expected):
                return False
            data.pop("SETUP_TOKEN", None)
            write_bootstrap(data)
            return True
        finally:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)


def setup_token_active() -> bool:
    return bool(load_bootstrap(apply_to_environ=False).get("SETUP_TOKEN"))
