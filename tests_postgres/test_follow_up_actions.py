"""Same action contracts on the guarded, migrated disposable PostgreSQL database."""
import pytest
from sqlalchemy import create_engine
from tests.test_follow_up_actions import (
    test_complete_workflow_once_and_audit,
    test_ineligible,
    test_rejection_replacement_and_duplicate_preparation,
    test_member_and_revoked_authority,
    test_execution_rechecks_role_after_approval,
    test_foreign_missing_and_stale,
    test_concurrent_execution,
    test_recovered_executor_failure_is_terminal,
    test_audit_failure_rolls_back_effect,
    test_storage_immutability,
)


@pytest.fixture
def ledger_engine(pg_database):
    engine = create_engine(pg_database["url"])
    try:
        yield engine
    finally:
        engine.dispose()
