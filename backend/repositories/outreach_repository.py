"""Scoped SQL only. Services own authorization and E02 settlement."""
import hashlib
import hmac
from sqlalchemy import select, insert, update, func
from backend.models.outreach import (SenderIdentity as S,OutreachControl as C,RecipientGuard as G,
    OutreachEligibilityEvidence as E,OutreachSuppression as X,OutreachQuotaBucket as Q,
    OutboundMessage as M,DeliveryAttempt as A,ProviderDeliveryEvent as V)
from backend.models.audit_event import AuditEvent
from backend.models.lead import Lead
from backend.models.follow_up_action import FollowUpAction


def address_key(org, address):
    # Synthetic fixture key only: real mailboxes never enter the sandbox.
    from backend.integrations.outreach.base import synthetic_mailbox
    synthetic_mailbox(address)
    return hmac.new(b'outreach-synthetic-fixture-v1',f'{org}:{address.lower()}'.encode(),hashlib.sha256).hexdigest()


class OutreachRepository:
    def __init__(self,db):self.db=db

    def row(self,table,*where,lock=False):
        query=select(table).where(*where)
        if lock:query=query.with_for_update()
        value=self.db.execute(query).mappings().one_or_none()
        return dict(value) if value else None

    def control(self,org,lock=False):return self.row(C,C.c.organization_id==org,lock=lock)
    def lead(self,org,lead):return self.row(Lead.__table__,Lead.organization_id==org,Lead.id==lead)
    def sender(self,org,sender):return self.row(S,S.c.organization_id==org,S.c.id==str(sender))
    def action(self,org,lead,action):return self.row(FollowUpAction.__table__,FollowUpAction.organization_id==org,FollowUpAction.lead_id==lead,FollowUpAction.id==str(action))
    def get(self,org,lead,message):return self.row(M,M.c.organization_id==org,M.c.lead_id==lead,M.c.id==str(message))
    def preparation(self,org,key):return self.row(M,M.c.organization_id==org,M.c.preparation_key==str(key))
    def active(self,org,lead,decision,sender):return self.row(M,M.c.organization_id==org,M.c.lead_id==lead,M.c.decision_id==str(decision),M.c.sender_identity_id==str(sender),M.c.status.not_in(['REJECTED','CANCELLED']))
    def replacement(self,org,lead,decision,sender):
        rows=self.db.execute(select(M).where(M.c.organization_id==org,M.c.lead_id==lead,M.c.decision_id==str(decision),M.c.sender_identity_id==str(sender),M.c.status.in_(['REJECTED','CANCELLED'])).order_by(M.c.created_at.desc(),M.c.id.desc()).limit(1)).mappings().first()
        return dict(rows) if rows else None

    def attempt(self,org,message):return self.row(A,A.c.organization_id==org,A.c.message_id==str(message))

    def attempt_key(self,org,key):return self.row(A,A.c.organization_id==org,A.c.idempotency_key==str(key))

    def append(self,table,values):self.db.execute(insert(table).values(**values))

    def transition(self,message,status,**extra):
        result=self.db.execute(update(M).where(M.c.organization_id==message['organization_id'],M.c.lead_id==message['lead_id'],M.c.id==message['id'],M.c.version==message['version'],M.c.status==message['status']).values(status=status,version=message['version']+1,**extra))
        return result.rowcount==1

    def list(self,org,lead,limit,offset):
        return [dict(r) for r in self.db.execute(select(M).where(M.c.organization_id==org,M.c.lead_id==lead).order_by(M.c.created_at.desc(),M.c.id.desc()).limit(limit).offset(offset)).mappings()]

    def senders(self,org):return [dict(r) for r in self.db.execute(select(S).where(S.c.organization_id==org,S.c.ready==True,S.c.synthetic==True).order_by(S.c.id).limit(10)).mappings()]
    def evidence(self,org,lead,key,now):
        rows=list(self.db.execute(select(E).where(E.c.organization_id==org,E.c.lead_id==lead,E.c.address_key==key).order_by(E.c.occurred_at.desc(),E.c.id).limit(100)).mappings())
        if not rows:return None
        newest=rows[0]['occurred_at'];facts=[r for r in rows if r['occurred_at']==newest]
        if newest>now or any(not r['consent'] or not r['synthetic'] or r['expires_at']<=now or r['jurisdiction'] not in {'US','CA'} or not r['provenance'] for r in facts):return None
        return dict(facts[0])
    def suppressed(self,org,key):return self.db.scalar(select(X.c.id).where(X.c.organization_id==org,X.c.address_key.in_([key,'*'])).limit(1)) is not None

    def guard(self,org,key):
        value=self.row(G,G.c.organization_id==org,G.c.address_key==key,lock=True)
        if value is None:
            self.append(G,dict(organization_id=org,address_key=key,epoch=1,last_claim_at=None))
            value=self.row(G,G.c.organization_id==org,G.c.address_key==key,lock=True)
        return value

    def counts(self,org,sender,day):
        org_count=self.db.scalar(select(func.coalesce(func.sum(Q.c.used),0)).where(Q.c.organization_id==org,Q.c.utc_day==day))
        bucket=self.row(Q,Q.c.organization_id==org,Q.c.sender_identity_id==sender,Q.c.utc_day==day)
        return int(org_count), bucket['used'] if bucket else 0

    def reserve(self,org,sender,day):
        bucket=self.row(Q,Q.c.organization_id==org,Q.c.sender_identity_id==sender,Q.c.utc_day==day)
        if bucket is None:self.append(Q,dict(organization_id=org,sender_identity_id=sender,utc_day=day,used=0))
        return self.db.execute(update(Q).where(Q.c.organization_id==org,Q.c.sender_identity_id==sender,Q.c.utc_day==day,Q.c.used<20).values(used=Q.c.used+1)).rowcount==1

    def inflight(self,org):return self.db.scalar(select(A.c.id).where(A.c.organization_id==org,A.c.result=='SUBMITTING').limit(1)) is not None
    def mark_guard(self,org,key,now):self.db.execute(update(G).where(G.c.organization_id==org,G.c.address_key==key).values(last_claim_at=now))
    def suppress(self,org,key,values):
        self.guard(org,key)
        self.append(X,values)
        self.db.execute(update(G).where(G.c.organization_id==org,G.c.address_key==key).values(epoch=G.c.epoch+1))
        self.db.execute(update(C).where(C.c.organization_id==org).values(epoch=C.c.epoch+1))

    def disable(self,org,disabled):self.db.execute(update(C).where(C.c.organization_id==org).values(disabled=disabled,epoch=C.c.epoch+1))
    def finalize(self,org,attempt,result,reference):self.db.execute(update(A).where(A.c.organization_id==org,A.c.id==attempt,A.c.result.in_(['SUBMITTING','SUBMISSION_UNKNOWN'])).values(result=result,provider_reference=reference))

    def history(self,org,lead,message,limit=100,offset=0):
        rows=self.db.execute(select(AuditEvent.event_id,AuditEvent.actor_id,AuditEvent.authority_role,AuditEvent.occurred_at,AuditEvent.details).where(AuditEvent.organization_id==org,AuditEvent.target_type=='lead',AuditEvent.target_id==str(lead),AuditEvent.action.in_(['lead.outreach.prepare','lead.outreach.review','lead.outreach.send','lead.outreach.control']),AuditEvent.details['action_id'].as_string()==str(message)).order_by(AuditEvent.details['revision'].as_integer(),AuditEvent.occurred_at,AuditEvent.event_id).limit(limit).offset(offset)).mappings()
        return [dict(r) for r in rows]

    def events(self,org,attempt):return [dict(r) for r in self.db.execute(select(V).where(V.c.organization_id==org,V.c.attempt_id==attempt).order_by(V.c.occurred_at,V.c.id).limit(100)).mappings()]
