"""Migrated disposable storage and real membership checks for local outreach."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
from uuid import uuid4
import json
import pytest
from sqlalchemy import insert,select,update,text,func
from sqlalchemy.exc import IntegrityError,DBAPIError
from sqlalchemy.orm import Session
from backend.models import User,OrganizationMembership,Organization,Lead,DecisionLedger
from backend.models.outreach import (SenderIdentity as S,OutreachControl as C,OutreachEligibilityEvidence as E,
    OutboundMessage as M,DeliveryAttempt as A,OutreachQuotaBucket as Q,ProviderDeliveryEvent as V)
from backend.schemas.execution_principal import ExecutionPrincipal
from backend.core.exceptions import LeadForgeException
from backend.repositories.outreach_repository import address_key
from tests.test_follow_up_actions import ledger_database,ledger_engine,setup
from tests.test_lead_lifecycle_audit import transaction


@pytest.fixture(autouse=True)
def outreach_service_ready(ledger_engine):
    # Keep PostgreSQL collection free of settings/session initialization. Its
    # guarded fixture must select the disposable database before services load.
    global OutreachService
    from backend.services.outreach_service import OutreachService


def seed(engine,role='member',recommendation='QUALIFY'):
    case,decision=setup(engine,recommendation=recommendation,role=role);org=case['ids']['org'];lead=case['ids']['lead'];sender=str(uuid4())
    with Session(engine) as db,transaction(db):
        reviewer=User(email=uuid4().hex+'@example.invalid',password_hash='unused-synthetic-hash')
        db.add(reviewer);db.flush();reviewer_id=reviewer.id
        db.add(OrganizationMembership(organization_id=org,user_id=reviewer_id,role='admin'))
        db.execute(insert(C).values(organization_id=org,disabled=False,epoch=1))
        db.execute(insert(S).values(id=sender,organization_id=org,address='sender@example.invalid',version=1,ready=True,synthetic=True))
        address=db.scalar(select(Lead.email).where(Lead.id==lead,Lead.organization_id==org))
        db.execute(insert(E).values(id=str(uuid4()),organization_id=org,lead_id=lead,address_key=address_key(org,address),synthetic=True,provenance='fixture',jurisdiction='US',consent=True,expires_at=datetime.now(timezone.utc)+timedelta(days=2),occurred_at=datetime.now(timezone.utc)))
    case.update(decision=decision,sender=sender,reviewer=ExecutionPrincipal.for_user(reviewer_id,org),recipient=address)
    return case


def prepare(db,c,**extra):
    payload=dict(decision_id=c['decision'],sender_identity_id=c['sender'],subject='Synthetic subject',plain_text_body='Synthetic plain text only',preparation_key=str(uuid4()));payload.update(extra)
    return OutreachService(db).prepare(c['principal'],c['ids']['lead'],payload)


def command(db,c,value,name,principal=None,**extra):
    m=value['message'];payload=dict(expected_version=m['version'],snapshot_sha256=m['snapshot_sha256']);payload.update(extra)
    return OutreachService(db).command(principal or c['reviewer'],c['ids']['lead'],m['id'],name,payload)


def approved(db,c):
    a=prepare(db,c);a=command(db,c,a,'submit-review',c['principal']);return command(db,c,a,'approve')


def dispatch(db,c,a,key=None):return command(db,c,a,'authorize-send',idempotency_key=key or str(uuid4()))


@pytest.mark.parametrize('recommendation',['QUALIFY','PREPARE_OUTREACH','NURTURE'])
def test_workflow_and_idempotent_restart(ledger_engine,recommendation):
    c=seed(ledger_engine,recommendation=recommendation)
    with Session(ledger_engine) as db:
        a=approved(db,c);key=str(uuid4());done=dispatch(db,c,a,key)
        assert done['message']['status']=='SUBMITTED' and done['attempt']['result']=='SUBMITTED'
        assert [e['details']['transition'] for e in done['history']]==['DRAFT','READY_FOR_REVIEW','APPROVED','SEND_AUTHORIZED','SUBMITTING','SUBMITTED']
        assert all(e['simulation'] is True for e in done['events'])
    with Session(ledger_engine) as db:
        replay=dispatch(db,c,a,key)
        assert replay['attempt']['id']==done['attempt']['id']
        assert replay['eligibility']['organization_remaining']==19
        with pytest.raises(LeadForgeException):dispatch(db,c,a)


@pytest.mark.parametrize('operation',['approve','reject','authorize-send'])
def test_member_denied_live(ledger_engine,operation):
    c=seed(ledger_engine)
    with Session(ledger_engine) as db:
        a=prepare(db,c)
        with pytest.raises(LeadForgeException) as error:command(db,c,a,operation,c['principal'],**({'idempotency_key':str(uuid4())} if operation=='authorize-send' else {}))
        assert error.value.status_code==403


def test_self_review_and_expired_approval(ledger_engine,monkeypatch):
    c=seed(ledger_engine,role='admin')
    with Session(ledger_engine) as db:
        a=prepare(db,c);a=command(db,c,a,'submit-review',c['principal'])
        with pytest.raises(LeadForgeException) as e:command(db,c,a,'approve',c['principal'])
        assert e.value.status_code==403
        a=command(db,c,a,'approve')
        monkeypatch.setattr(OutreachService,'now',lambda self:a['message']['approved_at']+timedelta(hours=24))
        with pytest.raises(LeadForgeException) as e:dispatch(db,c,a)
        assert e.value.error_code=='APPROVAL_EXPIRED'


@pytest.mark.parametrize('reason',['OPT_OUT','COMPLAINT','HARD_BOUNCE','INVALID','ADMIN','ORGANIZATION'])
def test_suppression_after_approval(ledger_engine,reason):
    c=seed(ledger_engine)
    with Session(ledger_engine) as db:
        a=approved(db,c);OutreachService(db).suppress(c['reviewer'],c['ids']['lead'],c['recipient'],reason)
        with pytest.raises(LeadForgeException):dispatch(db,c,a)
        assert OutreachService(db).detail(c['reviewer'],c['ids']['lead'],a['message']['id'])['attempt'] is None


@pytest.mark.parametrize('revocation',['membership','role','user','organization'])
def test_disable_revocation_and_foreign(ledger_engine,revocation):
    c=seed(ledger_engine);foreign=seed(ledger_engine)
    with Session(ledger_engine) as db:
        a=approved(db,c);svc=OutreachService(db)
        with pytest.raises(LeadForgeException) as e:svc.detail(foreign['reviewer'],foreign['ids']['lead'],a['message']['id'])
        assert e.value.status_code==404
        svc.control(c['reviewer'],c['ids']['lead'],True)
        with pytest.raises(LeadForgeException):dispatch(db,c,a)
        svc.control(c['reviewer'],c['ids']['lead'],False)
        with transaction(db):
            if revocation=='membership':db.execute(update(OrganizationMembership).where(OrganizationMembership.organization_id==c['ids']['org'],OrganizationMembership.user_id==c['reviewer'].actor_id).values(is_active=False))
            elif revocation=='role':db.execute(update(OrganizationMembership).where(OrganizationMembership.organization_id==c['ids']['org'],OrganizationMembership.user_id==c['reviewer'].actor_id).values(role='member'))
            elif revocation=='user':db.execute(update(User).where(User.id==c['reviewer'].actor_id).values(is_active=False))
            else:db.execute(update(Organization).where(Organization.id==c['ids']['org']).values(is_active=False))
        with pytest.raises(LeadForgeException) as e:dispatch(db,c,a)
        assert e.value.status_code==403


def test_unknown_no_retry_and_store_fault(ledger_engine,monkeypatch):
    from backend.integrations.outreach.sandbox import SandboxDeliveryAdapter
    from backend.integrations.outreach.base import Scenario
    original=SandboxDeliveryAdapter.submit_one
    calls=[]
    def unknown(self,snapshot,attempt):
        calls.append(attempt);return original(self,snapshot,attempt,scenario=Scenario.ACCEPTED_RESPONSE_LOST)
    monkeypatch.setattr(SandboxDeliveryAdapter,'submit_one',unknown)
    c=seed(ledger_engine)
    with Session(ledger_engine) as db:
        a=approved(db,c);key=str(uuid4());done=dispatch(db,c,a,key)
        assert done['attempt']['result']=='SUBMISSION_UNKNOWN'
        dispatch(db,c,a,key)
        reconciled=command(db,c,done,'reconcile')
        assert reconciled['attempt']['result']=='SUBMISSION_UNKNOWN' and len(calls)==1
        with pytest.raises(LeadForgeException):prepare(db,c)


def test_concurrent_single_attempt(ledger_engine,monkeypatch):
    from threading import Barrier
    from backend.integrations.outreach.sandbox import SandboxDeliveryAdapter
    barrier=Barrier(2);calls=[];original=SandboxDeliveryAdapter.submit_one
    def counted(self,*args):
        calls.append(1)
        return original(self,*args)
    monkeypatch.setattr(SandboxDeliveryAdapter,'submit_one',counted)
    c=seed(ledger_engine)
    with Session(ledger_engine) as db:a=approved(db,c)
    key=str(uuid4())
    def send():
        with Session(ledger_engine) as db:
            barrier.wait(timeout=10)
            return dispatch(db,c,a,key)['attempt']['id']
    with ThreadPoolExecutor(max_workers=2) as pool:ids=list(pool.map(lambda _:send(),range(2)))
    assert len(set(ids))==1
    assert len(calls)==1
    with Session(ledger_engine) as db:assert db.scalar(select(func.count()).select_from(A).where(A.c.organization_id==c['ids']['org']))==1


def test_payload_immutable_at_database(ledger_engine):
    c=seed(ledger_engine)
    with Session(ledger_engine) as db:a=prepare(db,c)
    with Session(ledger_engine) as db,pytest.raises(DBAPIError):
        with transaction(db):db.execute(update(M).where(M.c.id==a['message']['id']).values(snapshot='changed'))


@pytest.mark.parametrize('field',['lead_id','decision_id','sender_identity_id','source_action_id'])
def test_composite_foreign_tenant_references_rejected_by_storage(ledger_engine,field):
    c=seed(ledger_engine);foreign=seed(ledger_engine)
    from tests.test_follow_up_actions import prepared
    with Session(ledger_engine) as db:
        a=prepare(db,c)
        foreign_action=prepared(db,foreign,foreign['decision'])
        values=dict(db.execute(select(M).where(M.c.id==a['message']['id'])).mappings().one())
        values.update(id=str(uuid4()),preparation_key=str(uuid4()),status='REJECTED')
        values[field]={'lead_id':foreign['ids']['lead'],'decision_id':foreign['decision'],
                       'sender_identity_id':foreign['sender'],'source_action_id':str(foreign_action.action.id)}[field]
    with Session(ledger_engine) as db,pytest.raises(IntegrityError) as blocked:
        with transaction(db):db.execute(insert(M).values(**values))
    original=blocked.value.orig
    assert (getattr(original,'sqlstate',None)=='23503'
            or 'FOREIGN KEY' in str(original).upper())


def another_recipient(engine,c):
    result=dict(c);result['ids']=dict(c['ids']);result['recipient']=uuid4().hex+'@example.invalid'
    with Session(engine) as db,transaction(db):
        lead=Lead(organization_id=c['ids']['org'],company='Synthetic quota fixture',email=result['recipient'],source='test',status='New')
        db.add(lead);db.flush();result['ids']['lead']=lead.id
        source=dict(db.execute(select(DecisionLedger.__table__).where(DecisionLedger.organization_id==c['ids']['org'],DecisionLedger.id==c['decision'])).mappings().one())
        source.update(id=str(uuid4()),lead_id=lead.id);db.execute(insert(DecisionLedger.__table__).values(**source));result['decision']=source['id']
        db.execute(insert(E).values(id=str(uuid4()),organization_id=c['ids']['org'],lead_id=lead.id,address_key=address_key(c['ids']['org'],result['recipient']),synthetic=True,provenance='fixture',jurisdiction='US',consent=True,occurred_at=datetime.now(timezone.utc),expires_at=datetime.now(timezone.utc)+timedelta(days=2)))
    return result


def test_twentieth_and_twentyfirst_quota(ledger_engine):
    c=seed(ledger_engine);sender=c['sender'];org=c['ids']['org']
    for index in range(20):
        target=c if index==0 else another_recipient(ledger_engine,c)
        with Session(ledger_engine) as db:
            done=dispatch(db,target,approved(db,target))
            assert done['attempt']['result']=='SUBMITTED'
            assert done['eligibility']['organization_remaining']==19-index
    target=another_recipient(ledger_engine,c)
    with Session(ledger_engine) as db:
        a=approved(db,target)
        with pytest.raises(LeadForgeException) as error:dispatch(db,target,a)
        assert error.value.status_code==429
        assert db.scalar(select(Q.c.used).where(Q.c.organization_id==org,Q.c.sender_identity_id==sender))==20


def test_concurrent_last_quota_slot(ledger_engine):
    from threading import Barrier
    barrier=Barrier(2)
    c=seed(ledger_engine);other=another_recipient(ledger_engine,c)
    with Session(ledger_engine) as db:
        a=approved(db,c);b=approved(db,other)
        with transaction(db):db.execute(insert(Q).values(organization_id=c['ids']['org'],sender_identity_id=c['sender'],utc_day=datetime.now(timezone.utc).date().isoformat(),used=19))
    def send(pair):
        target,value=pair
        with Session(ledger_engine) as db:
            barrier.wait(timeout=10)
            try:return dispatch(db,target,value)['attempt']['result']
            except LeadForgeException as error:return error.status_code
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(send,[(c,a),(other,b)]))
    assert sorted(map(str,results))==['429','SUBMITTED']


def test_utc_rollover_and_rollback_reservation(ledger_engine,monkeypatch):
    from backend.services.outreach_service import utc_day
    c=seed(ledger_engine);tomorrow=datetime.now(timezone.utc)+timedelta(days=1)
    with Session(ledger_engine) as db:
        with transaction(db):db.execute(insert(Q).values(organization_id=c['ids']['org'],sender_identity_id=c['sender'],utc_day=utc_day(tomorrow-timedelta(days=1)),used=20))
        monkeypatch.setattr(OutreachService,'now',lambda self:tomorrow)
        a=approved(db,c)
        from backend.repositories.outreach_repository import OutreachRepository
        original=OutreachRepository.reserve
        def fail(self,*args):
            original(self,*args);raise RuntimeError('Synthetic post-reservation fault')
        monkeypatch.setattr(OutreachRepository,'reserve',fail)
        with pytest.raises(RuntimeError):dispatch(db,c,a)
        assert db.scalar(select(func.count()).select_from(Q).where(Q.c.organization_id==c['ids']['org'],Q.c.utc_day==utc_day(tomorrow)))==0
        monkeypatch.setattr(OutreachRepository,'reserve',original)
        done=dispatch(db,c,a)
        assert done['attempt']['result']=='SUBMITTED'


@pytest.mark.parametrize('recommendation',['RESEARCH_MORE','HUMAN_REVIEW','DEPRIORITIZE'])
def test_reject_ineligible_recommendations(ledger_engine,recommendation):
    c=seed(ledger_engine,recommendation=recommendation)
    with Session(ledger_engine) as db,pytest.raises(LeadForgeException) as error:prepare(db,c)
    assert error.value.status_code==422


def test_audit_failure_rolls_back_attempt_and_quota(ledger_engine,monkeypatch):
    c=seed(ledger_engine)
    with Session(ledger_engine) as db:
        a=approved(db,c);original=OutreachService.audit
        def fail(self,principal,permission,receipt,message,transition,result=None):
            if transition=='SUBMITTING':raise RuntimeError('Synthetic claim audit failure')
            return original(self,principal,permission,receipt,message,transition,result)
        monkeypatch.setattr(OutreachService,'audit',fail)
        with pytest.raises(RuntimeError):dispatch(db,c,a)
        assert db.scalar(select(func.count()).select_from(A).where(A.c.organization_id==c['ids']['org']))==0
        assert db.scalar(select(func.count()).select_from(Q).where(Q.c.organization_id==c['ids']['org']))==0


def test_missing_evidence_stale_payload_and_foreign_sender(ledger_engine):
    c=seed(ledger_engine);foreign=seed(ledger_engine)
    with Session(ledger_engine) as db:
        with pytest.raises(LeadForgeException) as e:prepare(db,c,sender_identity_id=foreign['sender'])
        assert e.value.status_code==404
        a=approved(db,c)
        with pytest.raises(LeadForgeException):command(db,c,a,'authorize-send',snapshot_sha256='0'*64,idempotency_key=str(uuid4()))
        with transaction(db):db.execute(insert(E).values(id=str(uuid4()),organization_id=c['ids']['org'],lead_id=c['ids']['lead'],address_key=address_key(c['ids']['org'],c['recipient']),synthetic=True,provenance='withdrawal-fixture',jurisdiction='US',consent=False,occurred_at=datetime.now(timezone.utc),expires_at=datetime.now(timezone.utc)+timedelta(days=1)))
        with pytest.raises(LeadForgeException):dispatch(db,c,a)



def fixture_event(c,done,kind,event_id=None):
    import hashlib,hmac
    from backend.integrations.outreach.events import verify_fixture
    now=int(datetime.now(timezone.utc).timestamp());key=b'synthetic-fixture-signing-key-only'
    raw=json.dumps(dict(provider='local-sandbox-v1',simulation=True,organization_id=c['ids']['org'],attempt_id=done['attempt']['id'],event_id=event_id or str(uuid4()),kind=kind,timestamp=now),sort_keys=True).encode()
    return verify_fixture(raw,hmac.new(key,raw,hashlib.sha256).hexdigest(),key=key,now=now)


def test_verified_events_dedupe_conflict_and_adverse_order(ledger_engine):
    c=seed(ledger_engine)
    with Session(ledger_engine) as db:
        done=dispatch(db,c,approved(db,c));svc=OutreachService(db);eid=str(uuid4())
        delivered=fixture_event(c,done,'DELIVERED',eid)
        first=svc.record_fixture_event(c['reviewer'],c['ids']['lead'],done['message']['id'],delivered)
        second=svc.record_fixture_event(c['reviewer'],c['ids']['lead'],done['message']['id'],delivered)
        assert len(first['events'])==len(second['events'])==2
        complaint=fixture_event(c,done,'COMPLAINED')
        adverse=svc.record_fixture_event(c['reviewer'],c['ids']['lead'],done['message']['id'],complaint)
        late=svc.record_fixture_event(c['reviewer'],c['ids']['lead'],done['message']['id'],fixture_event(c,done,'SUBMITTED'))
        assert 'SUPPRESSED' in late['eligibility']['reasons']
        assert {'DELIVERED','COMPLAINED','SUBMITTED'} <= {e['kind'] for e in late['events']}
        conflict=svc.record_fixture_event(c['reviewer'],c['ids']['lead'],done['message']['id'],fixture_event(c,done,'BOUNCED',eid))
        assert 'EVIDENCE_CONFLICT' in {e['kind'] for e in conflict['events']}
        assert 'SUPPRESSED' in conflict['eligibility']['reasons']


def test_result_store_failure_never_redispatches(ledger_engine,monkeypatch):
    from backend.repositories.outreach_repository import OutreachRepository
    from backend.integrations.outreach.sandbox import SandboxDeliveryAdapter
    calls=[];submit=SandboxDeliveryAdapter.submit_one;finalize=OutreachRepository.finalize
    def track(self,snapshot,attempt):calls.append(attempt);return submit(self,snapshot,attempt)
    def fail(*args):raise RuntimeError('Synthetic durable result-store failure')
    monkeypatch.setattr(SandboxDeliveryAdapter,'submit_one',track)
    c=seed(ledger_engine)
    with Session(ledger_engine) as db:
        a=approved(db,c);key=str(uuid4());monkeypatch.setattr(OutreachRepository,'finalize',fail)
        with pytest.raises(RuntimeError):dispatch(db,c,a,key)
    monkeypatch.setattr(OutreachRepository,'finalize',finalize)
    with Session(ledger_engine) as db:
        replay=dispatch(db,c,a,key);assert replay['attempt']['result']=='SUBMITTING' and len(calls)==1
        done=command(db,c,replay,'reconcile');assert done['attempt']['result']=='SUBMISSION_UNKNOWN'
        resolved=OutreachService(db).record_fixture_event(c['reviewer'],c['ids']['lead'],a['message']['id'],fixture_event(c,done,'DELIVERED'))
        assert resolved['attempt']['result']=='SUBMITTED' and len(calls)==1


def test_rejection_replacement_and_stale_commands(ledger_engine):
    c=seed(ledger_engine)
    with Session(ledger_engine) as db:
        a=prepare(db,c);pending=command(db,c,a,'submit-review',c['principal'])
        with pytest.raises(LeadForgeException):command(db,c,a,'approve')
        with pytest.raises(LeadForgeException):prepare(db,c)
        rejected=command(db,c,pending,'reject')
        with pytest.raises(LeadForgeException):prepare(db,c)
        replacement=prepare(db,c,replaces_message_id=rejected['message']['id'])
        assert rejected['message']['id']!=replacement['message']['id'] and replacement['message']['status']=='DRAFT'


def test_sender_and_org_quota_independent(ledger_engine):
    # One active sender is the default, but previous disabled identities can have
    # consumed this organization's UTC-day capacity. Do not reset it on rotation.
    c=seed(ledger_engine);org=c['ids']['org'];old=str(uuid4());day=datetime.now(timezone.utc).date().isoformat()
    with Session(ledger_engine) as db:
        a=approved(db,c)
        with transaction(db):
            db.execute(insert(S).values(id=old,organization_id=org,address='old@example.invalid',version=1,ready=False,synthetic=True))
            db.execute(insert(Q).values(organization_id=org,sender_identity_id=old,utc_day=day,used=20))
        status=OutreachService(db).detail(c['reviewer'],c['ids']['lead'],a['message']['id'])['eligibility']
        assert status['organization_remaining']==0 and status['sender_remaining']==20
        with pytest.raises(LeadForgeException) as e:dispatch(db,c,a)
        assert e.value.status_code==429


def test_no_network_in_integrated_dispatch(ledger_engine,monkeypatch):
    # Database transport has already been established; the pure adapter is the
    # only phase under network traps so real PostgreSQL fixture I/O stays allowed.
    import socket
    from backend.integrations.outreach.sandbox import SandboxDeliveryAdapter
    original=SandboxDeliveryAdapter.submit_one
    def submit(self,snapshot,attempt):
        def fail(*a,**kw):raise AssertionError('Forbidden provider egress')
        with monkeypatch.context() as patch:
            patch.setattr(socket,'socket',fail);patch.setattr(socket,'create_connection',fail);patch.setattr(socket,'getaddrinfo',fail)
            return original(self,snapshot,attempt)
    monkeypatch.setattr(SandboxDeliveryAdapter,'submit_one',submit)
    c=seed(ledger_engine)
    with Session(ledger_engine) as db:assert dispatch(db,c,approved(db,c))['attempt']['result']=='SUBMITTED'



def test_authorization_delay_stops_before_invocation(ledger_engine,monkeypatch):
    from backend.repositories.outreach_repository import OutreachRepository
    from backend.integrations.outreach.sandbox import SandboxDeliveryAdapter
    c=seed(ledger_engine);clock={'now':datetime.now(timezone.utc),'locks':0};original=OutreachRepository.control
    with Session(ledger_engine) as db:a=approved(db,c)
    clock['now']=a['message']['approved_at']+timedelta(seconds=1)
    def control(self,org,lock=False):
        row=original(self,org,lock)
        if lock:
            clock['locks']+=1
            if clock['locks']==2:clock['now']+=timedelta(seconds=61)
        return row
    monkeypatch.setattr(OutreachRepository,'control',control);monkeypatch.setattr(OutreachService,'now',lambda self:clock['now'])
    def forbidden(*args):raise AssertionError('Expired authorization invoked adapter')
    monkeypatch.setattr(SandboxDeliveryAdapter,'submit_one',forbidden)
    with Session(ledger_engine) as db:assert dispatch(db,c,a)['attempt']['result']=='FAILED_NO_ACCEPTANCE'


def test_history_pages_and_organization_suppression(ledger_engine):
    c=seed(ledger_engine);other=another_recipient(ledger_engine,c)
    with Session(ledger_engine) as db:
        a=approved(db,c);svc=OutreachService(db);rows=svc.history(c['reviewer'],c['ids']['lead'],a['message']['id'],2,0);next_rows=svc.history(c['reviewer'],c['ids']['lead'],a['message']['id'],2,2)
        assert [r['event_id'] for r in rows+next_rows]==[r['event_id'] for r in a['history']]
        b=approved(db,other);svc.suppress(c['reviewer'],c['ids']['lead'],c['recipient'],'ORGANIZATION')
        with pytest.raises(LeadForgeException):dispatch(db,other,b)


def test_changed_recipient_and_immutable_approval(ledger_engine):
    c=seed(ledger_engine)
    with Session(ledger_engine) as db:a=approved(db,c)
    with Session(ledger_engine) as db,pytest.raises(DBAPIError):
        with transaction(db):db.execute(update(M).where(M.c.id==a['message']['id']).values(approved_at=datetime.now(timezone.utc)+timedelta(days=30)))
    with Session(ledger_engine) as db:
        with transaction(db):db.execute(update(Lead).where(Lead.organization_id==c['ids']['org'],Lead.id==c['ids']['lead']).values(email='changed@example.invalid'))
        with pytest.raises(LeadForgeException):dispatch(db,c,a)
        state=OutreachService(db).detail(c['reviewer'],c['ids']['lead'],a['message']['id'])
        assert state['message']['snapshot']['recipient']==c['recipient'] and 'RECIPIENT_CHANGED' in state['eligibility']['reasons']



def test_all_outreach_lifecycle_events_share_clock_but_keep_revision_order(ledger_engine,monkeypatch):
    c=seed(ledger_engine);now=datetime.now(timezone.utc);monkeypatch.setattr(OutreachService,'now',lambda self:now)
    with Session(ledger_engine) as db:
        done=dispatch(db,c,approved(db,c))
        assert [e['details']['revision'] for e in done['history']]==[1,2,3,4,5,6]
        assert [e['details']['transition'] for e in done['history']]==['DRAFT','READY_FOR_REVIEW','APPROVED','SEND_AUTHORIZED','SUBMITTING','SUBMITTED']


def test_machine_identity_cannot_prepare_or_dispatch(ledger_engine):
    c=seed(ledger_engine);machine=ExecutionPrincipal.for_system('sandbox-fixture',c['ids']['org'])
    with Session(ledger_engine) as db:
        a=approved(db,c)
        with pytest.raises(LeadForgeException) as error:command(db,c,a,'authorize-send',machine,idempotency_key=str(uuid4()))
        assert error.value.status_code==403



def test_idempotency_identity_cannot_be_reused_for_another_message(ledger_engine):
    c=seed(ledger_engine);other=another_recipient(ledger_engine,c);key=str(uuid4())
    with Session(ledger_engine) as db:
        dispatch(db,c,approved(db,c),key);b=approved(db,other)
        with pytest.raises(LeadForgeException) as error:dispatch(db,other,b,key)
        assert error.value.status_code==409 and error.value.error_code=='IDEMPOTENCY_KEY_CONFLICT'
        assert db.scalar(select(Q.c.used).where(Q.c.organization_id==c['ids']['org']))==1



@pytest.mark.parametrize('order',['before_claim','after_claim'])
def test_suppression_race_at_dispatch_cutoff(ledger_engine,monkeypatch,order):
    from threading import Event,Thread,current_thread
    from backend.integrations.outreach.sandbox import SandboxDeliveryAdapter
    c=seed(ledger_engine)
    with Session(ledger_engine) as db:a=approved(db,c)
    original=OutreachService.lock;held=Event();release=Event();sender_started=Event();suppressed=Event();errors=[];outputs=[];counts={'send':0}
    def forbidden(*args):raise AssertionError('Suppression winner reached adapter')
    monkeypatch.setattr(SandboxDeliveryAdapter,'submit_one',forbidden)
    def lock(self,org,lead):
        if current_thread().name=='cutoff-sender':
            counts['send']+=1
            if order=='after_claim' and counts['send']==2:
                held.set();assert suppressed.wait(10)
        value=original(self,org,lead)
        if current_thread().name=='cutoff-suppression' and order=='before_claim':
            held.set();assert release.wait(10)
        return value
    monkeypatch.setattr(OutreachService,'lock',lock)
    def suppress():
        try:
            if order=='after_claim':assert held.wait(10)
            with Session(ledger_engine) as db:OutreachService(db).suppress(c['reviewer'],c['ids']['lead'],c['recipient'],'OPT_OUT')
            suppressed.set()
        except BaseException as e:errors.append(e);suppressed.set()
    def send():
        try:
            sender_started.set()
            with Session(ledger_engine) as db:
                try:outputs.append(dispatch(db,c,a)['attempt']['result'])
                except LeadForgeException as error:outputs.append(error.error_code)
        except BaseException as e:errors.append(e)
    sup=Thread(target=suppress,name='cutoff-suppression');snd=Thread(target=send,name='cutoff-sender')
    sup.start()
    if order=='before_claim':assert held.wait(10)
    snd.start();assert sender_started.wait(10);release.set();sup.join(15);snd.join(15)
    assert not sup.is_alive() and not snd.is_alive() and not errors
    assert outputs==(['SUPPRESSED'] if order=='before_claim' else ['FAILED_NO_ACCEPTANCE'])
    with Session(ledger_engine) as db:
        assert db.scalar(select(func.count()).select_from(A).where(A.c.organization_id==c['ids']['org']))==(0 if order=='before_claim' else 1)


def test_verified_unknown_attempt_is_rejected_without_state_mutation(ledger_engine):
    from dataclasses import replace
    from backend.integrations.outreach.events import verify_fixture
    import hmac,hashlib
    c=seed(ledger_engine)
    with Session(ledger_engine) as db:
        done=dispatch(db,c,approved(db,c));now=int(datetime.now(timezone.utc).timestamp());key=b'synthetic-fixture-signing-key-only'
        raw=json.dumps(dict(provider='local-sandbox-v1',simulation=True,organization_id=c['ids']['org'],attempt_id=str(uuid4()),event_id=str(uuid4()),kind='DELIVERED',timestamp=now)).encode()
        event=verify_fixture(raw,hmac.new(key,raw,hashlib.sha256).hexdigest(),key=key,now=now)
        before=db.scalar(select(func.count()).select_from(V).where(V.c.organization_id==c['ids']['org']))
        with pytest.raises(LeadForgeException) as error:OutreachService(db).record_fixture_event(c['reviewer'],c['ids']['lead'],done['message']['id'],event)
        assert error.value.status_code==404
        assert db.scalar(select(func.count()).select_from(V).where(V.c.organization_id==c['ids']['org']))==before



@pytest.mark.parametrize('scenario,event',[('DELIVERED','DELIVERED'),('HARD_BOUNCE','BOUNCED'),('COMPLAINT','COMPLAINED'),('DEFINITELY_REJECTED','FAILED_NO_ACCEPTANCE')])
def test_adapter_outcomes_are_durable_and_adverse_results_suppress(ledger_engine,monkeypatch,scenario,event):
    from backend.integrations.outreach.sandbox import SandboxDeliveryAdapter
    from backend.integrations.outreach.base import Scenario
    original=SandboxDeliveryAdapter.submit_one
    monkeypatch.setattr(SandboxDeliveryAdapter,'submit_one',lambda self,snapshot,attempt:original(self,snapshot,attempt,scenario=Scenario(scenario)))
    c=seed(ledger_engine)
    with Session(ledger_engine) as db:
        done=dispatch(db,c,approved(db,c))
        assert event in {e['kind'] for e in done['events']}
        if event in {'BOUNCED','COMPLAINED'}:assert 'SUPPRESSED' in done['eligibility']['reasons']
        assert all(e['simulation'] is True for e in done['events'])


@pytest.mark.parametrize('receipt',['missing','wrong_binding','timeout'])
def test_unbound_receipts_are_unknown_and_do_not_leak_reference(ledger_engine,monkeypatch,receipt):
    from backend.integrations.outreach.sandbox import SandboxDeliveryAdapter
    from backend.integrations.outreach.base import SubmissionEvidence
    def submit(self,snapshot,attempt):
        if receipt=='missing':return None
        if receipt=='timeout':raise TimeoutError('Synthetic local receipt timeout')
        return SubmissionEvidence('ACCEPTED','not-a-sandbox-receipt',None,'SIMULATED','0'*64)
    monkeypatch.setattr(SandboxDeliveryAdapter,'submit_one',submit)
    c=seed(ledger_engine)
    with Session(ledger_engine) as db:
        done=dispatch(db,c,approved(db,c))
        assert done['attempt']['result']=='SUBMISSION_UNKNOWN' and done['attempt']['provider_reference'] is None
        assert done['eligibility']['organization_remaining']==19
