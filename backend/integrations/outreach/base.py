"""Immutable sandbox transport values; never an authority or tool executor."""
from dataclasses import dataclass
from enum import StrEnum
import hashlib
import json
import re
from uuid import UUID

MODE = "SANDBOX_ONLY"


class Scenario(StrEnum):
    ACCEPTED = "ACCEPTED"
    DELIVERED = "DELIVERED"
    DEFINITELY_REJECTED = "DEFINITELY_REJECTED"
    TIMEOUT_BEFORE_RECEIPT = "TIMEOUT_BEFORE_RECEIPT"
    ACCEPTED_RESPONSE_LOST = "ACCEPTED_RESPONSE_LOST"
    MALFORMED_RECEIPT = "MALFORMED_RECEIPT"
    STORE_RESULT_FAILURE = "STORE_RESULT_FAILURE"
    HARD_BOUNCE = "HARD_BOUNCE"
    COMPLAINT = "COMPLAINT"


def synthetic_mailbox(value: str) -> str:
    if (type(value) is not str or not 3 <= len(value) <= 200 or not value.isascii()
            or not re.fullmatch(r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~.-]+@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.invalid", value)
            or '..' in value or value.startswith('.') or '.@' in value):
        raise ValueError("An explicitly synthetic .invalid single mailbox is required.")
    return value


@dataclass(frozen=True)
class Snapshot:
    organization_id: int
    lead_id: int
    decision_id: str
    sender_identity_id: str
    sender_version: int
    sender: str
    recipient: str
    subject: str
    body: str
    source_action_id: str | None = None
    provenance: str = "manual_v1"
    simulation: bool = True
    replaces_message_id: str | None = None

    def __post_init__(self):
        if (type(self.organization_id) is not int or self.organization_id < 1
                or type(self.lead_id) is not int or self.lead_id < 1
                or type(self.sender_version) is not int or self.sender_version < 1
                or self.simulation is not True or self.provenance != "manual_v1"):
            raise ValueError("Invalid synthetic snapshot authority or provenance.")
        for identifier in (self.decision_id, self.sender_identity_id):
            if type(identifier) is not str or str(UUID(identifier)) != identifier:
                raise ValueError("Canonical UUID required.")
        if self.source_action_id is not None and str(UUID(self.source_action_id)) != self.source_action_id:
            raise ValueError("Canonical action UUID required.")
        if self.replaces_message_id is not None and str(UUID(self.replaces_message_id)) != self.replaces_message_id:
            raise ValueError("Canonical replacement UUID required.")
        synthetic_mailbox(self.sender)
        synthetic_mailbox(self.recipient)
        if (type(self.subject) is not str or not 1 <= len(self.subject) <= 200
                or any(c in self.subject for c in ('\r', '\n', '\x00'))):
            raise ValueError("Subject must contain 1-200 characters without header controls.")
        if type(self.body) is not str or not 1 <= len(self.body.encode('utf-8')) <= 10000 or '\x00' in self.body:
            raise ValueError("Body must contain 1-10000 UTF-8 bytes without NUL.")

    def digest(self):
        values = [1, self.organization_id, self.lead_id, self.decision_id, self.source_action_id,
                  self.sender_identity_id, self.sender_version, self.sender, self.recipient,
                  self.subject, self.body, self.provenance, self.simulation, self.replaces_message_id]
        return hashlib.sha256(json.dumps(values, ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()


@dataclass(frozen=True)
class SubmissionEvidence:
    kind: str
    reference: str | None
    event: str | None
    safe_code: str
    snapshot_sha256: str
    simulation: bool = True

    def __post_init__(self):
        if self.kind not in {"ACCEPTED", "DEFINITELY_NOT_ACCEPTED", "UNKNOWN"} or self.simulation is not True:
            raise ValueError("Unsupported evidence.")
        if (self.kind == "ACCEPTED") != (self.reference is not None):
            raise ValueError("Acceptance requires a bound receipt.")
        if self.event not in {None, "DELIVERED", "BOUNCED", "COMPLAINED"} or (self.event and self.kind != "ACCEPTED"):
            raise ValueError("Unbound delivery event.")
