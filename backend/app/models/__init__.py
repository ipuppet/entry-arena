"""Model package: importing it registers every table with SQLAlchemy metadata."""

from app.models.user import User
from app.models.bank import Question, QuestionBank
from app.models.competition import Competition, CompetitionParticipant
from app.models.practice import SessionQuestion, SessionCheckpoint, AnswerSession
from app.models.audit import AuditLog

__all__ = [
    "User",
    "QuestionBank",
    "Question",
    "Competition",
    "CompetitionParticipant",
    "AnswerSession",
    "SessionQuestion",
    "SessionCheckpoint",
    "AuditLog",
]
