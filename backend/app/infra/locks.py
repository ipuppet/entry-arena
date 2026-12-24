"""Re-entrant distributed locks backed by Redis.

The previous implementation used process-local ``threading.RLock`` objects
and therefore required a single Gunicorn worker.  Locks now live in Redis so
all workers and instances share the same critical sections.  Re-entrancy is
tracked per thread (the only scope in which nested acquisition is meaningful)
and Redis stores a random owner token with a TTL for cross-process exclusion.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from contextlib import contextmanager

from flask import current_app
from redis.exceptions import RedisError

from app.errors import ApiError
from app.infra.redis import redis_client, redis_key

logger = logging.getLogger(__name__)

_RELEASE_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
  return redis.call('DEL', KEYS[1])
end
return 0
"""

_local = threading.local()


def _unavailable() -> ApiError:
    return ApiError("SERVICE_UNAVAILABLE", "服务暂不可用，请稍后再试", 503, retry_after=1)


def _script(client, name: str, source: str):
    cache = getattr(client, "_entry_arena_scripts", None)
    if cache is None:
        cache = {}
        setattr(client, "_entry_arena_scripts", cache)
    script = cache.get(name)
    if script is None:
        script = client.register_script(source)
        cache[name] = script
    return script


def _release(client, key: str, token: str) -> None:
    try:
        _script(client, "lock_release", _RELEASE_LUA)(keys=[key], args=[token])
    except RedisError:  # pragma: no cover - best effort on a dropped connection
        logger.exception("Failed to release Redis lock %s", key)


def _held() -> dict[str, int]:
    held = getattr(_local, "locks", None)
    if held is None:
        held = {}
        _local.locks = held
    return held


@contextmanager
def distributed_lock(name: str, *, timeout: float | None = None, wait: float | None = None):
    """Acquire a named lock shared by every process using the same Redis."""
    held = _held()
    depth = held.get(name)
    if depth is not None:
        held[name] = depth + 1
        try:
            yield
        finally:
            held[name] -= 1
            if held[name] == 0:
                held.pop(name, None)
        return

    app = current_app._get_current_object()
    ttl_seconds = float(
        timeout if timeout is not None else app.config["REDIS_LOCK_TTL_SECONDS"]
    )
    wait_seconds = float(
        wait if wait is not None else app.config["REDIS_LOCK_WAIT_SECONDS"]
    )
    key = redis_key("lock", name, app=app)
    token = uuid.uuid4().hex
    deadline = time.monotonic() + max(0.0, wait_seconds)
    client = redis_client(app)
    acquired = False
    while True:
        try:
            acquired = bool(
                client.set(key, token, nx=True, px=max(1, int(ttl_seconds * 1000)))
            )
        except RedisError as exc:
            logger.warning("Redis lock %s unavailable: %s", key, exc)
            raise _unavailable() from exc
        if acquired:
            break
        if time.monotonic() >= deadline:
            raise ApiError(
                "SERVER_BUSY", "服务繁忙，请稍后再试", 503, retry_after=1
            )
        time.sleep(0.02)
    held[name] = 1
    try:
        yield
    finally:
        held.pop(name, None)
        _release(client, key, token)


@contextmanager
def try_distributed_lock(name: str, *, ttl_seconds: float):
    """Best-effort non-blocking lock used by the periodic deadline ticker."""
    app = current_app._get_current_object()
    client = redis_client(app)
    key = redis_key("lock", name, app=app)
    token = uuid.uuid4().hex
    try:
        acquired = bool(
            client.set(key, token, nx=True, px=max(1, int(ttl_seconds * 1000)))
        )
    except RedisError:  # pragma: no cover - scheduler treats this as "not leader"
        logger.exception("Failed to acquire scheduler Redis lock %s", key)
        acquired = False
    if not acquired:
        yield False
        return
    try:
        yield True
    finally:
        _release(client, key, token)
