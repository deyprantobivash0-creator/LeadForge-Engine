"""Human-approved local simulations; explicit DB claim before one pure adapter call."""
from dataclasses import asdict
from datetime import datetime,timedelta,timezone
import json
from uuid import uuid4
from backend.core.exceptions import LeadForgeException
from backend.database.transactions import service_transaction
from backend.repositories.outreach_repository import OutreachRepository,address_key
from backend.repositories.lead_repository import LeadRepository
from backend.repositories.decision_ledger_repository import DecisionLedgerRepository
from backend.repositories.audit_repository import AuditRepository
from backend.models.outreach import OutboundMessage as M,DeliveryAttempt as A,ProviderDeliveryEvent as V
from backend.schemas.outreach import PrepareOutreach,OutreachCommand
from backend.schemas.action_permission import ActionPermission as P
from backend.schemas.execution_principal import PrincipalType
from backend.schemas.audit_event import OutreachAuditDetails,AuditLeadTarget
from backend.services.action_permission_service import ActionPermissionService
from backend.services.audit_event_builder import AuditEventBuilder,capture_authorization_receipt
from backend.services.command_audit import command_audit_boundary
from backend.integrations.outreach.base import Snapshot,SubmissionEvidence,MODE
from backend.integrations.outreach.sandbox import SandboxDeliveryAdapter
from backend.services.outreach_policy import review_allowed,approval_current,quota_available,utc_day


def reject(code,status=409):raise LeadForgeException('Sandbox request blocked. Refresh authoritative state.',status_code=status,error_code=code)


