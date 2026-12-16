"""Application configuration.

All settings can be overridden through environment variables.  ``backend/.env``
is loaded *before* the class attributes below are evaluated, so Gunicorn and
the Flask CLI see the same configuration.
"""

from __future__ import annotations

import os
from datetime import timedelta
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
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    # gthread workers serve up to THREADS requests at once; the default
    # SQLAlchemy pool (5 + 10 overflow) would make bursts wait for a
    # connection.  Keep the pool configurable and recycle stale connections.
    SQLALCHEMY_ENGINE_OPTIONS = {
        "pool_pre_ping": True,
        "pool_size": _env_int("DB_POOL_SIZE", 10),
        "max_overflow": _env_int("DB_MAX_OVERFLOW", 20),
        "pool_recycle": _env_int("DB_POOL_RECYCLE_SECONDS", 1800),
    }

    SESSION_COOKIE_HTTPONLY = True
    # Cross-site frontend deployments (for example app.example.com calling
    # api.example.com) need SameSite=None plus Secure over HTTPS, otherwise
    # browsers do not attach the session cookie to API/WebSocket requests.
    SESSION_COOKIE_SAMESITE = os.environ.get("SESSION_COOKIE_SAMESITE", "Lax")
    SESSION_COOKIE_SECURE = _env_bool("SESSION_COOKIE_SECURE", False)
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = os.environ.get(
        "REMEMBER_COOKIE_SAMESITE", SESSION_COOKIE_SAMESITE
    )
    REMEMBER_COOKIE_SECURE = _env_bool(
        "REMEMBER_COOKIE_SECURE", SESSION_COOKIE_SECURE
    )
    # Long-lived remember cookies are a replay risk; 30 days is plenty.
    REMEMBER_COOKIE_DURATION = timedelta(days=30)

    MAX_CONTENT_LENGTH = 2 * 1024 * 1024  # 2 MiB, plenty for JSON payloads

    # Application-specific limits (kept in one place for validation).
    PASSWORD_MIN_LENGTH = 8
    LOGIN_FAILURE_LIMIT = 10
    LOGIN_FAILURE_WINDOW_SECONDS = 15 * 60
    REGISTER_LIMIT = 5
    REGISTER_WINDOW_SECONDS = 60 * 60
    JOIN_CODE_FAILURE_LIMIT = 30
    JOIN_CODE_FAILURE_WINDOW_SECONDS = 15 * 60

    # Set this to the number of trusted reverse proxies in front of the app
    # (for example 1 for nginx).  Zero disables X-Forwarded-* handling.
    TRUSTED_PROXY_HOPS = _env_int("TRUSTED_PROXY_HOPS", 0)

    # Bound long-lived WebSocket connections so one account or a burst of
    # clients cannot exhaust the gthread worker pool.
    WS_MAX_CONNECTIONS_PER_USER = _env_int("WS_MAX_CONNECTIONS_PER_USER", 4)
    WS_MAX_CONNECTIONS_TOTAL = _env_int("WS_MAX_CONNECTIONS_TOTAL", 32)

    # Timed competitions: the background ticker force-submits attempts and
    # closes a room once its countdown has elapsed.  A short grace window lets
    # a finish that was sent right at the deadline arrive and be scored with
    # its full final payload.
    COMPETITION_SCHEDULER_INTERVAL_SECONDS = float(
        os.environ.get("COMPETITION_SCHEDULER_INTERVAL_SECONDS", "1")
    )
    COMPETITION_DEADLINE_GRACE_SECONDS = float(
        os.environ.get("COMPETITION_DEADLINE_GRACE_SECONDS", "2")
    )

    # Anti-abuse quotas.
    MAX_BANKS_PER_USER = 20
    MAX_COMPETITIONS_PER_USER = 100
    MAX_ACTIVE_SESSIONS = 10
    MAX_SESSIONS_PER_USER = 5000
    STALE_SESSION_HOURS = 24

    # The frontend is deployed independently.  List its full origin(s) here,
    # comma separated, e.g. "https://trainer.example.com".  These origins are
    # allowed for CORS (credentials included), mutating-request Origin checks
    # and WebSocket handshakes.
    FRONTEND_ORIGINS = _env_list("FRONTEND_ORIGINS")

    # Simple-WebSocket protocol heartbeats detect dead competition sockets.
    SOCK_SERVER_OPTIONS = {"ping_interval": 25}

    @staticmethod
    def init_app(app):
        instance_dir = Path(app.instance_path)
        instance_dir.mkdir(parents=True, exist_ok=True)
