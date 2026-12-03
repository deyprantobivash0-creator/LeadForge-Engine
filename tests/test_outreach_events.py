"""No public webhook: bounded authenticated local fixture contract only."""
from dataclasses import replace
import hashlib,hmac,json
from uuid import uuid4
import pytest
from backend.integrations.outreach.events import verify_fixture

KEY=b'synthetic-test-fixture-secret-only'

def data():return dict(provider='local-sandbox-v1',simulation=True,organization_id=1,attempt_id=str(uuid4()),event_id=str(uuid4()),kind='DELIVERED',timestamp=1000)

def verify(value,now=1000):
    raw=json.dumps(value).encode();return verify_fixture(raw,hmac.new(KEY,raw,hashlib.sha256).hexdigest(),key=KEY,now=now)

def test_sealed_verified_event_rejects_replacement():
    event=verify(data());event.validate()
    with pytest.raises(ValueError):replace(event,organization_id=2).validate()

@pytest.mark.parametrize('field,value',[('provider','real-provider'),('simulation',False),('organization_id',True),('attempt_id','unknown'),('event_id','bad'),('kind','SEND'),('timestamp',True)])
def test_invalid_fixture_fields(field,value):
    body=data();body[field]=value
    with pytest.raises(ValueError):verify(body)

def test_signature_replay_shape_and_size():
    raw=json.dumps(data()).encode()
    with pytest.raises(ValueError):verify_fixture(raw,'0'*64,key=KEY,now=1000)
    with pytest.raises(ValueError):verify(data(),now=1301)
    with pytest.raises(ValueError):verify_fixture(b'x'*65537,'0'*64,key=KEY,now=1000)
    raw=b'{"a":1,"a":2}'
    with pytest.raises(ValueError):verify_fixture(raw,hmac.new(KEY,raw,hashlib.sha256).hexdigest(),key=KEY,now=1000)
