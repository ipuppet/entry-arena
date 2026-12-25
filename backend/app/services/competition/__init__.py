"""Competition (room match) lifecycle, participation and leaderboard rules.

Business rules all live here so the HTTP layer stays thin:

* Any logged-in user can create a competition (draft) with thresholds.
* An admin-designated ``is_competition_set`` bank or a bank owned by the
  creator (including a private bank) can be chosen.
* Creator publishes (open) -> players join -> creator starts (running) ->
  every participant can start exactly one attempt session -> creator finishes.
* The creator chooses which columns of the set are used (all by default).
* A finished attempt gets the net correct-work score from
  ``scoring.summarize``; ``scoring.apply_thresholds`` additionally zeroes the
  effective score when the minimum speed, accuracy or completion thresholds
  are missed (``raw_score`` keeps the ungated net-work score).

Implementation is split by responsibility:

* ``core``          -- constants, lock, validation and access rules
* ``queries``       -- list, detail and leaderboard read models
* ``lifecycle``     -- create / update / delete / publish / start / finish
* ``participation`` -- join by link or invite code and start an attempt
* ``deadlines``     -- countdown enforcement and automatic room completion
"""

from .core import (
    can_view_competition,
    competition_guard,
    find_competition_by_uuid,
    require_visible_competition,
)
from .deadlines import (
    enforce_competition_deadline_locked,
    enforce_due_competitions,
    finish_if_all_done_locked,
)
from .lifecycle import (
    create_competition,
    delete_competition,
    finish_competition,
    publish_competition,
    start_competition,
    update_competition,
)
from .participation import (
    join_competition,
    join_competition_by_code,
    join_public_competition,
    start_attempt,
)
from .queries import (
    competition_detail_for,
    leaderboard,
    list_competition_set_banks,
    list_competitions,
)

__all__ = [
    "can_view_competition",
    "competition_detail_for",
    "competition_guard",
    "create_competition",
    "delete_competition",
    "enforce_competition_deadline_locked",
    "enforce_due_competitions",
    "find_competition_by_uuid",
    "finish_competition",
    "finish_if_all_done_locked",
    "join_competition",
    "join_competition_by_code",
    "join_public_competition",
    "leaderboard",
    "list_competition_set_banks",
    "list_competitions",
    "publish_competition",
    "require_visible_competition",
    "start_attempt",
    "start_competition",
    "update_competition",
]
