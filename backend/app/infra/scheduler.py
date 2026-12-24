"""Background countdown scheduler for timed competitions.

Every worker runs a lightweight ticker, but a short-lived Redis lock elects
exactly one ticker per interval.  Request paths also call
``enforce_competition_deadline_locked`` as a safety net, and the manual finish
actions remain available at any time.
"""

from __future__ import annotations

import os
import threading

from app.infra.locks import try_distributed_lock
from app.infra.realtime import publish_competition_change


def start_competition_scheduler(app) -> threading.Thread | None:
    """Start the deadline ticker unless running under tests or the reloader parent."""
    if app.config.get("TESTING"):
        # Tests invoke ``enforce_due_competitions`` directly for determinism.
        return None
    if app.debug and os.environ.get("WERKZEUG_RUN_MAIN") != "true":
        # The Werkzeug reloader imports the app in its watcher process too;
        # only the serving child must own the scheduler thread.
        return None
    interval = max(0.2, float(app.config["COMPETITION_SCHEDULER_INTERVAL_SECONDS"]))
    tick_lock_ttl = max(5.0, interval * 5)
    stop_event = threading.Event()

    def loop() -> None:
        from app.extensions import db
        from app.services import competition

        while not stop_event.wait(interval):
            try:
                with app.app_context():
                    with try_distributed_lock(
                        "competition-scheduler", ttl_seconds=tick_lock_ttl
                    ) as acquired:
                        if not acquired:
                            continue
                        uuids = competition.enforce_due_competitions()
                        for uuid in uuids:
                            publish_competition_change(uuid)
            except Exception:  # pragma: no cover - keep the ticker alive
                app.logger.exception("Competition deadline scheduler tick failed")
                try:
                    with app.app_context():
                        db.session.rollback()
                except Exception:
                    pass

    thread = threading.Thread(
        target=loop,
        name="competition-deadline-scheduler",
        daemon=True,
    )
    thread.start()
    return thread
