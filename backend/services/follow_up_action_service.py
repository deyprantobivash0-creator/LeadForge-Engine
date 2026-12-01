"""One internal effect, live human authority, atomic result/state/audit settlement."""
from datetime import datetime, timezone
from uuid import uuid4
from backend.core.exceptions import LeadForgeException
from backend.database.transactions import service_transaction, service_savepoint
from backend.repositories.follow_up_action_repository import FollowUpActionRepository
from backend.repositories.decision_ledger_repository import DecisionLedgerRepository
from backend.repositories.lead_repository import LeadRepository
from backend.repositories.audit_repository import AuditRepository
from backend.schemas.action_permission import ActionPermission
from backend.schemas.audit_event import AuditLeadTarget, FollowUpAuditDetails
from backend.schemas.execution_principal import PrincipalType
from backend.schemas.follow_up_action import ActionDetail, PrepareFollowUp, ActionCommand
from backend.services.action_permission_service import ActionPermissionService
from backend.services.audit_event_builder import AuditEventBuilder, capture_authorization_receipt
from backend.services.command_audit import command_audit_boundary
from backend.services.execution_identity import require_tenant_identity


def conflict():
    raise LeadForgeException("Action state or revision changed. Refresh before continuing.",
                             status_code=409, error_code="ACTION_CONFLICT")


class InternalFollowUpExecutor:
    """Fixed local operation. No transport, plugins, callbacks or retries."""
    def execute(self, repository, action, org, actor):
        if action.action_type != "CREATE_INTERNAL_FOLLOW_UP_TASK" or action.status != "EXECUTING":
            raise ValueError("Unsupported internal execution.")
        task_id = str(uuid4())
        repository.create_task(dict(id=task_id, organization_id=org, lead_id=action.lead_id,
            action_id=str(action.id), title=action.title, created_at=datetime.now(timezone.utc), created_by=actor))
        return task_id


class FollowUpActionService:
    def __init__(self, db):
        self.db = db
        self.repository = FollowUpActionRepository(db)

    def authority(self, principal, permission, operation=None):
        require_tenant_identity(principal, principal.organization_id)
        if principal.principal_type != PrincipalType.USER:
            raise LeadForgeException("Human authorization required.", status_code=403, error_code="ACTION_PERMISSION_DENIED")
        decision, context = ActionPermissionService(self.db).require_with_context(principal, permission,
            principal.organization_id, audit_operation=operation, audit_action=permission)
        return capture_authorization_receipt(principal, decision, context)

    def lock_lead(self, org, lead):
        if LeadRepository(self.db).get_lead_for_lifecycle_update(lead, org) is None:
            raise LeadForgeException("Lead unavailable.", status_code=404, error_code="LEAD_NOT_FOUND")

    def audit(self, principal, permission, receipt, action, state, result=None):
        AuditRepository(self.db).append(AuditEventBuilder.follow_up_completed(principal,
            permission=permission, target=AuditLeadTarget(principal.organization_id, action.lead_id),
            authorization=receipt, details=FollowUpAuditDetails(str(action.id), action.revision, state, result),
            occurred_at=datetime.now(timezone.utc)))

    def detail(self, principal, lead, action_id):
        self.authority(principal, ActionPermission.LEAD_READ)
        return self._detail(principal.organization_id, lead, action_id)

    def _detail(self, org, lead, action_id):
        action = self.repository.get(org, lead, action_id)
        if action is None:
            raise LeadForgeException("Action unavailable.", status_code=404, error_code="ACTION_NOT_FOUND")
        return ActionDetail(action=action, result=self.repository.result(org, lead, action_id),
                            history=self.repository.history(org, lead, action_id))

    def list(self, principal, lead, limit=20, offset=0, decision=None):
        self.authority(principal, ActionPermission.LEAD_READ)
        if not 1 <= limit <= 100 or not 0 <= offset <= 100000000:
            raise ValueError("Invalid pagination.")
        return self.repository.list(principal.organization_id, lead, limit, offset, decision)

    def prepare(self, principal, lead, payload):
        payload = PrepareFollowUp.model_validate(payload)
        org = principal.organization_id
        permission = ActionPermission.FOLLOW_UP_PREPARE
        with command_audit_boundary(self.db) as operation, service_transaction(self.db), self.db.no_autoflush:
            self.lock_lead(org, lead)
            receipt = self.authority(principal, permission, operation)
            decision = DecisionLedgerRepository(self.db).get(org, lead, payload.decision_id)
            if decision is None:
                raise LeadForgeException("Decision unavailable.", status_code=404, error_code="DECISION_NOT_FOUND")
            if decision.recommended_action.value not in {"QUALIFY", "PREPARE_OUTREACH", "NURTURE"}:
                raise LeadForgeException("This recommendation is not eligible for an internal follow-up.",
                    status_code=422, error_code="ACTION_INELIGIBLE")
            if self.repository.active(org, payload.decision_id):
                conflict()
            action_id = str(uuid4())
            self.repository.append(dict(id=action_id, organization_id=org, lead_id=lead,
                decision_id=str(payload.decision_id), action_type=payload.action_type,
                title="Review recorded recommendation and plan internal follow-up", status="PREPARED", revision=1,
                prepared_at=datetime.now(timezone.utc), prepared_by=int(principal.actor_id)))
            action = self.repository.get(org, lead, action_id)
            self.audit(principal, permission, receipt, action, "PREPARED")
            result = self._detail(org, lead, action_id)
        return result

    def command(self, principal, lead, action_id, command, payload):
        payload = ActionCommand.model_validate(payload)
        if command not in {"approve", "reject", "execute"}:
            raise ValueError("Unsupported command.")
        permission = ActionPermission.FOLLOW_UP_EXECUTE if command == "execute" else ActionPermission.FOLLOW_UP_REVIEW
        org = principal.organization_id
        with command_audit_boundary(self.db) as operation, service_transaction(self.db), self.db.no_autoflush:
            self.lock_lead(org, lead)
            receipt = self.authority(principal, permission, operation)
            action = self._detail(org, lead, action_id).action
            # A replay is observable as a conflict; it never starts another effect.
            if action.revision != payload.expected_revision:
                conflict()
            before = "APPROVED" if command == "execute" else "PREPARED"
            after = {"approve": "APPROVED", "reject": "REJECTED", "execute": "EXECUTING"}[command]
            if action.status != before or not self.repository.transition(action, org, before, after):
                conflict()
            action = self.repository.get(org, lead, action_id)
            self.audit(principal, permission, receipt, action, after)
            if command == "execute":
                task_id = None
                try:
                    with service_savepoint(self.db):
                        task_id = InternalFollowUpExecutor().execute(self.repository, action, org, int(principal.actor_id))
                except (ValueError, RuntimeError):
                    # Only a recovered local executor failure is terminal. Lost connections,
                    # broken savepoints and DB settlement failures propagate and roll back.
                    after = "FAILED"
                else:
                    after = "SUCCEEDED"
                if not self.repository.transition(action, org, "EXECUTING", after):
                    conflict()
                action = self.repository.get(org, lead, action_id)
                self.audit(principal, permission, receipt, action, after, task_id if after == "SUCCEEDED" else None)
            result = self._detail(org, lead, action_id)
        return result