class OutreachService:
    mode=MODE

    def __init__(self,db):self.db=db;self.repo=OutreachRepository(db)
    def now(self):return datetime.now(timezone.utc)

    def authority(self,principal,permission,operation=None):
        if principal.principal_type!=PrincipalType.USER:reject('ACTION_PERMISSION_DENIED',403)
        decision,context=ActionPermissionService(self.db).require_with_context(principal,permission,principal.organization_id,audit_operation=operation,audit_action=permission if permission!=P.LEAD_READ else None)
        return capture_authorization_receipt(principal,decision,context)

    def lock(self,org,lead):
        if LeadRepository(self.db).get_lead_for_lifecycle_update(lead,org) is None:reject('LEAD_NOT_FOUND',404)
        control=self.repo.control(org,True)
        if control is None:reject('SANDBOX_UNCONFIGURED')
        return control

    def audit(self,principal,permission,receipt,message,transition,result=None):
        AuditRepository(self.db).append(AuditEventBuilder.outreach_completed(principal,permission=permission,target=AuditLeadTarget(principal.organization_id,message['lead_id']),authorization=receipt,
            details=OutreachAuditDetails(message['id'],message['version'],transition,result),occurred_at=self.now()))

    def require_message(self,org,lead,message):
        value=self.repo.get(org,lead,message)
        if value is None:reject('OUTREACH_NOT_FOUND',404)
        return value

    def eligibility(self,org,lead,message):
        value=Snapshot(**json.loads(message['snapshot']));key=address_key(org,value.recipient);now=self.now();reasons=[]
        control=self.repo.control(org);sender=self.repo.sender(org,value.sender_identity_id);current=self.repo.lead(org,lead)
        if current is None or current['email']!=value.recipient:reasons.append('RECIPIENT_CHANGED')
        if control is None:reasons.append('SANDBOX_UNCONFIGURED')
        elif control['disabled']:reasons.append('DISPATCH_DISABLED')
        if not sender or not sender['ready'] or not sender['synthetic'] or sender['version']!=value.sender_version or sender['address']!=value.sender:reasons.append('SENDER_UNVERIFIED')
        if not self.repo.evidence(org,lead,key,now):reasons.append('PROVENANCE_OR_CONSENT_MISSING')
        if self.repo.suppressed(org,key):reasons.append('SUPPRESSED')
        if message['status']=='APPROVED' and (not message['approved_at'] or not approval_current(message['approved_at'],now)):reasons.append('APPROVAL_EXPIRED')
        org_count,sender_count=self.repo.counts(org,value.sender_identity_id,utc_day(now))
        if not quota_available(org_count,sender_count):reasons.append('QUOTA_EXHAUSTED')
        return dict(mode=MODE,result='BLOCKED' if reasons else 'ALLOW_SANDBOX',reasons=reasons,organization_remaining=max(0,20-org_count),sender_remaining=max(0,20-sender_count),disabled=control is None or control['disabled'])

    def detail(self,principal,lead,message):
        self.authority(principal,P.LEAD_READ)
        return self._detail(principal.organization_id,lead,message)

    def _detail(self,org,lead,message):
        row=self.require_message(org,lead,message);attempt=self.repo.attempt(org,message)
        return dict(message=dict(row,snapshot=json.loads(row['snapshot'])),attempt=attempt,events=self.repo.events(org,attempt['id']) if attempt else [],history=self.repo.history(org,lead,message),eligibility=self.eligibility(org,lead,row))

    def list(self,principal,lead,limit=20,offset=0):
        self.authority(principal,P.LEAD_READ)
        if not 1<=limit<=100 or not 0<=offset<=100000000:reject('INVALID_PAGINATION',422)
        # Summaries intentionally omit recipient, subject and body.
        if self.repo.lead(principal.organization_id,lead) is None:reject('LEAD_NOT_FOUND',404)
        return [{k:r[k] for k in ['id','decision_id','status','version','snapshot_sha256','created_at']} for r in self.repo.list(principal.organization_id,lead,limit,offset)]

    def history(self,principal,lead,message,limit=100,offset=0):
        self.authority(principal,P.LEAD_READ)
        self.require_message(principal.organization_id,lead,message)
        if not 1<=limit<=100 or not 0<=offset<=100000000:reject('INVALID_PAGINATION',422)
        return self.repo.history(principal.organization_id,lead,message,limit,offset)

    def senders(self,principal):
        self.authority(principal,P.LEAD_READ)
        return self.repo.senders(principal.organization_id)

    def prepare(self,principal,lead,payload):
        payload=PrepareOutreach.model_validate(payload);org=principal.organization_id
        with command_audit_boundary(self.db) as operation,service_transaction(self.db):
            self.authority(principal,P.OUTREACH_PREPARE,operation);self.lock(org,lead);receipt=self.authority(principal,P.OUTREACH_PREPARE,operation)
            decision=DecisionLedgerRepository(self.db).get(org,lead,payload.decision_id)
            if decision is None:reject('DECISION_NOT_FOUND',404)
            if decision.recommended_action.value not in {'QUALIFY','PREPARE_OUTREACH','NURTURE'}:reject('OUTREACH_INELIGIBLE',422)
            sender=self.repo.sender(org,payload.sender_identity_id);current=self.repo.lead(org,lead)
            if not sender:reject('SENDER_NOT_FOUND',404)
            if not sender['synthetic']:reject('LIVE_DISABLED')
            if payload.source_action_id:
                action=self.repo.action(org,lead,payload.source_action_id)
                if not action or action['decision_id']!=str(payload.decision_id):reject('ACTION_NOT_FOUND',404)
            try:value=Snapshot(org,lead,str(payload.decision_id),str(payload.sender_identity_id),sender['version'],sender['address'],current['email'],payload.subject,payload.plain_text_body,source_action_id=str(payload.source_action_id) if payload.source_action_id else None,replaces_message_id=str(payload.replaces_message_id) if payload.replaces_message_id else None)
            except ValueError:reject('INVALID_SYNTHETIC_SNAPSHOT',422)
            previous=self.repo.preparation(org,payload.preparation_key)
            if previous:
                if previous['lead_id']!=lead or previous['snapshot_sha256']!=value.digest():reject('PREPARATION_KEY_CONFLICT')
                message=previous['id']
            else:
                if self.repo.active(org,lead,payload.decision_id,payload.sender_identity_id):reject('ACTIVE_OUTREACH_EXISTS')
                parent=self.repo.replacement(org,lead,payload.decision_id,payload.sender_identity_id)
                if parent and (str(payload.replaces_message_id)!=parent['id'] or self.repo.attempt(org,parent['id'])):reject('REPLACEMENT_LINK_REQUIRED')
                if payload.replaces_message_id and (not parent or parent['id']!=str(payload.replaces_message_id)):reject('REPLACEMENT_NOT_FOUND',404)
                message=str(uuid4());row=dict(id=message,organization_id=org,lead_id=lead,decision_id=str(payload.decision_id),source_action_id=str(payload.source_action_id) if payload.source_action_id else None,replaces_message_id=str(payload.replaces_message_id) if payload.replaces_message_id else None,sender_identity_id=str(payload.sender_identity_id),snapshot=json.dumps(asdict(value),sort_keys=True),snapshot_sha256=value.digest(),preparation_key=str(payload.preparation_key),prepared_by=int(principal.actor_id),created_at=self.now(),status='DRAFT',version=1,approved_at=None,approved_by=None)
                self.repo.append(M,row);self.audit(principal,P.OUTREACH_PREPARE,receipt,row,'DRAFT')
            result=self._detail(org,lead,message)
        return result

    def command(self,principal,lead,message,command,payload):
        if command=='authorize-send':return self.dispatch(principal,lead,message,payload)
        payload=OutreachCommand.model_validate(payload);org=principal.organization_id
        permission=P.OUTREACH_PREPARE if command=='submit-review' else P.OUTREACH_SEND if command=='reconcile' else P.OUTREACH_REVIEW
        with command_audit_boundary(self.db) as operation,service_transaction(self.db):
            self.authority(principal,permission,operation);self.lock(org,lead);receipt=self.authority(principal,permission,operation);row=self.require_message(org,lead,message)
            if row['version']!=payload.expected_version or row['snapshot_sha256']!=payload.snapshot_sha256:reject('OUTREACH_CONFLICT')
            if payload.idempotency_key:reject('UNEXPECTED_IDEMPOTENCY_KEY',422)
            if command=='reconcile':
                attempt=self.repo.attempt(org,message)
                if attempt is None or attempt['result'] not in {'SUBMITTING','SUBMISSION_UNKNOWN'}:reject('OUTREACH_CONFLICT')
                # Lookup cannot invent acceptance. Stale claims become explicit unknown.
                SandboxDeliveryAdapter().lookup_submission(attempt['id'])
                if attempt['result']=='SUBMITTING':self.repo.finalize(org,attempt['id'],'SUBMISSION_UNKNOWN',None)
                if row['status'] in {'SUBMITTING','SUBMISSION_UNKNOWN'}:self.repo.transition(row,'SUBMISSION_UNKNOWN')
                self.audit(principal,permission,receipt,self.require_message(org,lead,message),'RECONCILED',attempt['id'])
            else:
                states={'submit-review':('DRAFT','READY_FOR_REVIEW'),'approve':('READY_FOR_REVIEW','APPROVED'),'reject':('READY_FOR_REVIEW','REJECTED')}
                if command=='cancel':
                    if row['status'] not in {'DRAFT','READY_FOR_REVIEW','APPROVED'}:reject('OUTREACH_CONFLICT')
                    before,after=row['status'],'CANCELLED'
                elif command in states:before,after=states[command]
                else:reject('INVALID_COMMAND',422)
                if row['status']!=before:reject('OUTREACH_CONFLICT')
                extra={}
                if command=='approve':
                    if row['prepared_by']==principal.actor_id:reject('SELF_REVIEW_DENIED',403)
                    extra=dict(approved_at=self.now(),approved_by=int(principal.actor_id))
                if not self.repo.transition(row,after,**extra):reject('OUTREACH_CONFLICT')
                self.audit(principal,permission,receipt,self.require_message(org,lead,message),after)
            result=self._detail(org,lead,message)
        return result

    def dispatch(self,principal,lead,message,payload):
        payload=OutreachCommand.model_validate(payload);org=principal.organization_id
        if not payload.idempotency_key:reject('IDEMPOTENCY_KEY_REQUIRED',422)
        with command_audit_boundary(self.db) as operation,service_transaction(self.db):
            self.authority(principal,P.OUTREACH_SEND,operation)
            control=self.lock(org,lead)
            receipt=self.authority(principal,P.OUTREACH_SEND,operation)
            row=self.require_message(org,lead,message)
            if row['snapshot_sha256']!=payload.snapshot_sha256:reject('OUTREACH_CONFLICT')
            old=self.repo.attempt(org,message)
            if old:
                if old['idempotency_key']!=str(payload.idempotency_key):reject('OUTREACH_CONFLICT')
                return self._detail(org,lead,message)
            if self.repo.attempt_key(org,payload.idempotency_key):reject('IDEMPOTENCY_KEY_CONFLICT')
            if row['version']!=payload.expected_version or row['status']!='APPROVED':reject('OUTREACH_CONFLICT')
            if not approval_current(row['approved_at'],self.now()):reject('APPROVAL_EXPIRED')
            eligible=self.eligibility(org,lead,row)
            if eligible['result']!='ALLOW_SANDBOX':reject(eligible['reasons'][0],429 if 'QUOTA_EXHAUSTED' in eligible['reasons'] else 409)
            value=Snapshot(**json.loads(row['snapshot']));key=address_key(org,value.recipient);guard=self.repo.guard(org,key);now=self.now()
            if guard['last_claim_at'] and now-guard['last_claim_at']<timedelta(days=30):reject('RECIPIENT_CONTACT_LIMIT')
            if self.repo.inflight(org):reject('ORGANIZATION_INFLIGHT')
            if not self.repo.reserve(org,value.sender_identity_id,utc_day(now)):reject('QUOTA_EXHAUSTED',429)
            attempt=str(uuid4());self.repo.append(A,dict(id=attempt,organization_id=org,lead_id=lead,message_id=message,idempotency_key=str(payload.idempotency_key),authorized_by=int(principal.actor_id),started_at=now,result='SUBMITTING',provider_reference=None))
            self.repo.mark_guard(org,key,now)
            if not self.repo.transition(row,'SEND_AUTHORIZED'):reject('OUTREACH_CONFLICT')
            row=self.require_message(org,lead,message);self.audit(principal,P.OUTREACH_SEND,receipt,row,'SEND_AUTHORIZED',attempt)
            if not self.repo.transition(row,'SUBMITTING'):reject('OUTREACH_CONFLICT')
            self.audit(principal,P.OUTREACH_SEND,receipt,self.require_message(org,lead,message),'SUBMITTING',attempt);epoch=control['epoch']
        # No transaction is held during adapter execution. Recheck safety and live authority.
        with service_transaction(self.db):
            current_control=self.lock(org,lead)
            receipt=self.authority(principal,P.OUTREACH_SEND)
            safe=(current_control['epoch']==epoch and not current_control['disabled'] and not self.repo.suppressed(org,key) and timedelta(0)<=self.now()-now<=timedelta(seconds=60))
        if safe:
            try:
                result=SandboxDeliveryAdapter().submit_one(value,attempt)
                if type(result) is not SubmissionEvidence:raise ValueError('Malformed local receipt')
                result.__post_init__()
                if result.snapshot_sha256!=value.digest() or (result.kind=='ACCEPTED' and result.reference!='sandbox:'+attempt):raise ValueError('Receipt binding mismatch')
            except (TimeoutError,ValueError,TypeError,AttributeError):
                result=SubmissionEvidence('UNKNOWN',None,None,'SIMULATED_UNCERTAINTY',value.digest())
        else:result=None
        with service_transaction(self.db):
            self.lock(org,lead);row=self.require_message(org,lead,message)
            state=('FAILED_NO_ACCEPTANCE' if result is None or result.kind=='DEFINITELY_NOT_ACCEPTED' else 'SUBMITTED' if result.kind=='ACCEPTED' else 'SUBMISSION_UNKNOWN')
            self.repo.finalize(org,attempt,state,result.reference if result else None)
            if not self.repo.transition(row,state):reject('OUTREACH_CONFLICT')
            self.repo.append(V,dict(id=str(uuid4()),organization_id=org,attempt_id=attempt,occurred_at=self.now(),kind=state,simulation=True))
            self.audit(principal,P.OUTREACH_SEND,receipt,self.require_message(org,lead,message),state,attempt)
            if result and result.event:
                self.repo.append(V,dict(id=str(uuid4()),organization_id=org,attempt_id=attempt,occurred_at=self.now(),kind=result.event,simulation=True))
                if result.event in {'BOUNCED','COMPLAINED'}:
                    self.repo.suppress(org,key,dict(id=str(uuid4()),organization_id=org,address_key=key,reason='HARD_BOUNCE' if result.event=='BOUNCED' else 'COMPLAINT',occurred_at=self.now(),actor_id=int(principal.actor_id)))
                row=self.require_message(org,lead,message)
                self.repo.transition(row,row['status'])
                self.audit(principal,P.OUTREACH_SEND,receipt,self.require_message(org,lead,message),result.event,attempt)
            output=self._detail(org,lead,message)
        return output

    def suppress(self,principal,lead,recipient,reason):
        org=principal.organization_id;key=address_key(org,recipient)
        if reason=='ORGANIZATION':key='*'
        with command_audit_boundary(self.db) as operation,service_transaction(self.db):
            self.authority(principal,P.OUTREACH_CONTROL,operation);self.lock(org,lead);receipt=self.authority(principal,P.OUTREACH_CONTROL,operation)
            self.repo.suppress(org,key,dict(id=str(uuid4()),organization_id=org,address_key=key,reason=reason,occurred_at=self.now(),actor_id=int(principal.actor_id)))
            self.audit(principal,P.OUTREACH_CONTROL,receipt,dict(id=str(uuid4()),lead_id=lead,version=1),'SUPPRESSED')
        return dict(simulation=True,status='SUPPRESSED')

    def control(self,principal,lead,disabled):
        if type(disabled) is not bool:reject('INVALID_CONTROL',422)
        org=principal.organization_id
        with command_audit_boundary(self.db) as operation,service_transaction(self.db):
            self.authority(principal,P.OUTREACH_CONTROL,operation);self.lock(org,lead);receipt=self.authority(principal,P.OUTREACH_CONTROL,operation);self.repo.disable(org,disabled)
            self.audit(principal,P.OUTREACH_CONTROL,receipt,dict(id=str(uuid4()),lead_id=lead,version=1),'DISABLED' if disabled else 'ENABLED')
        return dict(mode=MODE,disabled=disabled)


    def record_fixture_event(self,principal,lead,message,event):
        """Trusted test seam only. No route accepts raw envelopes or scenarios."""
        from backend.integrations.outreach.events import VerifiedSandboxEvent
        if type(event) is not VerifiedSandboxEvent:reject('UNVERIFIED_FIXTURE',422)
        event.validate();org=principal.organization_id
        if event.organization_id!=org:reject('OUTREACH_NOT_FOUND',404)
        with command_audit_boundary(self.db) as operation,service_transaction(self.db):
            self.authority(principal,P.OUTREACH_SEND,operation);self.lock(org,lead);receipt=self.authority(principal,P.OUTREACH_SEND,operation);row=self.require_message(org,lead,message);attempt=self.repo.attempt(org,message)
            if not attempt or attempt['id']!=event.attempt_id:reject('ATTEMPT_NOT_FOUND',404)
            previous=self.repo.row(V,V.c.organization_id==org,V.c.id==event.event_id)
            if previous:
                if previous['payload_digest']==event.digest:return self._detail(org,lead,message)
                self.repo.append(V,dict(id=str(uuid4()),organization_id=org,attempt_id=attempt['id'],occurred_at=self.now(),kind='EVIDENCE_CONFLICT',simulation=True,payload_digest=event.digest,source_event_id=event.event_id))
                value=Snapshot(**json.loads(row['snapshot']));key=address_key(org,value.recipient)
                self.repo.suppress(org,key,dict(id=str(uuid4()),organization_id=org,address_key=key,reason='ADMIN',occurred_at=self.now(),actor_id=int(principal.actor_id)))
                self.repo.transition(row,row['status']);row=self.require_message(org,lead,message)
                self.audit(principal,P.OUTREACH_SEND,receipt,row,'RECONCILED',attempt['id'])
            else:
                self.repo.append(V,dict(id=event.event_id,organization_id=org,attempt_id=attempt['id'],occurred_at=datetime.fromtimestamp(event.timestamp,timezone.utc),kind=event.kind,simulation=True,payload_digest=event.digest,source_event_id=event.event_id))
                if attempt['result'] in {'SUBMITTING','SUBMISSION_UNKNOWN'}:
                    self.repo.finalize(org,attempt['id'],'SUBMITTED','sandbox:'+attempt['id'])
                    self.repo.transition(row,'SUBMITTED');row=self.require_message(org,lead,message)
                if event.kind in {'BOUNCED','COMPLAINED'}:
                    value=Snapshot(**json.loads(row['snapshot']));key=address_key(org,value.recipient)
                    self.repo.suppress(org,key,dict(id=str(uuid4()),organization_id=org,address_key=key,reason='HARD_BOUNCE' if event.kind=='BOUNCED' else 'COMPLAINT',occurred_at=self.now(),actor_id=int(principal.actor_id)))
                self.repo.transition(row,row['status']);row=self.require_message(org,lead,message)
                self.audit(principal,P.OUTREACH_SEND,receipt,row,event.kind,attempt['id'])
            result=self._detail(org,lead,message)
        return result
