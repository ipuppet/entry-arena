"""Process-level configuration.

Only deployment-dependent settings live here.  Product policy limits (quotas,
rate limits, scheduler cadence) are defined in :mod:`app.limits`; fixed Flask /
Flask-Login defaults are applied in :func:`app.create_app`.

Environment variables are read once, when this module is imported.  ``backend/.env``
is loaded first so Gunicorn and the Flask CLI see the same configuration.
"""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# Load before reading any environment variables below.  ``load_dotenv`` does
# not override variables explicitly exported by the shell.
try:
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR / ".env")
except ImportError:  # pragma: no cover - python-dotenv is a declared dependency
    pass

_INSECURE_SECRETS = {
    "dev-secret-change-me",
    "change-me-to-a-long-random-string",
    "test-secret",
}


def validate_secret(value, *, testing: bool = False) -> None:
    """Reject missing/placeholder/weak session signing keys in non-test mode."""
    if testing:
        return
    if (
        not isinstance(value, str)
        or len(value) < 32
        or value in _INSECURE_SECRETS
        or len(set(value)) < 8
    ):
        raise RuntimeError(
            "SECRET_KEY is missing or too weak: set a random string of at least 32 "
            "characters in the environment (Docker Compose: root .env; manual: "
            "backend/.env or shell; for example: "
            "python -c \"import secrets; print(secrets.token_hex(32))\")."
        )


def validate_database_url(value) -> str:
    """Require a PostgreSQL URL using the psycopg 3 driver."""
    if not isinstance(value, str) or not value.strip():
        raise RuntimeError(
            "DATABASE_URL is not configured: set a PostgreSQL connection URL, for "
            "example postgresql+psycopg://entry_arena:password@127.0.0.1:5432/entry_arena"
        )
    url = value.strip()
    if not url.startswith("postgresql+psycopg://"):
        raise RuntimeError(
            "Only PostgreSQL is supported (DATABASE_URL must start with postgresql+psycopg://)"
        )
    return url


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer") from exc


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_list(name: str) -> list[str]:
    return [
        item.strip().rstrip("/")
        for item in os.environ.get(name, "").split(",")
        if item.strip()
    ]


class Config:
    # A random key is required for signed session cookies.  There is deliberately
    # no fixed fallback: create_app() refuses to start with a missing/weak key.
    SECRET_KEY = os.environ.get("SECRET_KEY")

    # PostgreSQL only.  The URL comes from DATABASE_URL and must use the
    # postgresql+psycopg:// driver prefix.
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL", "")
    # Shared Redis is required for rate limits, distributed locks, WebSocket
    # pub/sub and the multi-worker deadline scheduler.
    REDIS_URL = os.environ.get("REDIS_URL")
    REDIS_KEY_PREFIX = os.environ.get("REDIS_KEY_PREFIX", "entry-arena")
    REDIS_MAX_CONNECTIONS = _env_int("REDIS_MAX_CONNECTIONS", 128)
    # Distributed lock lease and how long a request waits for a busy lock.
    REDIS_LOCK_TTL_SECONDS = _env_int("REDIS_LOCK_TTL_SECONDS", 120)
    REDIS_LOCK_WAIT_SECONDS = _env_int("REDIS_LOCK_WAIT_SECONDS", 30)
    # A dead worker's WebSocket connection leases expire after this period.
    WS_CONNECTION_LEASE_SECONDS = _env_int("WS_CONNECTION_LEASE_SECONDS", 30)

    # gthread workers serve many requests at once; keep the pool large enough
    # that bursts do not queue for a connection.
    SQLALCHEMY_ENGINE_OPTIONS = {
        "pool_pre_ping": True,
        "pool_size": 10,
        "max_overflow": 20,
        "pool_recycle": 1800,
    }

    # Cross-site frontend deployments (for example app.example.com calling
    # api.example.com) need SameSite=None plus Secure over HTTPS, otherwise
    # browsers do not attach the session cookie to API/WebSocket requests.
    SESSION_COOKIE_SAMESITE = os.environ.get("SESSION_COOKIE_SAMESITE", "Lax")
    SESSION_COOKIE_SECURE = _env_bool("SESSION_COOKIE_SECURE", False)

    # Question-bank file import (PDF / Excel): per-file size cap and optional
    # temp directory.  The import endpoint only raises its body limit to
    # BANK_IMPORT_MAX_BYTES; every other route keeps the default 2 MiB JSON cap.
    BANK_IMPORT_MAX_BYTES = _env_int("BANK_IMPORT_MAX_BYTES", 10 * 1024 * 1024)
    BANK_IMPORT_TEMP_DIR = os.environ.get("BANK_IMPORT_TEMP_DIR") or None

    # Set this to the number of trusted reverse proxies in front of the app
    # (for example 1 for nginx).  Zero disables X-Forwarded-* handling.
    TRUSTED_PROXY_HOPS = _env_int("TRUSTED_PROXY_HOPS", 0)

    # Bound long-lived WebSocket connections so one account or a burst of
    # clients cannot exhaust the gthread worker pool.
    WS_MAX_CONNECTIONS_PER_USER = _env_int("WS_MAX_CONNECTIONS_PER_USER", 4)
    WS_MAX_CONNECTIONS_TOTAL = _env_int("WS_MAX_CONNECTIONS_TOTAL", 32)

    # The frontend is deployed independently.  List its full origin(s) here,
    # comma separated, e.g. "https://trainer.example.com".  These origins are
    # allowed for CORS (credentials included), mutating-request Origin checks
    # and WebSocket handshakes.
    FRONTEND_ORIGINS = _env_list("FRONTEND_ORIGINS")

    @staticmethod
    def init_app(app):
        instance_dir = Path(app.instance_path)
        instance_dir.mkdir(parents=True, exist_ok=True)
