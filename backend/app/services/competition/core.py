"""Competition constants, lock, validation helpers and access rules."""

from __future__ import annotations

import math
import secrets
from contextlib import contextmanager

from flask import current_app
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, InvalidRequestError
from sqlalchemy.orm.exc import ObjectDeletedError

from app.extensions import db
from app.models.bank import QuestionBank
from app.models.competition import Competition, CompetitionParticipant
from app.models.user import User
from app.services import bank as bank_service
from app.utils import clean_text
from app.errors import ApiError
from app.services.bank_columns import resolve_columns
from app.infra.locks import distributed_lock

MAX_SPEED_CPM = 30000
MAX_COUNTDOWN_SECONDS = 24 * 60 * 60
DEFAULT_MIN_COMPLETION_RATE = 0.8
JOIN_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
JOIN_CODE_LENGTH = 8

# All competition state transitions run under one shared Redis lock, closing
# the create / join / update / delete and start_attempt / finish_competition
# race windows across all workers and instances.
@contextmanager
def competition_guard():
    with distributed_lock("competition"):
        yield


def _refresh_competition_or_404(comp: Competition) -> None:
    try:
        db.session.refresh(comp)
    except (InvalidRequestError, ObjectDeletedError):
        raise ApiError("COMPETITION_NOT_FOUND", "比赛不存在", 404)


def _clean_title(value) -> str:
    return clean_text(value, "比赛标题", 1, 80)


def _clean_description(value) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ApiError("VALIDATION_ERROR", "比赛说明必须是字符串", 400)
    if len(value) > 500:
        raise ApiError("VALIDATION_ERROR", "比赛说明长度不能超过 500 个字符", 400)
    return value.strip()


def _clean_min_speed(value) -> int:
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int):
        raise ApiError("VALIDATION_ERROR", "最低录入速度必须是整数（字符/分钟）", 400)
    if value < 0 or value > MAX_SPEED_CPM:
        raise ApiError("VALIDATION_ERROR", f"最低录入速度必须在 0–{MAX_SPEED_CPM} 之间", 400)
    return value


def _clean_min_accuracy(value) -> float:
    if value is None:
        return 0.0
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ApiError("VALIDATION_ERROR", "最低正确率必须是 0–1 之间的小数", 400)
    value = float(value)
    if not math.isfinite(value):
        raise ApiError("VALIDATION_ERROR", "最低正确率必须是有限数值", 400)
    if value < 0 or value > 1:
        raise ApiError("VALIDATION_ERROR", "最低正确率必须是 0–1 之间的小数（如 0.9 表示 90%）", 400)
    return round(value, 4)


def _clean_min_completion_rate(value) -> float:
    if value is None:
        return DEFAULT_MIN_COMPLETION_RATE
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ApiError("VALIDATION_ERROR", "最低完成度必须是 0–1 之间的小数", 400)
    value = float(value)
    if not math.isfinite(value):
        raise ApiError("VALIDATION_ERROR", "最低完成度必须是有限数值", 400)
    if value < 0 or value > 1:
        raise ApiError(
            "VALIDATION_ERROR",
            "最低完成度必须是 0–1 之间的小数（如 0.8 表示 80%）",
            400,
        )
    return round(value, 4)


def _clean_countdown_seconds(value) -> int:
    """0 disables the countdown; otherwise whole seconds from ``started_at``."""
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int):
        raise ApiError("VALIDATION_ERROR", "倒计时必须是整数秒", 400)
    if value < 0 or value > MAX_COUNTDOWN_SECONDS:
        raise ApiError(
            "VALIDATION_ERROR", f"倒计时必须在 0–{MAX_COUNTDOWN_SECONDS} 秒之间", 400
        )
    return value


def _clean_visibility(value) -> str:
    if value not in ("public", "private"):
        raise ApiError("VALIDATION_ERROR", "visibility 只能是 public 或 private", 400)
    return value


def _clean_join_code(value) -> str:
    if not isinstance(value, str):
        raise ApiError("VALIDATION_ERROR", "邀请码必须是字符串", 400)
    code = value.strip().upper()
    if not code or len(code) > 12:
        raise ApiError("VALIDATION_ERROR", "邀请码格式不正确", 400)
    return code


def _clean_optional_bool(value, name: str):
    """None follows each participant's preference; bool is a room override."""
    if value is None:
        return None
    if not isinstance(value, bool):
        raise ApiError("VALIDATION_ERROR", f"{name} 必须是布尔值或 null", 400)
    return value


