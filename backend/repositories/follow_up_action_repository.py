"""Tenant-scoped persistence; caller owns authorization and E02 settlement."""
from sqlalchemy import select, update
from backend.models.follow_up_action import FollowUpAction, InternalFollowUpTask
from backend.models.audit_event import AuditEvent
from backend.schemas.follow_up_action import FollowUpRecord, TaskResult, ActionEvent


class FollowUpActionRepository:
    def __init__(self, db):
        self.db = db

    def get(self, org, lead, action_id):
        row = self.db.execute(select(FollowUpAction.__table__).where(
            FollowUpAction.organization_id == org, FollowUpAction.lead_id == lead,
            FollowUpAction.id == str(action_id))).mappings().one_or_none()
        return FollowUpRecord.model_validate(dict(row)) if row else None

    def active(self, org, decision):
        return self.db.scalar(select(FollowUpAction.id).where(
            FollowUpAction.organization_id == org, FollowUpAction.decision_id == str(decision),
            FollowUpAction.status != "REJECTED"))

    def append(self, values):
        self.db.add(FollowUpAction(**values))
        self.db.flush()

    def transition(self, action, org, before, after):
        result = self.db.execute(update(FollowUpAction).where(
            FollowUpAction.organization_id == org, FollowUpAction.lead_id == action.lead_id,
            FollowUpAction.id == str(action.id), FollowUpAction.revision == action.revision,
            FollowUpAction.status == before).values(status=after, revision=action.revision + 1)
            .execution_options(synchronize_session=False))
        return result.rowcount == 1

    def list(self, org, lead, limit, offset, decision=None):
        rows = self.db.execute(select(FollowUpAction.__table__).where(
            FollowUpAction.organization_id == org, FollowUpAction.lead_id == lead,
            *([FollowUpAction.decision_id == str(decision)] if decision else []))
            .order_by(FollowUpAction.prepared_at.desc(), FollowUpAction.id.desc())
            .limit(limit).offset(offset)).mappings()
        return [FollowUpRecord.model_validate(dict(r)) for r in rows]

    def create_task(self, values):
        self.db.add(InternalFollowUpTask(**values))
        self.db.flush()

    def result(self, org, lead, action_id):
        row = self.db.execute(select(InternalFollowUpTask.__table__).where(
            InternalFollowUpTask.organization_id == org, InternalFollowUpTask.lead_id == lead,
            InternalFollowUpTask.action_id == str(action_id))).mappings().one_or_none()
        return TaskResult.model_validate(dict(row)) if row else None

    def history(self, org, lead, action_id):
        rows = self.db.execute(select(AuditEvent.event_id, AuditEvent.actor_id, AuditEvent.authority_role,
            AuditEvent.occurred_at, AuditEvent.details).where(AuditEvent.organization_id == org,
            AuditEvent.target_type == "lead", AuditEvent.target_id == str(lead),
            AuditEvent.action.in_(["lead.followup.prepare", "lead.followup.review", "lead.followup.execute"]),
            AuditEvent.details["action_id"].as_string() == str(action_id))
            # Revisions are the action's governed transition sequence. UUIDs do
            # not encode chronology when the clock gives multiple events the
            # same timestamp. Preserve timestamp ordering; resolve ties by the
            # existing immutable revision before the final stable identity.
            .order_by(AuditEvent.occurred_at, AuditEvent.details["revision"].as_integer(),
                      AuditEvent.event_id).limit(6)).mappings()
        return [ActionEvent(event_id=r["event_id"], actor_id=r["actor_id"], authority_role=r["authority_role"],
            occurred_at=r["occurred_at"], transition=r["details"]["transition"], revision=r["details"]["revision"]) for r in rows]
