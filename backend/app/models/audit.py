"""Audit trail for privileged administrator operations."""

from __future__ import annotations

from app.extensions import db
from app.utils import to_iso, utcnow


class AuditLog(db.Model):
    __tablename__ = "audit_logs"
    __table_args__ = (
        db.Index("ix_audit_logs_action_created", "action", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    actor_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    action = db.Column(db.String(64), nullable=False)
    target_type = db.Column(db.String(32), nullable=False)
    target_uuid = db.Column(db.String(64), nullable=True)
    detail = db.Column(db.JSON, nullable=True)
    ip = db.Column(db.String(64), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    actor = db.relationship("User")

    def to_dict(self) -> dict:
        actor = self.actor
        return {
            "id": self.id,
            "action": self.action,
            "target_type": self.target_type,
            "target_uuid": self.target_uuid,
            "detail": self.detail,
            "ip": self.ip,
            "created_at": to_iso(self.created_at),
            "actor": (
                {
                    "uuid": actor.uuid,
                    "username": actor.username,
                    "nickname": actor.nickname,
                }
                if actor
                else None
            ),
        }
