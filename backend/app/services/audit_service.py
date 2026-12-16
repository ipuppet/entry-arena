"""Record and query administrator audit events."""

from __future__ import annotations

from flask import has_request_context, request
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.extensions import db
from app.models.audit import AuditLog
from app.utils import paginated


def record(
    actor,
    action: str,
    target_type: str,
    target_uuid: str | None = None,
    detail=None,
) -> AuditLog:
    """Stage an audit row in the caller's transaction (caller commits)."""
    entry = AuditLog(
        actor_id=actor.id if actor is not None else None,
        action=action,
        target_type=target_type,
        target_uuid=target_uuid,
        detail=detail,
        ip=request.remote_addr if has_request_context() else None,
    )
    db.session.add(entry)
    return entry


def list_logs(page: int, page_size: int, action: str | None = None, target_type: str | None = None) -> dict:
    stmt = select(AuditLog)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    if target_type:
        stmt = stmt.where(AuditLog.target_type == target_type)
    total = db.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.session.scalars(
        stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .options(selectinload(AuditLog.actor))
    ).all()
    return paginated([row.to_dict() for row in rows], page, page_size, total)
