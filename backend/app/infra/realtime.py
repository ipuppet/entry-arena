"""Redis-backed pub/sub for real-time competition updates.

Every API worker publishes lightweight room/user notifications through Redis.
A per-process listener fans them out to that process's WebSocket subscribers,
so a write handled by one Gunicorn worker reaches sockets connected to every
other worker.  Snapshots are still rebuilt per viewer from the database, so
notifications never carry another user's private data.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid

from flask import current_app
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)

_ACQUIRE_CONNECTION_LUA = """
local key = KEYS[1]
local user_key = KEYS[2]
local member = ARGV[1]
local lease = tonumber(ARGV[2])
local max_total = tonumber(ARGV[3])
local max_user = tonumber(ARGV[4])
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
redis.call('ZREMRANGEBYSCORE', key, '-inf', now)
if user_key ~= key then
  redis.call('ZREMRANGEBYSCORE', user_key, '-inf', now)
end
if max_total > 0 and redis.call('ZCARD', key) >= max_total then return 0 end
if max_user > 0 and user_key ~= key and redis.call('ZCARD', user_key) >= max_user then
  return 0
end
local expiry = now + lease
redis.call('ZADD', key, expiry, member)
if user_key ~= key then
  redis.call('ZADD', user_key, expiry, member)
  redis.call('PEXPIRE', user_key, lease + 1000)
end
redis.call('PEXPIRE', key, lease + 1000)
return 1
"""

_RELEASE_CONNECTION_LUA = """
redis.call('ZREM', KEYS[1], ARGV[1])
if KEYS[2] ~= KEYS[1] then
  redis.call('ZREM', KEYS[2], ARGV[1])
  if redis.call('ZCARD', KEYS[2]) == 0 then redis.call('DEL', KEYS[2]) end
