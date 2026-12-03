"""Pure local sandbox boundary tests; no DB, provider or runtime activation."""
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
import ast
from pathlib import Path
import socket
from uuid import uuid4

import pytest

from backend.integrations.outreach.base import MODE, Scenario, Snapshot, synthetic_mailbox
from backend.integrations.outreach.sandbox import SandboxDeliveryAdapter
from backend.services.outreach_policy import (
    EligibilityFacts, approval_current, quota_available, review_allowed, utc_day,
)


def snapshot():
    return Snapshot(1, 2, str(uuid4()), str(uuid4()), 1,
                    "sender@example.invalid", "recipient@example.invalid", "Review", "Synthetic body")


@pytest.mark.parametrize("scenario", list(Scenario))
def test_no_network_and_explicit_simulation(monkeypatch, scenario):
    def forbidden(*args, **kwargs):
        pytest.fail("Sandbox attempted a network operation")
    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    value = snapshot()
    result = SandboxDeliveryAdapter().submit_one(value, str(uuid4()), scenario=scenario)
    assert SandboxDeliveryAdapter.mode == MODE == "SANDBOX_ONLY"
    assert result.simulation is True and result.snapshot_sha256 == value.digest()
    if scenario in {Scenario.TIMEOUT_BEFORE_RECEIPT, Scenario.ACCEPTED_RESPONSE_LOST,
                    Scenario.MALFORMED_RECEIPT, Scenario.STORE_RESULT_FAILURE}:
        assert result.kind == "UNKNOWN" and result.reference is None and result.event is None
    elif scenario == Scenario.DEFINITELY_REJECTED:
        assert result.kind == "DEFINITELY_NOT_ACCEPTED"
    else:
        assert result.kind == "ACCEPTED" and result.reference.startswith("sandbox:")


def test_acceptance_is_not_delivery_and_lookup_does_not_invent_evidence():
    result = SandboxDeliveryAdapter().submit_one(snapshot(), str(uuid4()))
    assert result.kind == "ACCEPTED" and result.event is None
    assert SandboxDeliveryAdapter().lookup_submission(str(uuid4())) == "UNSUPPORTED"


@pytest.mark.parametrize("address", ["person@example.com", "person@localhost", "a@invalid",
    "A <a@example.invalid>", "a@example.invalid,b@example.invalid", "a@example.invalid\r\nBcc:x@y.invalid",
    "a@example.invalid.evil.com", "a..b@example.invalid", ".a@example.invalid", "a.@example.invalid",
    "a@-example.invalid", "a@exam_ple.invalid", "á@example.invalid", "a@http://example.invalid"])
def test_real_and_unsupported_addresses_rejected(address):
    with pytest.raises(ValueError):
        synthetic_mailbox(address)


@pytest.mark.parametrize("field,value", [("subject", ""), ("subject", "x" * 201),
    ("subject", "a\nb"), ("subject", "a\rb"), ("body", ""), ("body", "é" * 5001),
    ("body", "a\x00b"), ("simulation", False), ("organization_id", True),
    ("lead_id", 0), ("sender_version", 0), ("recipient", "real@example.com"),
    ("sender", "real@example.com"), ("provenance", "verified_live"), ("decision_id", "bad")])
def test_snapshot_rejects_unsupported_values(field, value):
    with pytest.raises(ValueError):
        replace(snapshot(), **{field: value})


def test_snapshot_frozen_digest_and_exact_utf8_bounds():
    value = replace(snapshot(), body="é" * 5000, subject="x" * 200)
    assert len(value.body.encode()) == 10000
    assert value.digest() == replace(value).digest()
    for field, changed in [("body", "different"), ("subject", "Different"),
                           ("recipient", "other@example.invalid"), ("sender", "other@example.invalid"),
                           ("sender_version", 2), ("organization_id", 2)]:
        assert replace(value, **{field: changed}).digest() != value.digest()
    with pytest.raises(FrozenInstanceError):
        value.body = "changed"


def test_adapter_revalidates_and_has_no_caller_provider_or_scenario_strings():
    adapter = SandboxDeliveryAdapter()
    with pytest.raises(ValueError):
        adapter.submit_one(snapshot(), str(uuid4()), scenario="ACCEPTED")
    with pytest.raises(ValueError):
        adapter.submit_one(snapshot().__dict__, str(uuid4()))
    with pytest.raises(TypeError):
        adapter.submit_one(snapshot(), str(uuid4()), provider="smtp")
    value = snapshot()
    object.__setattr__(value, "recipient", "real@example.com")
    with pytest.raises(ValueError):
        adapter.submit_one(value, str(uuid4()))


@pytest.mark.parametrize("role", ["member", "owner", "admin", "unknown"])
@pytest.mark.parametrize("active", [False, True])
def test_self_review_always_denied_and_live_role_inputs_required(role, active):
    assert not review_allowed(role=role, active=active, actor_id=1, prepared_by=1)
    assert review_allowed(role=role, active=active, actor_id=2, prepared_by=1) == (active and role in {"owner", "admin"})


def test_approval_24_hour_strict_boundary_and_future_clock():
    approved = datetime(2026, 12, 2, tzinfo=timezone.utc)
    assert approval_current(approved, approved + timedelta(hours=24, microseconds=-1))
    assert not approval_current(approved, approved + timedelta(hours=24))
    assert not approval_current(approved, approved - timedelta(microseconds=1))
    with pytest.raises(ValueError):
        approval_current(approved.replace(tzinfo=None), approved)


@pytest.mark.parametrize("organization,sender,allowed", [(19, 19, True), (20, 19, False),
    (19, 20, False), (20, 20, False), (-1, 0, False), (True, 0, False), (0, 0, True)])
def test_20th_slot_and_21st_denied_predicate_only(organization, sender, allowed):
    assert quota_available(organization, sender) is allowed


def test_utc_day_boundary_is_independent_of_local_timezone():
    dhaka = timezone(timedelta(hours=6))
    assert utc_day(datetime(2026, 12, 3, 5, 59, 59, tzinfo=dhaka)) == "2026-12-02"
    assert utc_day(datetime(2026, 12, 3, 6, 0, 0, tzinfo=dhaka)) == "2026-12-03"
    with pytest.raises(ValueError):
        utc_day(datetime(2026, 12, 2))


def facts():
    return EligibilityFacts(True, True, True, True, True, True, True, False, True, False)


@pytest.mark.parametrize("field", ["same_tenant", "recipient_matches", "synthetic",
    "provenance_present", "consent_fixture_present", "jurisdiction_fixture_present",
    "sender_ready", "safety_store_available"])
def test_missing_positive_evidence_fails_closed(field):
    assert replace(facts(), **{field: False}).result() == "BLOCKED"


def test_suppression_disable_unknown_never_grant_live_eligibility():
    assert facts().result() == "ALLOW_SANDBOX"
    assert replace(facts(), suppressed=True).blockers() == ("SUPPRESSED",)
    assert replace(facts(), disabled=True).blockers() == ("DISPATCH_DISABLED",)
    assert replace(facts(), consent_fixture_present=None).blockers() == ("EVIDENCE_INVALID",)


def test_adapter_dependency_inventory_excludes_transport_secret_and_plugin_modules():
    directory = Path(__file__).resolve().parents[1] / "backend/integrations/outreach"
    allowed = {"dataclasses", "enum", "hashlib", "json", "re", "uuid", "datetime",
               "backend.integrations.outreach.base", "hmac"}
    for file in directory.glob("*.py"):
        tree = ast.parse(file.read_text())
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imports.add(node.module)
        assert imports <= allowed, (file.name, imports - allowed)