def _generate_join_code() -> str:
    for _ in range(50):
        code = "".join(secrets.choice(JOIN_CODE_ALPHABET) for _ in range(JOIN_CODE_LENGTH))
        exists = db.session.scalar(select(Competition.id).where(Competition.join_code == code))
        if not exists:
            return code
    raise RuntimeError("Failed to generate a unique invite code")  # pragma: no cover


def _deadline_grace_seconds() -> float:
    try:
        return max(0.0, float(current_app.config["COMPETITION_DEADLINE_GRACE_SECONDS"]))
    except (TypeError, ValueError):
        return 2.0


def _find_bank_by_uuid(uuid):
    if not isinstance(uuid, str) or not uuid:
        return None
    return bank_service.find_bank_by_uuid(uuid)


def _require_eligible_set(bank, owner_id: int) -> QuestionBank:
    """Return ``bank`` when it may be used as a competition set by ``owner_id``.

    Eligible sets are admin-designated approved public banks plus every bank
    owned by the competition creator (private banks included).  The owner's
    own banks are usable regardless of review state/visibility so a private
    bank does not need to be approved or made public first.
    """
    if bank is None:
        raise ApiError(
            "BANK_NOT_AVAILABLE", "所选套题不可用或未被审核员/管理员指定为比赛套题", 409
        )
    is_own = bank.owner_id == owner_id
    if not is_own and not (bank.is_competition_set and bank_service.is_available(bank)):
        raise ApiError(
            "BANK_NOT_AVAILABLE", "所选套题不可用或未被审核员/管理员指定为比赛套题", 409
        )
    if not bank.question_count:
        raise ApiError("EMPTY_BANK", "所选套题没有题目", 409)
    return bank


def _resolve_comp_columns(comp: Competition) -> list[dict]:
    """Refresh competition columns from the current bank layout by key."""
    bank = comp.bank
    if bank is None:
        raise ApiError("BANK_NOT_AVAILABLE", "比赛套题当前不可用，请联系比赛创建者", 409)
    keys = [column["key"] for column in (comp.columns or [])]
    try:
        return resolve_columns(bank.columns, keys)
    except ApiError as err:
        if err.status == 400:
            raise ApiError(
                "BANK_NOT_AVAILABLE", "比赛所选的题目列在当前套题中已不可用，请联系比赛创建者", 409
            )
        raise


def find_competition_by_uuid(uuid: str) -> Competition | None:
    if not isinstance(uuid, str) or not uuid:
        return None
    return db.session.scalar(select(Competition).where(Competition.uuid == uuid))


def can_view_competition(comp: Competition, user: User) -> bool:
    if user.is_admin or comp.creator_id == user.id:
        return True
    return comp.status != "draft"


def require_visible_competition(uuid: str, user: User) -> Competition:
    comp = find_competition_by_uuid(uuid)
    if comp is None or not can_view_competition(comp, user):
        raise ApiError("COMPETITION_NOT_FOUND", "比赛不存在", 404)
    return comp


def _require_creator(comp: Competition, user: User) -> None:
    if comp.creator_id != user.id:
        raise ApiError("FORBIDDEN", "只有比赛创建者可以执行此操作", 403)


def _require_owner_or_admin(comp: Competition, user: User) -> None:
    if comp.creator_id != user.id and not user.is_admin:
        raise ApiError("FORBIDDEN", "只有比赛创建者或管理员可以执行此操作", 403)


def _find_participant(comp: Competition, user: User) -> CompetitionParticipant | None:
    return db.session.scalar(
        select(CompetitionParticipant).where(
            CompetitionParticipant.competition_id == comp.id,
            CompetitionParticipant.user_id == user.id,
        )
    )


def _get_or_create_participant(comp: Competition, user: User) -> CompetitionParticipant:
    participant = _find_participant(comp, user)
    if participant is None:
        try:
            # A savepoint lets us recover from two concurrent joins without
            # rolling back the caller's outer transaction.
            with db.session.begin_nested():
                participant = CompetitionParticipant(
                    competition_id=comp.id, user_id=user.id, status="joined"
                )
                db.session.add(participant)
                db.session.flush()
        except IntegrityError:
            participant = _find_participant(comp, user)
            if participant is None:
                raise
    return participant
