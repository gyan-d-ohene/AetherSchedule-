#!/usr/bin/env python3
"""Generate production secrets for .env (SECRET_KEY, JWT_SECRET, FERNET_KEY)."""
import base64
import secrets
import sys


def main() -> None:
    print(f"SECRET_KEY={secrets.token_urlsafe(48)}")
    print(f"JWT_SECRET={secrets.token_urlsafe(48)}")
    print(f"FERNET_KEY={base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()}")
    print(f"POSTGRES_PASSWORD={secrets.token_urlsafe(24)}", file=sys.stderr)


if __name__ == "__main__":
    main()
