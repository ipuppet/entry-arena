"""Competition list, detail and leaderboard read models."""

from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload

from app.extensions import db
from app.models.competition import Competition, CompetitionParticipant
from app.models.user import User
from app.services import bank as bank_service
from app.utils import paginated
from app.errors import ApiError

from .core import _find_participant

# ---------------------------------------------------------------------------
# Leaderboard / serialization
# ---------------------------------------------------------------------------

def leaderboard(comp: Competition) -> list[dict]:
    """Ranked finishers first (score desc, speed desc, accuracy desc, time asc)."""
    # Eager-load each participant's user in one extra query: to_dict(
    # include_user=True) below would otherwise emit one SELECT per row.
    participants = list(
        db.session.scalars(
            select(CompetitionParticipant)
            .where(CompetitionParticipant.competition_id == comp.id)
            .options(
                selectinload(CompetitionParticipant.user),
                selectinload(CompetitionParticipant.session),
            )
            .order_by(CompetitionParticipant.id)
        )
    )
    finished = [p for p in participants if p.status == "finished"]
    finished.sort(
        key=lambda p: (
            -(p.score or 0),
            -(p.speed_cpm or 0),
            -(p.accuracy or 0.0),
            p.duration_ms if p.duration_ms is not None else 10**12,
            p.id,
        )
    )
    others = sorted(
        [p for p in participants if p.status != "finished"],
        key=lambda p: p.id,
    )
    rows = [
        p.to_dict(include_user=True, rank=index + 1) for index, p in enumerate(finished)
    ]
    rows.extend(p.to_dict(include_user=True, rank=None) for p in others)
    return rows


def competition_detail_for(comp: Competition, user: User) -> dict:
    can_see_code = user.is_admin or comp.creator_id == user.id
    data = comp.to_dict(include_bank=True, include_join_code=can_see_code)
    participant = _find_participant(comp, user)
    data["is_creator"] = comp.creator_id == user.id
    data["my_participant"] = participant.to_dict() if participant else None
    data["leaderboard"] = leaderboard(comp)
    return data


def list_competitions(user: User, scope: str, page: int, page_size: int) -> dict:
    if scope not in ("all", "mine", "joined"):
        raise ApiError("VALIDATION_ERROR", "scope 只能是 all、mine 或 joined", 400)
    stmt = select(Competition)
    if scope == "mine":
        stmt = stmt.where(Competition.creator_id == user.id)
    elif scope == "joined":
        stmt = stmt.join(
            CompetitionParticipant,
            CompetitionParticipant.competition_id == Competition.id,
        ).where(CompetitionParticipant.user_id == user.id)
    else:
        stmt = stmt.where(Competition.status != "draft")
        if not user.is_admin:
            joined_this_competition = (
                select(CompetitionParticipant.id)
                .where(
                    CompetitionParticipant.competition_id == Competition.id,
                    CompetitionParticipant.user_id == user.id,
                )
                .exists()
            )
            # Private competitions are hidden from non-participants.  Creators
            # keep seeing their own rooms; participants keep them in the list.
            stmt = stmt.where(
                or_(
                    Competition.visibility == "public",
                    Competition.creator_id == user.id,
                    joined_this_competition,
                )
            )
    stmt = stmt.order_by(Competition.created_at.desc(), Competition.id.desc())
    # to_dict() serializes the creator for every row; selectin-load them all
    # in one query instead of one SELECT per competition.
    stmt = stmt.options(selectinload(Competition.creator))
    total = db.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.session.scalars(stmt.offset((page - 1) * page_size).limit(page_size)).all()
    # Fetch the viewer's participant row for the whole page in one query
    # instead of calling _find_participant once per competition (N+1).
    participant_by_competition: dict[int, CompetitionParticipant] = {}
    competition_ids = [comp.id for comp in rows]
    if competition_ids:
        mine = db.session.scalars(
            select(CompetitionParticipant).where(
                CompetitionParticipant.competition_id.in_(competition_ids),
                CompetitionParticipant.user_id == user.id,
            ).options(selectinload(CompetitionParticipant.session))
        ).all()
        participant_by_competition = {
            participant.competition_id: participant for participant in mine
        }
    items = []
    for comp in rows:
        item = comp.to_dict(
            include_join_code=user.is_admin or comp.creator_id == user.id
        )
        participant = participant_by_competition.get(comp.id)
        item["is_creator"] = comp.creator_id == user.id
        item["my_participant"] = participant.to_dict() if participant else None
        items.append(item)
    return paginated(items, page, page_size, total)


def list_competition_set_banks(user: User) -> list[dict]:
    return bank_service.list_competition_sets(user)
