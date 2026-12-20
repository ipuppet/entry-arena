"""Practice session creation, server-side scoring, history and stats.

The public API is re-exported here so callers keep importing
``app.services.practice``; implementation is split by responsibility:

* ``core``        -- shared lock, constants and validation helpers
* ``checkpoints`` -- progress snapshot validation, hash chain and acks
* ``sessions``    -- create, first-show ack and cancel/discard
* ``finish``      -- submit/finalize an attempt and idempotent retries
* ``finalize``    -- shared scoring and deadline force-submit
* ``queries``     -- history, lookup and stats
"""

from .checkpoints import save_checkpoint
from .finalize import force_finish_session_locked
from .queries import list_sessions, practice_stats_for, require_session
from .finish import finish_session
from .sessions import create_session, discard_session, mark_session_shown

__all__ = [
    "create_session",
    "discard_session",
    "finish_session",
    "force_finish_session_locked",
    "list_sessions",
    "mark_session_shown",
    "practice_stats_for",
    "require_session",
    "save_checkpoint",
]
