"""Redis-backed atomic sliding-window limiter for auth and invite endpoints.

Every reservation is evaluated by one Lua script against a sorted set, so the
check-and-add step is atomic across all threads, Gunicorn workers and
instances.  Expiration is handled by Redis itself; no Python-side cleanup or
shared process memory is required.
"""

from __future__ import annotations

import uuid

from flask import current_app
from redis.exceptions import RedisError

from app.errors import ApiError

_RESERVE_LUA = """
local key = KEYS[1]
local window_ms = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local token = ARGV[3]
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local cutoff = now - window_ms
redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
local count = redis.call('ZCARD', key)
if count >= limit then
  local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
  local retry_ms = tonumber(oldest[2]) + window_ms - now
  if retry_ms < 1000 then retry_ms = 1000 end
  return {0, math.ceil(retry_ms / 1000)}
end
redis.call('ZADD', key, now, token)
redis.call('PEXPIRE', key, window_ms)
return {1, 0}
"""

_RETRY_LUA = """
local key = KEYS[1]
local window_ms = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local cutoff = now - window_ms
redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
local count = redis.call('ZCARD', key)
if count == 0 then
  redis.call('DEL', key)
  return 0
end
if count >= limit then
  local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
  local retry_ms = tonumber(oldest[2]) + window_ms - now
  if retry_ms < 1000 then retry_ms = 1000 end
  return math.ceil(retry_ms / 1000)
end
return 0
"""

_RELEASE_LUA = """
return redis.call('ZREM', KEYS[1], ARGV[1])
"""


def _unavailable(exc: Exception) -> ApiError:
    return ApiError("SERVICE_UNAVAILABLE", "服务暂不可用，请稍后再试", 503, retry_after=1)


class SlidingWindowLimiter:
    """Sliding-window limiter stored in Redis sorted sets."""

    def __init__(self, redis_client, *, key_prefix: str = "entry-arena:rl") -> None:
        self._redis = redis_client
        self._prefix = f"{str(key_prefix).rstrip(':')}:"
        self._reserve = redis_client.register_script(_RESERVE_LUA)
        self._retry = redis_client.register_script(_RETRY_LUA)
        self._release = redis_client.register_script(_RELEASE_LUA)

    def _key(self, key: str) -> str:
        return f"{self._prefix}{key}"

    def retry_after(self, key: str, limit: int, window_seconds: int) -> int | None:
        """Return seconds to wait if *key* is at/over *limit*, else None."""
        if limit <= 0 or window_seconds <= 0:
            return None
        try:
            retry = int(
                self._retry(
                    keys=[self._key(key)],
                    args=[int(window_seconds * 1000), int(limit)],
                )
                or 0
            )
        except RedisError as exc:
            raise _unavailable(exc) from exc
        return retry if retry > 0 else None

    def try_reserve(
        self, key: str, limit: int, window_seconds: int
    ) -> tuple[bool, int | None, str | None]:
        """Atomically count an attempt unless the caller is already limited.

        Returns ``(allowed, retry_after, token)``.  The token identifies the
        sorted-set member and can be passed to :meth:`release` when the attempt
        turns out to be successful.
        """
        if limit <= 0 or window_seconds <= 0:
            return True, None, None
        token = uuid.uuid4().hex
        try:
            result = self._reserve(
                keys=[self._key(key)],
                args=[int(window_seconds * 1000), int(limit), token],
            )
        except RedisError as exc:
            raise _unavailable(exc) from exc
        allowed = bool(int(result[0]))
        if allowed:
            return True, None, token
        return False, max(1, int(result[1])), None

    def release(self, key: str, token: str | None) -> None:
        """Remove one previously reserved event (e.g. a successful login)."""
        if token is None:
            return
        try:
            self._release(keys=[self._key(key)], args=[token])
        except RedisError as exc:
            raise _unavailable(exc) from exc

    def reset(self, key: str) -> None:
        try:
            self._redis.delete(self._key(key))
        except RedisError as exc:
            raise _unavailable(exc) from exc

    def reset_matching(self, predicate) -> int:
        """Remove every key for which *predicate(key)* is true."""
        match = f"{self._prefix}*"
        prefix_len = len(self._prefix)
        removed = 0
        try:
            pending: list[str] = []
            for full_key in self._redis.scan_iter(match=match, count=500):
                logical = full_key[prefix_len:]
                if predicate(logical):
                    pending.append(full_key)
                    if len(pending) >= 500:
                        removed += int(self._redis.unlink(*pending))
                        pending.clear()
            if pending:
                removed += int(self._redis.unlink(*pending))
        except RedisError as exc:
            raise _unavailable(exc) from exc
        return removed

    def clear(self) -> None:
        """Delete only this application's limiter keys."""
        self.reset_matching(lambda _key: True)


def limiter_from_app(app) -> SlidingWindowLimiter:
    limiter = app.extensions.get("rate_limiter")
    if limiter is None:  # pragma: no cover - create_app always installs one
        raise RuntimeError("Rate limiter has not been initialized")
    return limiter


def reserve_or_raise(
    key: str,
    limit_key: str,
    window_key: str,
    *,
    message: str = "操作过于频繁，请稍后再试",
):
    """Reserve one attempt for a config-driven rate limit or raise 429."""
    limiter = limiter_from_app(current_app._get_current_object())
    allowed, retry_after, token = limiter.try_reserve(
        key,
        current_app.config[limit_key],
        current_app.config[window_key],
    )
    if not allowed:
        raise ApiError("RATE_LIMITED", message, 429, retry_after=retry_after)
    return limiter, token