end
if redis.call('ZCARD', KEYS[1]) == 0 then redis.call('DEL', KEYS[1]) end
return 1
"""


class CompetitionHubUnavailable(RuntimeError):
    """Raised when the Redis realtime backend cannot serve a connection."""


class CompetitionSubscription:
    """A coalescing change signal for one WebSocket connection."""

    __slots__ = ("changed", "revoked", "user_id", "member")

    def __init__(self, user_id: int | None = None, member: str | None = None) -> None:
        self.changed = threading.Event()
        self.revoked = threading.Event()
        self.user_id = user_id
        self.member = member or uuid.uuid4().hex

    def notify(self) -> None:
        self.changed.set()

    def revoke(self) -> None:
        # Waking ``changed`` makes the socket loop re-check revoked immediately.
        self.revoked.set()
        self.changed.set()


class CompetitionHub:
    """Redis Pub/Sub fan-out plus global connection limits."""

    def __init__(
        self,
        redis_client,
        *,
        key_prefix: str = "entry-arena",
        max_per_user: int = 4,
        max_total: int = 32,
        lease_seconds: int = 30,
    ) -> None:
        prefix = str(key_prefix).rstrip(":")
        self._redis = redis_client
        self._instance_id = uuid.uuid4().hex
        self._global_key = f"{prefix}:ws:connections"
        self._user_key_prefix = f"{prefix}:ws:user:"
        self._channel_prefix = f"{prefix}:rt:"
        self._competition_prefix = f"{self._channel_prefix}competition:"
        self._user_prefix = f"{self._channel_prefix}user:"
        self._competition_pattern = f"{self._competition_prefix}*"
        self._user_pattern = f"{self._user_prefix}*"
        self._max_per_user = max_per_user
        self._max_total = max_total
        self._lease_ms = max(3, int(lease_seconds)) * 1000

        self._acquire_conn = redis_client.register_script(_ACQUIRE_CONNECTION_LUA)
        self._release_conn = redis_client.register_script(_RELEASE_CONNECTION_LUA)

        self._lock = threading.Lock()
        self._rooms: dict[str, set[CompetitionSubscription]] = {}
        self._users: dict[int, set[CompetitionSubscription]] = {}
        self._by_member: dict[str, CompetitionSubscription] = {}
        self._listener: threading.Thread | None = None
        self._ready: threading.Event | None = None
        self._listener_error: Exception | None = None

    def _user_key(self, user_id: int | None) -> str:
        if user_id is None:
            return self._global_key
        return f"{self._user_key_prefix}{int(user_id)}"

    def _has_listeners(self) -> bool:
        with self._lock:
            return bool(self._by_member)

    def _ensure_listener(self) -> threading.Event:
        with self._lock:
            listener = self._listener
            if listener is not None and listener.is_alive():
                ready = self._ready
                assert ready is not None
                return ready
            ready = threading.Event()
            self._ready = ready
            self._listener_error = None
            thread = threading.Thread(
                target=self._listen_loop,
                args=(ready,),
                name="competition-redis-listener",
                daemon=True,
            )
            self._listener = thread
            thread.start()
            return ready

    def _listen_loop(self, ready: threading.Event) -> None:
        pubsub = self._redis.pubsub(ignore_subscribe_messages=True)
        try:
            pubsub.psubscribe(self._competition_pattern, self._user_pattern)
        except Exception as exc:  # pragma: no cover - Redis unavailable
            self._listener_error = exc
            with self._lock:
                if self._listener is threading.current_thread():
                    self._listener = None
                    self._ready = None
            ready.set()
            try:
                pubsub.close()
            except Exception:
                pass
            return
        ready.set()
        last_renew = 0.0
        failed = False
        try:
            while True:
                if not self._has_listeners():
                    with self._lock:
                        if not self._by_member and self._listener is threading.current_thread():
                            self._listener = None
                            self._ready = None
                            break
                message = pubsub.get_message(timeout=0.25)
                if message and message.get("type") == "pmessage":
                    channel = str(message.get("channel", ""))
                    # The originating worker already woke its local sockets
                    # directly, so its own redis echo is ignored.  Everything
                    # else comes from another worker/instance.
                    if str(message.get("data", "")) != self._instance_id:
                        if channel.startswith(self._competition_prefix):
                            self._notify_room(channel[len(self._competition_prefix) :])
                        elif channel.startswith(self._user_prefix):
                            raw_user = channel[len(self._user_prefix) :]
                            try:
                                self._revoke_local(int(raw_user))
                            except ValueError:
                                pass
                now = time.monotonic()
                if now - last_renew >= self._lease_ms / 3000:
                    last_renew = now
                    self._renew_local()
        except Exception:  # pragma: no cover - reconnect handled by clients
            failed = True
            logger.exception("Competition Redis pub/sub listener failed")
        finally:
            with self._lock:
                current = self._listener is threading.current_thread()
                if current:
                    self._listener = None
                    self._ready = None
                subscribers = tuple(self._by_member.values()) if failed else ()
            for subscription in subscribers:
                subscription.revoke()
            try:
                pubsub.close()
            except Exception:
                pass

    def _renew_local(self) -> None:
        with self._lock:
            subscribers = tuple(self._by_member.values())
        if not subscribers:
            return
        try:
            now_seconds, now_micros = self._redis.time()
            expiry = now_seconds * 1000 + now_micros // 1000 + self._lease_ms
            users: dict[int | None, dict[str, float]] = {}
            for subscription in subscribers:
                users.setdefault(subscription.user_id, {})[subscription.member] = expiry
            pipe = self._redis.pipeline(transaction=False)
            for user_id, mapping in users.items():
                user_key = self._user_key(user_id)
                pipe.zadd(user_key, mapping)
                pipe.pexpire(user_key, self._lease_ms + 1000)
            # Every subscription belongs to the global set as well.  When the
            # user key *is* the global key, the loop above already refreshed it.
            global_members = {
                subscription.member: expiry for subscription in subscribers
            }
            if any(user_id is not None for user_id in users):
                pipe.zadd(self._global_key, global_members)
                pipe.pexpire(self._global_key, self._lease_ms + 1000)
            pipe.execute()
        except RedisError:
            logger.exception("Failed to renew competition WebSocket leases")

    def subscribe(
        self, competition_uuid: str, user_id: int | None = None
    ) -> CompetitionSubscription | None:
        """Register a subscriber globally, or return None at a connection cap."""
        room_key = str(competition_uuid)
        member = uuid.uuid4().hex
        try:
            allowed = int(
                self._acquire_conn(
                    keys=[self._global_key, self._user_key(user_id)],
                    args=[
                        member,
                        self._lease_ms,
                        int(self._max_total),
                        int(self._max_per_user),
                    ],
                )
            )
        except RedisError as exc:
            logger.exception("Failed to reserve competition WebSocket connection")
            raise CompetitionHubUnavailable("realtime backend unavailable") from exc
        if not allowed:
            return None
        subscription = CompetitionSubscription(user_id, member)
        with self._lock:
            self._rooms.setdefault(room_key, set()).add(subscription)
            if user_id is not None:
                self._users.setdefault(int(user_id), set()).add(subscription)
            self._by_member[member] = subscription
        ready = self._ensure_listener()
        if not ready.wait(timeout=5.0) or self._listener_error is not None:
            # Roll back both local and global registration before reporting the
            # connection as unavailable.
            self._remove_local(subscription)
            self._release_remote(subscription)
            logger.error("Competition Redis subscription unavailable: %s", self._listener_error)
            raise CompetitionHubUnavailable("realtime subscription unavailable")
        return subscription

    def _remove_local(self, subscription: CompetitionSubscription) -> bool:
        with self._lock:
            existing = self._by_member.pop(subscription.member, None)
            if existing is None:
                return False
            for subscribers in list(self._rooms.values()):
                subscribers.discard(existing)
            for subscribers in list(self._users.values()):
                subscribers.discard(existing)
            self._rooms = {key: value for key, value in self._rooms.items() if value}
            self._users = {key: value for key, value in self._users.items() if value}
            return True

    def _release_remote(self, subscription: CompetitionSubscription) -> None:
        try:
            self._release_conn(
                keys=[self._global_key, self._user_key(subscription.user_id)],
                args=[subscription.member],
            )
        except RedisError:  # pragma: no cover - TTL will clean up
            logger.exception("Failed to release competition WebSocket lease")

    def unsubscribe(
        self, competition_uuid: str, subscription: CompetitionSubscription
    ) -> None:
        if self._remove_local(subscription):
            self._release_remote(subscription)

    def _notify_room(self, competition_uuid: str) -> None:
        with self._lock:
            subscribers = tuple(self._rooms.get(str(competition_uuid), ()))
        for subscription in subscribers:
            subscription.notify()

    def _revoke_local(self, user_id: int) -> int:
        with self._lock:
            targets = tuple(self._users.get(int(user_id), ()))
        for subscription in targets:
            subscription.revoke()
        return len(targets)

    def publish(self, competition_uuid: str) -> None:
        uuid_value = str(competition_uuid)
        # Wake this worker's sockets immediately; Redis carries the same event
        # to every other worker's listener thread.
        self._notify_room(uuid_value)
        try:
            self._redis.publish(
                f"{self._competition_prefix}{uuid_value}", self._instance_id
            )
        except RedisError:  # pragma: no cover - local delivery still happened
            logger.exception("Failed to publish competition change to Redis")

    def revoke_user(self, user_id: int) -> int:
        """Ask every socket of *user_id*, on any worker, to close."""
        local = self._revoke_local(user_id)
        try:
            self._redis.publish(
                f"{self._user_prefix}{int(user_id)}", self._instance_id
            )
        except RedisError:  # pragma: no cover - local revocation still happened
            logger.exception("Failed to publish user revocation to Redis")
        return local

    @property
    def total_subscribers(self) -> int:
        with self._lock:
            return len(self._by_member)


def publish_competition_change(competition_uuid: str) -> None:
    """Wake all sockets watching a competition after a committed change."""
    hub = current_app.extensions.get("competition_hub")
    if hub is not None:
        hub.publish(str(competition_uuid))


def revoke_user_sockets(user_id: int) -> None:
    """Close all WebSocket subscriptions belonging to a user (best effort)."""
    hub = current_app.extensions.get("competition_hub")
    if hub is not None:
        hub.revoke_user(user_id)
