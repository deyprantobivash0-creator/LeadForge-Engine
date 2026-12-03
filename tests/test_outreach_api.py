"""Actual session/CSRF middleware and tenant-safe sandbox routes."""
from datetime import datetime,timedelta,timezone
from uuid import uuid4
import pytest
from sqlalchemy import insert,select


def test_actual_api_full_review_dispatch_and_privacy(tenant_workspace):
    from backend.database.session import SessionLocal
    from backend.models import Lead,DecisionLedger
    from backend.models.outreach import SenderIdentity as S,OutreachControl as C,OutreachEligibilityEvidence as E
    from backend.repositories.outreach_repository import address_key
    from tests.api.test_tenant_leads import headers
    from tests.test_lead_lifecycle_audit import transaction
    w=tenant_workspace;org=w['ids']['organizations']['a'];user=w['ids']['users']['a'];lead=w['ids']['leads']['a'];decision=str(uuid4());sender=str(uuid4());address='api-fixture@example.invalid';now=datetime.now(timezone.utc)
    with SessionLocal() as db,transaction(db):
        db.get(Lead,lead).email=address;db.flush()
        db.add(DecisionLedger(id=decision,organization_id=org,lead_id=lead,decision_version='synthetic_api_v1',opportunity_score=80,fit_score=80,readiness_score=80,confidence=.8,recommended_action='QUALIFY',human_review_required=True,reasons=['Synthetic fixture'],evidence=[],risk_flags=[],missing_signals=[],decision_generated_at=now,recorded_at=now))
        db.flush();db.execute(insert(S).values(id=sender,organization_id=org,address='sender@example.invalid',version=1,ready=True,synthetic=True));db.execute(insert(C).values(organization_id=org,disabled=False,epoch=1));db.execute(insert(E).values(id=str(uuid4()),organization_id=org,lead_id=lead,address_key=address_key(org,address),synthetic=True,provenance='api-fixture',jurisdiction='US',consent=True,occurred_at=now,expires_at=now+timedelta(days=1)))
    client=w['clients']['a'];admin=w['clients']['admin'];url=f'/api/leads/{lead}/outreach-messages'
    payload=dict(decision_id=decision,sender_identity_id=sender,subject='Synthetic API subject',plain_text_body='No actual email.',preparation_key=str(uuid4()))
    assert client.post(url,json=payload,headers=headers(w,'a')).status_code==403
    assert client.post(url,json=dict(payload,mode='LIVE'),headers=headers(w,'a',csrf=True)).status_code==422
    response=client.post(url,json=payload,headers=headers(w,'a',csrf=True));assert response.status_code==201
    value=response.json();mid=value['message']['id'];assert value['eligibility']['mode']=='SANDBOX_ONLY'
    def command(client,key,value,name,extra=None):
        body=dict(expected_version=value['message']['version'],snapshot_sha256=value['message']['snapshot_sha256']);body.update(extra or {})
        return client.post(url+'/'+mid+'/'+name,json=body,headers=headers(w,'a',csrf=True,client_key=key))
    value=command(client,'a',value,'submit-review').json()
    assert command(client,'a',value,'approve').status_code==403
    value=command(admin,'admin',value,'approve').json()
    request=dict(expected_version=value['message']['version'],snapshot_sha256=value['message']['snapshot_sha256'],idempotency_key=str(uuid4()))
    assert w['clients']['b'].get(url+'/'+mid,headers=headers(w,'b')).status_code==404
    for suffix in ['', '/eligibility', '/history', '/attempt']:
        foreign=w['clients']['b'].get(url+'/'+mid+suffix,headers=headers(w,'b'))
        assert foreign.status_code==404
        assert 'Synthetic API subject' not in foreign.text and address not in foreign.text
    assert w['clients']['b'].get(url,headers=headers(w,'a',client_key='b')).status_code==403
    done=admin.post(url+'/'+mid+'/authorize-send',json=request,headers=headers(w,'a',csrf=True,client_key='admin'))
    assert done.status_code==200 and done.json()['attempt']['result']=='SUBMITTED'
    repeat=admin.post(url+'/'+mid+'/authorize-send',json=request,headers=headers(w,'a',csrf=True,client_key='admin'))
    assert repeat.json()['attempt']['id']==done.json()['attempt']['id']
    summaries=client.get(url,headers=headers(w,'a')).json();assert 'snapshot' not in summaries[0]
    for view in ['eligibility','history','attempt']:assert client.get(url+'/'+mid+'/'+view,headers=headers(w,'a')).status_code==200
    assert admin.post(f'/api/leads/{lead}/outreach-controls',json={'disabled':True},headers=headers(w,'a',csrf=True,client_key='admin')).status_code==200
    client.cookies.clear();assert client.get(url,headers=headers(w,'a')).status_code==401
