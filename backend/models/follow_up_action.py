"""Internal actions and results; historical evidence lives in the existing audit stream."""
from datetime import datetime
from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, Integer, String, event, column
from sqlalchemy.orm import Mapped, mapped_column
from backend.database.base import Base
from backend.models.audit_event import AuditUTCDateTime


class FollowUpAction(Base):
    __tablename__ = "follow_up_actions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    organization_id: Mapped[int] = mapped_column(Integer, nullable=False)
    lead_id: Mapped[int] = mapped_column(Integer, nullable=False)
    decision_id: Mapped[str] = mapped_column(String(36), nullable=False)
    action_type: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    prepared_at: Mapped[datetime] = mapped_column(AuditUTCDateTime(), nullable=False)
    prepared_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "lead_id", "decision_id"],
            ["decision_ledger.organization_id", "decision_ledger.lead_id", "decision_ledger.id"], ondelete="RESTRICT"),
        CheckConstraint("action_type = 'CREATE_INTERNAL_FOLLOW_UP_TASK'", name="supported_type"),
        CheckConstraint("status IN ('PREPARED','APPROVED','REJECTED','EXECUTING','SUCCEEDED','FAILED')", name="state"),
        CheckConstraint("revision >= 1 AND length(title) BETWEEN 1 AND 200 AND length(id) = 36", name="bounds"),
        Index("ux_follow_up_scope", "organization_id", "lead_id", "id", unique=True),
        Index("ux_follow_up_active_decision", "organization_id", "decision_id", "action_type", unique=True,
              sqlite_where=column("status") != "REJECTED", postgresql_where=column("status") != "REJECTED"),
    )


class InternalFollowUpTask(Base):
    __tablename__ = "internal_follow_up_tasks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    organization_id: Mapped[int] = mapped_column(Integer, nullable=False)
    lead_id: Mapped[int] = mapped_column(Integer, nullable=False)
    action_id: Mapped[str] = mapped_column(String(36), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(AuditUTCDateTime(), nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "lead_id", "action_id"],
            ["follow_up_actions.organization_id", "follow_up_actions.lead_id", "follow_up_actions.id"], ondelete="RESTRICT"),
    )


@event.listens_for(InternalFollowUpTask, "before_update")
@event.listens_for(InternalFollowUpTask, "before_delete")
def immutable_result(_mapper, _connection, _target):
    raise ValueError("Internal execution results are immutable.")
