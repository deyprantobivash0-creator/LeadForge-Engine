"""Thin human-only sandbox transport; no scenario/provider/credential ingress."""
from typing import Literal
from fastapi import APIRouter,Depends,Query
from pydantic import UUID4
from sqlalchemy.orm import Session
from backend.database.dependencies import get_db
from backend.api.dependencies.execution_principal import require_user_principal
from backend.api.routes.lead_routes import follow_up_read_principal,LeadID
from backend.schemas.execution_principal import ExecutionPrincipal
from backend.schemas.outreach import PrepareOutreach,OutreachCommand,SuppressOutreach,DispatchControl
from backend.services.outreach_service import OutreachService

router=APIRouter(tags=['Outreach sandbox'])

@router.get('/api/outreach/sender-identities')
def senders(db:Session=Depends(get_db),principal:ExecutionPrincipal=Depends(follow_up_read_principal)):
    return OutreachService(db).senders(principal)

@router.get('/api/leads/{lead_id}/outreach-messages')
def listing(lead_id:LeadID,limit:int=Query(20,ge=1,le=100),offset:int=Query(0,ge=0,le=100000000),db:Session=Depends(get_db),principal:ExecutionPrincipal=Depends(follow_up_read_principal)):
    return OutreachService(db).list(principal,lead_id,limit,offset)

@router.post('/api/leads/{lead_id}/outreach-messages',status_code=201)
def prepare(lead_id:LeadID,payload:PrepareOutreach,db:Session=Depends(get_db),principal:ExecutionPrincipal=Depends(require_user_principal)):
    return OutreachService(db).prepare(principal,lead_id,payload)

@router.post('/api/leads/{lead_id}/outreach-controls')
def control(lead_id:LeadID,payload:DispatchControl,db:Session=Depends(get_db),principal:ExecutionPrincipal=Depends(require_user_principal)):
    return OutreachService(db).control(principal,lead_id,payload.disabled)

@router.post('/api/leads/{lead_id}/outreach-suppressions')
def suppress(lead_id:LeadID,payload:SuppressOutreach,db:Session=Depends(get_db),principal:ExecutionPrincipal=Depends(require_user_principal)):
    return OutreachService(db).suppress(principal,lead_id,payload.recipient,payload.reason)

@router.get('/api/leads/{lead_id}/outreach-messages/{message_id}')
def detail(lead_id:LeadID,message_id:UUID4,db:Session=Depends(get_db),principal:ExecutionPrincipal=Depends(follow_up_read_principal)):
    return OutreachService(db).detail(principal,lead_id,str(message_id))

@router.get('/api/leads/{lead_id}/outreach-messages/{message_id}/{view}')
def inspect(lead_id:LeadID,message_id:UUID4,view:Literal['eligibility','attempt','history'],limit:int=Query(100,ge=1,le=100),offset:int=Query(0,ge=0,le=100000000),db:Session=Depends(get_db),principal:ExecutionPrincipal=Depends(follow_up_read_principal)):
    service=OutreachService(db)
    if view=='history':return service.history(principal,lead_id,str(message_id),limit,offset)
    value=service.detail(principal,lead_id,str(message_id))
    return value[view]

@router.post('/api/leads/{lead_id}/outreach-messages/{message_id}/{command}')
def command(lead_id:LeadID,message_id:UUID4,command:Literal['submit-review','approve','reject','cancel','authorize-send','reconcile'],payload:OutreachCommand,db:Session=Depends(get_db),principal:ExecutionPrincipal=Depends(require_user_principal)):
    return OutreachService(db).command(principal,lead_id,str(message_id),command,payload)
