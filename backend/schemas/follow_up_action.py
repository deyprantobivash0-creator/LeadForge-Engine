"""Bounded internal action transport; no arbitrary tool or payload ingress."""
from typing import Literal
from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field, UUID4


class PrepareFollowUp(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision_id: UUID4
    action_type: Literal["CREATE_INTERNAL_FOLLOW_UP_TASK"] = "CREATE_INTERNAL_FOLLOW_UP_TASK"


class ActionCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(strict=True, ge=1)


class FollowUpRecord(BaseModel):
    id: UUID4
    lead_id: int
    decision_id: UUID4
    action_type: Literal["CREATE_INTERNAL_FOLLOW_UP_TASK"]
    title: str
    status: Literal["PREPARED", "APPROVED", "REJECTED", "EXECUTING", "SUCCEEDED", "FAILED"]
    revision: int
    prepared_at: datetime
    prepared_by: int


class TaskResult(BaseModel):
    id: UUID4
    action_id: UUID4
    lead_id: int
    title: str
    created_at: datetime
    created_by: int


class ActionEvent(BaseModel):
    event_id: UUID4
    actor_id: str
    authority_role: str
    occurred_at: datetime
    transition: str
    revision: int


class ActionDetail(BaseModel):
    action: FollowUpRecord
    result: TaskResult | None
    history: list[ActionEvent]
