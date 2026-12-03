"""Strict browser command DTOs. No caller-supplied sender address or authority."""
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, StrictBool, UUID4

class PrepareOutreach(BaseModel):
    model_config=ConfigDict(extra='forbid')
    decision_id: UUID4
    source_action_id: UUID4 | None = None
    replaces_message_id: UUID4 | None = None
    sender_identity_id: UUID4
    subject: str = Field(min_length=1,max_length=200)
    plain_text_body: str = Field(min_length=1,max_length=10000)
    preparation_key: UUID4

class OutreachCommand(BaseModel):
    model_config=ConfigDict(extra='forbid')
    expected_version: Annotated[int,Field(strict=True,ge=1)]
    snapshot_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    idempotency_key: UUID4 | None = None

class SuppressOutreach(BaseModel):
    model_config=ConfigDict(extra='forbid')
    recipient: str = Field(max_length=200)
    reason: Literal['OPT_OUT','COMPLAINT','HARD_BOUNCE','INVALID','ADMIN','ORGANIZATION']

class DispatchControl(BaseModel):
    model_config=ConfigDict(extra='forbid')
    disabled: StrictBool
