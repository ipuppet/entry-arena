"""Shared Redis client used for rate limits, locks, realtime and scheduling."""

from __future__ import annotations

from flask import current_app
from redis import Redis
from redis.exceptions import RedisError

_ALLOWED_SCHEMES = ("redis://", "rediss://", "unix://")


def validate_redis_url(value, *, testing: bool = False) -> str:
    """Require an explicit Redis URL outside tests.

    Tests default to a local throw-away database index when no URL is
    configured so the existing PostgreSQL test setup only needs a local Redis.
    """
    if not isinstance(value, str) or not value.strip():
        if testing:
            return "redis://127.0.0.1:6379/15"
        raise RuntimeError(
            "REDIS_URL is not configured: set a Redis connection URL, for example "
            "redis://127.0.0.1:6379/0"
        )
    url = value.strip()
    if not url.startswith(_ALLOWED_SCHEMES):
        raise RuntimeError(
            "REDIS_URL must start with redis://, rediss:// or unix://"
        )
    return url


def init_redis(app):
    """Create the thread-safe pooled client and fail fast when Redis is down."""
    url = app.config["REDIS_URL"]
    client = Redis.from_url(
        url,
        decode_responses=True,
        health_check_interval=30,
        socket_connect_timeout=5,
        socket_timeout=5,
        retry_on_timeout=True,
        max_connections=int(app.config.get("REDIS_MAX_CONNECTIONS", 128)),
    )
    try:
        client.ping()
    except RedisError as exc:
        raise RuntimeError(f"Unable to connect to Redis: {exc}") from exc
    app.extensions["redis"] = client
    return client


def redis_client(app=None) -> Redis:
    app = app or current_app._get_current_object()
    client = app.extensions.get("redis")
    if client is None:  # pragma: no cover - create_app always initializes it
        raise RuntimeError("Redis has not been initialized")
    return client


def redis_prefix(app=None) -> str:
    app = app or current_app._get_current_object()
    return str(app.config.get("REDIS_KEY_PREFIX", "entry-arena")).strip(":") or "entry-arena"


def redis_key(*parts, app=None) -> str:
    return ":".join([redis_prefix(app), *(str(part) for part in parts)])
