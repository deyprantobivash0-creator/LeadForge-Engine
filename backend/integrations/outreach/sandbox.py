"""Pure simulator: no network, DNS, SDK, credentials, retries or plugins."""
from uuid import UUID
from backend.integrations.outreach.base import MODE, Scenario, Snapshot, SubmissionEvidence


class SandboxDeliveryAdapter:
    mode = MODE

    def submit_one(self, snapshot: Snapshot, attempt_identity: str, *, scenario=Scenario.ACCEPTED):
        if type(snapshot) is not Snapshot or type(scenario) is not Scenario:
            raise ValueError("Typed synthetic snapshot and trusted scenario required.")
        snapshot.__post_init__()
        if str(UUID(attempt_identity)) != attempt_identity:
            raise ValueError("Canonical attempt UUID required.")
        digest = snapshot.digest()
        if scenario == Scenario.DEFINITELY_REJECTED:
            return SubmissionEvidence("DEFINITELY_NOT_ACCEPTED", None, None, "SIMULATED_REJECTION", digest)
        if scenario in {Scenario.TIMEOUT_BEFORE_RECEIPT, Scenario.ACCEPTED_RESPONSE_LOST,
                        Scenario.MALFORMED_RECEIPT, Scenario.STORE_RESULT_FAILURE}:
            return SubmissionEvidence("UNKNOWN", None, None, "SIMULATED_UNCERTAINTY", digest)
        event = {Scenario.DELIVERED: "DELIVERED", Scenario.HARD_BOUNCE: "BOUNCED",
                 Scenario.COMPLAINT: "COMPLAINED"}.get(scenario)
        return SubmissionEvidence("ACCEPTED", "sandbox:" + attempt_identity, event, "SIMULATED_ACCEPTANCE", digest)

    def lookup_submission(self, attempt_identity: str):
        UUID(attempt_identity)
        return "UNSUPPORTED"
