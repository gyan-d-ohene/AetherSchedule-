#!/usr/bin/env python3
"""AetherSchedule first-run bootstrap utility.

Creates the bootstrap store with database and Redis endpoints and fresh
secrets, writes it atomically with mode 0600, and prints the one-time setup
token. Mutable application settings are managed by the runtime configuration
service.

Modes:
  loopback   (default)  — must run ON the host; safe interactive bootstrap.
  --print-token         — print the current one-time setup token for the
                          dashboard wizard over SSH.

Usage:
    python scripts/bootstrap_setup.py                    # generate + write
    python scripts/bootstrap_setup.py --status           # show store status
    python scripts/bootstrap_setup.py --print-token      # get setup token
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared"))

import aether_shared.bootstrap_store as bs  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--print-token", action="store_true")
    ap.add_argument("--export", action="store_true",
                    help="print KEY=value lines for shell sourcing (docker compose)")
    ap.add_argument("--postgres-host", default="postgres")
    ap.add_argument("--postgres-db", default="aether")
    ap.add_argument("--postgres-user", default="aether")
    ap.add_argument("--redis-url", default="redis://redis:6379/0")
    ap.add_argument("--admin-url", default="django-admin",
                    help="Path segment the Django administrator panel is mounted at.")
    args = ap.parse_args()

    if args.status:
        exists = bs.bootstrap_exists()
        print(f"bootstrap store: {bs.bootstrap_path()}")
        print(f"present: {exists}")
        if exists:
            print(f"setup token active: {bs.setup_token_active()}")
        return 0
    if args.print_token:
        data = bs.load_bootstrap(apply_to_environ=False)
        token = data.get("SETUP_TOKEN", "")
        print(token or "(no setup token — store already consumed)")
        return 0

    if args.export:
        data = bs.load_bootstrap(apply_to_environ=False)
        if not data:
            print("no bootstrap store — run without --export first", file=sys.stderr)
            return 1
        # canonical names docker-compose requires (SECRET_KEY / JWT_SECRET /
        # FERNET_KEY), sourced from the store's BOOTSTRAP_* values
        rows = (
            ("SECRET_KEY", data.get("BOOTSTRAP_SECRET_KEY", "")),
            ("JWT_SECRET", data.get("BOOTSTRAP_JWT_SECRET", "") or data.get("BOOTSTRAP_SECRET_KEY", "")),
            ("FERNET_KEY", data.get("BOOTSTRAP_FERNET_KEY", "")),
            ("POSTGRES_PASSWORD", data.get("POSTGRES_PASSWORD", "")),
            ("POSTGRES_HOST", data.get("POSTGRES_HOST", "postgres")),
            ("POSTGRES_DB", data.get("POSTGRES_DB", "aether")),
            ("POSTGRES_USER", data.get("POSTGRES_USER", "aether")),
            ("REDIS_URL", data.get("REDIS_URL", "redis://redis:6379/0")),
        )
        for key, value in rows:
            print(f"{key}={value}")
        return 0

    if bs.bootstrap_exists():
        print("Bootstrap store already exists — refusing to overwrite.")
        print("Use the .env Dashboard (Setup & Bootstrap screen) to rotate secrets.")
        return 1

    data = bs.generate_bootstrap_values(include_setup_token=True)
    data.update({
        "POSTGRES_HOST": args.postgres_host,
        "POSTGRES_DB": args.postgres_db,
        "POSTGRES_USER": args.postgres_user,
        "REDIS_URL": args.redis_url,
        "DJANGO_ADMIN_URL": args.admin_url,
    })
    path = bs.write_bootstrap(data)
    print(f"written: {path} (mode 0600)")
    print()
    print("ONE-TIME SETUP TOKEN (consume it once in the dashboard wizard):")
    print(f"  {data['SETUP_TOKEN']}")
    print()
    print("Next steps:")
    print("  1. Start the stack (Postgres + Redis + Django + engine + celery).")
    print("  2. Open the Django administrator panel (/django-admin/ -> Configuration) -> Setup & Bootstrap.")
    print("  3. Paste the setup token, review defaults, press 'Activate system'.")
    print("     (Or POST /ctl/config/setup/complete with the token.)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
