"""In-process pub/sub for real-time competition updates.

The REST API remains the source of truth.  WebSocket connections subscribe to
a competition room and re-read their personalized snapshot whenever the room
is notified.  Notifications contain only a room change, never another user's
private data, so the snapshot is always built for the authenticated viewer.

Gunicorn must run a single worker process (the default in ``scripts/start.sh``)
for notifications to reach every subscriber.  Running multiple worker
processes would require a shared broker such as Redis.
"""

from __future__ import annotations

import threading

from flask import current_app


class CompetitionSubscription:
    """A coalescing change signal for one WebSocket connection."""

    __slots__ = ("changed", "revoked", "user_id")

    def __init__(self, user_id: int | None = None) -> None:
        self.changed = threading.Event()
        self.revoked = threading.Event()
        self.user_id = user_id

    def notify(self) -> None:
        self.changed.set()

    def revoke(self) -> None:
        # Waking ``changed`` makes the socket loop re-check revoked immediately
        # instead of waiting for the next competition update.
        self.revoked.set()
        self.changed.set()


class CompetitionHub:
    """Thread-safe fan-out to subscribers of competition rooms."""

    def __init__(self, *, max_per_user: int = 4, max_total: int = 32) -> None:
        self._lock = threading.Lock()
        self._rooms: dict[str, set[CompetitionSubscription]] = {}
        self._user_counts: dict[int, int] = {}
        self._total = 0
        self._max_per_user = max_per_user
        self._max_total = max_total

    def subscribe(
        self, competition_uuid: str, user_id: int | None = None
    ) -> CompetitionSubscription | None:
        """Register a subscriber, or return None when a connection limit is hit."""
        with self._lock:
            if self._max_total > 0 and self._total >= self._max_total:
                return None
            if (
                user_id is not None
                and self._max_per_user > 0
                and self._user_counts.get(user_id, 0) >= self._max_per_user
            ):
                return None
            subscription = CompetitionSubscription(user_id)
            self._rooms.setdefault(str(competition_uuid), set()).add(subscription)
            self._total += 1
            if user_id is not None:
                self._user_counts[user_id] = self._user_counts.get(user_id, 0) + 1
        return subscription

    def unsubscribe(
        self, competition_uuid: str, subscription: CompetitionSubscription
    ) -> None:
        with self._lock:
            room = self._rooms.get(str(competition_uuid))
            if room is None or subscription not in room:
                return
            room.discard(subscription)
            self._total = max(0, self._total - 1)
            user_id = subscription.user_id
            if user_id is not None:
                remaining = self._user_counts.get(user_id, 0) - 1
                if remaining > 0:
                    self._user_counts[user_id] = remaining
                else:
                    self._user_counts.pop(user_id, None)
            if not room:
                self._rooms.pop(str(competition_uuid), None)

    def publish(self, competition_uuid: str) -> None:
        with self._lock:
            subscribers = tuple(self._rooms.get(str(competition_uuid), ()))
        for subscription in subscribers:
            subscription.notify()

    def revoke_user(self, user_id: int) -> int:
        """Ask every socket of *user_id* to close on its next loop iteration."""
        with self._lock:
            targets = [
                subscription
                for room in self._rooms.values()
                for subscription in room
                if subscription.user_id == user_id
            ]
        for subscription in targets:
            subscription.revoke()
        return len(targets)

    def subscriber_count(self, competition_uuid: str) -> int:
        with self._lock:
            return len(self._rooms.get(str(competition_uuid), ()))

    @property
    def total_subscribers(self) -> int:
        with self._lock:
            return self._total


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
