"""Small in-process sliding-window limiter for auth and invite endpoints.

The documented Gunicorn deployment runs one worker process with multiple
threads, so an in-memory limiter is sufficient.  A multi-process deployment
should replace this with a shared store (for example Redis) implementing the
same reservation API.
"""

from __future__ import annotations

import threading
import time
from collections import deque

from flask import current_app

from app.errors import ApiError

# Expired keys are swept periodically so unauthenticated traffic cannot make
# the limiter dictionaries grow forever.  Each reservation also cleans the
# key it touches.
_SWEEP_EVERY_OPERATIONS = 512


class SlidingWindowLimiter:
    def __init__(self) -> None:
        self._events: dict[str, deque[float]] = {}
        self._windows: dict[str, int] = {}
        self._lock = threading.Lock()
        self._operations = 0

    @staticmethod
    def _prune(events: deque[float], window_seconds: int, now: float) -> None:
        cutoff = now - window_seconds
        while events and events[0] <= cutoff:
            events.popleft()

    def _remove_if_empty(self, key: str, events: deque[float] | None) -> None:
        if events is not None and not events:
            self._events.pop(key, None)
            self._windows.pop(key, None)

    def _sweep(self, now: float) -> None:
        for key in list(self._events):
            window = self._windows.get(key, 0)
            events = self._events.get(key)
            if events is None:
                continue
            self._prune(events, window, now)
            self._remove_if_empty(key, events)

    def _after_operation(self, now: float) -> None:
        self._operations += 1
        if self._operations % _SWEEP_EVERY_OPERATIONS == 0:
            self._sweep(now)

    def retry_after(self, key: str, limit: int, window_seconds: int) -> int | None:
        """Return seconds to wait if *key* is at/over *limit*, else None.

        This is a read-only pre-check for low-security endpoints.  Endpoints
        that must not race use :meth:`try_reserve` instead.
        """
        if limit <= 0 or window_seconds <= 0:
            return None
        now = time.monotonic()
        with self._lock:
            events = self._events.get(key)
            if events is None:
                return None
            self._prune(events, window_seconds, now)
            self._remove_if_empty(key, events)
            if events and len(events) >= limit:
                return max(1, int(events[0] + window_seconds - now) + 1)
        return None

    def try_reserve(
        self, key: str, limit: int, window_seconds: int
    ) -> tuple[bool, int | None, float | None]:
        """Atomically count an attempt unless the caller is already limited.

        Returns ``(allowed, retry_after, token)``.  ``token`` is the timestamp
        stored in the window and can be passed to :meth:`release` when the
        attempt turns out to be successful (or otherwise should not count).
        """
        if limit <= 0 or window_seconds <= 0:
            return True, None, None
        now = time.monotonic()
        with self._lock:
            events = self._events.get(key)
            if events is None:
                events = deque()
                self._events[key] = events
            self._prune(events, window_seconds, now)
            self._windows[key] = window_seconds
            if len(events) >= limit:
                self._remove_if_empty(key, events)
                return False, max(1, int(events[0] + window_seconds - now) + 1), None
            events.append(now)
            self._after_operation(now)
            return True, None, now

    def release(self, key: str, token: float | None) -> None:
        """Remove one previously reserved event (e.g. a successful login)."""
        if token is None:
            return
        with self._lock:
            events = self._events.get(key)
            if events is None:
                return
            try:
                events.remove(token)
            except ValueError:
                return
            self._remove_if_empty(key, events)

    def reset(self, key: str) -> None:
        with self._lock:
            self._events.pop(key, None)
            self._windows.pop(key, None)

    def reset_matching(self, predicate) -> int:
        """Remove every key for which *predicate(key)* is true.

        Returns the number of removed keys.  Used by admins to clear rate-limit
        lockouts that are not addressable by a single key (login failures are
        stored per IP + username).
        """
        with self._lock:
            keys = [key for key in self._events if predicate(key)]
            for key in keys:
                self._events.pop(key, None)
                self._windows.pop(key, None)
            return len(keys)

    def clear(self) -> None:
        with self._lock:
            self._events.clear()
            self._windows.clear()
            self._operations = 0


def limiter_from_app(app) -> SlidingWindowLimiter:
    limiter = app.extensions.get("rate_limiter")
    if limiter is None:  # pragma: no cover - create_app always installs one
        limiter = SlidingWindowLimiter()
        app.extensions["rate_limiter"] = limiter
    return limiter


def reserve_or_raise(
    key: str,
    limit_key: str,
    window_key: str,
    *,
    message: str = "操作过于频繁，请稍后再试",
):
    """Reserve one attempt for a config-driven rate limit or raise 429.

    Returns ``(limiter, token)`` so the caller can release a reservation when
    the attempt turns out to be a success.
    """
    limiter = limiter_from_app(current_app._get_current_object())
    allowed, retry_after, token = limiter.try_reserve(
        key,
        current_app.config[limit_key],
        current_app.config[window_key],
    )
    if not allowed:
        raise ApiError("RATE_LIMITED", message, 429, retry_after=retry_after)
    return limiter, token
