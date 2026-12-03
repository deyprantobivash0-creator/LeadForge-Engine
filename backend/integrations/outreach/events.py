"""Authenticated LOCAL fixture envelopes, not a public/provider webhook handler."""
from dataclasses import dataclass,field
import hashlib
import hmac
import json
from uuid import UUID

_MARKER=object()

@dataclass(frozen=True)
class VerifiedSandboxEvent:
    organization_id:int
    attempt_id:str
    event_id:str
    kind:str
    timestamp:int
    digest:str
    _seal:object=field(repr=False,compare=False)

    def validate(self):
        values=(self.organization_id,self.attempt_id,self.event_id,self.kind,self.timestamp,self.digest)
        if type(self._seal) is not tuple or self._seal!=(_MARKER,values):raise ValueError('Unverified fixture evidence')


def verify_fixture(raw:bytes,signature:str,*,key:bytes,now:int):
    if type(raw) is not bytes or not 0<len(raw)<=65536 or type(signature) is not str or type(key) is not bytes or len(key)<32 or type(now) is not int:
        raise ValueError('Invalid bounded fixture envelope')
    if not hmac.compare_digest(hmac.new(key,raw,hashlib.sha256).hexdigest(),signature):raise ValueError('Invalid fixture signature')
    def pairs(items):
        result={}
        for k,v in items:
            if k in result:raise ValueError('Duplicate fixture key')
            result[k]=v
        return result
    value=json.loads(raw,object_pairs_hook=pairs)
    if type(value) is not dict or set(value)!={'provider','simulation','organization_id','attempt_id','event_id','kind','timestamp'}:raise ValueError('Invalid fixture shape')
    if value['provider']!='local-sandbox-v1' or value['simulation'] is not True or type(value['organization_id']) is not int or value['organization_id']<1:raise ValueError('Invalid fixture binding')
    for name in ['attempt_id','event_id']:
        if type(value[name]) is not str or str(UUID(value[name]))!=value[name] or UUID(value[name]).version!=4:raise ValueError('Invalid fixture identity')
    if type(value['timestamp']) is not int or abs(now-value['timestamp'])>300 or value['kind'] not in {'SUBMITTED','DELIVERED','BOUNCED','COMPLAINED'}:raise ValueError('Expired or unsupported fixture event')
    return VerifiedSandboxEvent(value['organization_id'],value['attempt_id'],value['event_id'],value['kind'],value['timestamp'],hashlib.sha256(raw).hexdigest(),(_MARKER,(value['organization_id'],value['attempt_id'],value['event_id'],value['kind'],value['timestamp'],hashlib.sha256(raw).hexdigest())))
