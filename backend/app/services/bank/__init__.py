"""Question bank lifecycle, visibility and permission rules.

Routes stay thin: they parse the request, call one of these functions and
serialize the result.  All state transitions are enforced here so the same
rules apply to HTTP, CLI and the scheduled competition lifecycle.

Implementation is split by responsibility:

* ``core``       -- shared lock, visibility and live-usage checks
* ``queries``    -- list scopes for players, owners and reviewers
* ``lifecycle``  -- create, update and delete
* ``questions``  -- replace columns and rows of a draft bank
* ``moderation`` -- submit, withdraw, review and competition-set designation
"""

from .core import can_view, find_bank_by_uuid, is_available, require_visible_bank
from .lifecycle import create_bank, delete_bank, update_bank
from .moderation import review_bank, set_competition_set, submit_bank, withdraw_bank
from .queries import (
    list_available,
    list_competition_sets,
    list_for_admin,
    list_mine,
    list_visible,
)
from .questions import replace_questions

__all__ = [
    "can_view",
    "create_bank",
    "delete_bank",
    "find_bank_by_uuid",
    "is_available",
    "list_available",
    "list_competition_sets",
    "list_for_admin",
    "list_mine",
    "list_visible",
    "replace_questions",
    "require_visible_bank",
    "review_bank",
    "set_competition_set",
    "submit_bank",
    "update_bank",
    "withdraw_bank",
]
