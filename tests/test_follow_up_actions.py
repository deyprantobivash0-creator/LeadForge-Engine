"""Migrated disposable storage, live authority and atomic internal effects."""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import pytest
from sqlalchemy import select, update, func, text
from sqlalchemy.orm import Session
from backend.models import OrganizationMembership, DecisionLedger, AuditEvent
from backend.models.follow_up_action import InternalFollowUpTask, FollowUpAction
from backend.core.exceptions import LeadForgeException
from tests.test_decision_ledger import ledger_database, ledger_engine, prepare, record, raw_values
from tests.test_lead_lifecycle_audit import transaction


def service(db):
    from backend.services.follow_up_action_service import FollowUpActionService
    return FollowUpActionService(db)


def setup(engine, recommendation="QUALIFY", role="admin"):
    case = prepare(engine)
    with Session(engine) as db:
        decision = record(db, case)
        values = raw_values(decision)
        values.update(id=str(uuid4()), recommended_action=recommendation)
        with transaction(db):
            db.add(DecisionLedger(**values))
            db.execute(update(OrganizationMembership).where(OrganizationMembership.user_id == case["ids"]["user"]).values(role=role))
    return case, values["id"]


def prepared(db, case, decision):
    return service(db).prepare(case["principal"], case["ids"]["lead"], {"decision_id": decision})


def command(db, case, value, name, revision=None):
    return service(db).command(case["principal"], case["ids"]["lead"], value.action.id, name,
                              {"expected_revision": revision or value.action.revision})


@pytest.mark.parametrize("recommendation", ["QUALIFY", "PREPARE_OUTREACH", "NURTURE"])
def test_complete_workflow_once_and_audit(ledger_engine, recommendation):
    case, decision = setup(ledger_engine, recommendation)
    with Session(ledger_engine) as db:
        a = prepared(db, case, decision)
        assert a.action.status == "PREPARED" and a.result is None
        with pytest.raises(LeadForgeException) as e: command(db, case, a, "execute")
        assert e.value.status_code == 409
        approved = command(db, case, a, "approve")
        done = command(db, case, approved, "execute")
        assert done.action.status == "SUCCEEDED" and done.result.action_id == done.action.id
        assert [r.transition for r in done.history] == ["PREPARED", "APPROVED", "EXECUTING", "SUCCEEDED"]
        assert all(r.actor_id == str(case["ids"]["user"]) and r.authority_role == "admin" for r in done.history)
        assert [r.revision for r in done.history] == [1, 2, 3, 4]
        with pytest.raises(LeadForgeException): command(db, case, approved, "execute")
        with pytest.raises(LeadForgeException): command(db, case, done, "execute")
        assert db.scalar(select(func.count()).select_from(InternalFollowUpTask).where(InternalFollowUpTask.action_id == str(done.action.id))) == 1


@pytest.mark.parametrize("recommendation", ["RESEARCH_MORE", "HUMAN_REVIEW", "DEPRIORITIZE"])
def test_ineligible(ledger_engine, recommendation):
    case, decision = setup(ledger_engine, recommendation)
    with Session(ledger_engine) as db, pytest.raises(LeadForgeException) as e:
        prepared(db, case, decision)
    assert e.value.status_code == 422


def test_rejection_replacement_and_duplicate_preparation(ledger_engine):
    case, decision = setup(ledger_engine)
    with Session(ledger_engine) as db:
        a = prepared(db, case, decision)
        with pytest.raises(LeadForgeException): prepared(db, case, decision)
        rejected = command(db, case, a, "reject")
        with pytest.raises(LeadForgeException): command(db, case, rejected, "execute")
        b = prepared(db, case, decision)
        assert a.action.id != b.action.id
        with pytest.raises(LeadForgeException): command(db, case, a, "approve")


@pytest.mark.parametrize("operation", ["approve", "reject", "execute"])
def test_member_and_revoked_authority(ledger_engine, operation):
    case, decision = setup(ledger_engine, role="member")
    with Session(ledger_engine) as db:
        a = prepared(db, case, decision)
        with pytest.raises(LeadForgeException) as e: command(db, case, a, operation)
        assert e.value.status_code == 403
        with transaction(db):
            db.execute(update(OrganizationMembership).where(OrganizationMembership.user_id == case["ids"]["user"]).values(is_active=False))
        with pytest.raises(LeadForgeException) as e: prepared(db, case, decision)
        assert e.value.status_code == 403


def test_execution_rechecks_role_after_approval(ledger_engine):
    case, decision = setup(ledger_engine)
    with Session(ledger_engine) as db:
        a = command(db, case, prepared(db, case, decision), "approve")
        with transaction(db):
            db.execute(update(OrganizationMembership).where(OrganizationMembership.user_id == case["ids"]["user"]).values(role="member"))
        with pytest.raises(LeadForgeException) as e: command(db, case, a, "execute")
        assert e.value.status_code == 403
        assert service(db).detail(case["principal"], case["ids"]["lead"], a.action.id).result is None


def test_foreign_missing_and_stale(ledger_engine):
    case, decision = setup(ledger_engine)
    foreign, _ = setup(ledger_engine)
    with Session(ledger_engine) as db:
        a = prepared(db, case, decision)
        for name in ["approve", "reject", "execute"]:
            with pytest.raises(LeadForgeException) as e:
                service(db).command(foreign["principal"], foreign["ids"]["lead"], a.action.id, name, {"expected_revision": 1})
            assert e.value.status_code == 404
        with pytest.raises(LeadForgeException): service(db).detail(foreign["principal"], foreign["ids"]["lead"], a.action.id)
        with pytest.raises(LeadForgeException): prepared(db, foreign, decision)
        with pytest.raises(LeadForgeException): prepared(db, case, str(uuid4()))
        with pytest.raises(LeadForgeException): command(db, case, a, "approve", 99)


def test_concurrent_execution(ledger_engine):
    case, decision = setup(ledger_engine)
    with Session(ledger_engine) as db:
        a = command(db, case, prepared(db, case, decision), "approve")
    def execute():
        with Session(ledger_engine) as db:
            try: return command(db, case, a, "execute").action.status
            except LeadForgeException as e: return e.status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: execute(), range(2)))
    assert sorted(map(str, results)) == ["409", "SUCCEEDED"]
    with Session(ledger_engine) as db:
        assert db.scalar(select(func.count()).select_from(InternalFollowUpTask).where(InternalFollowUpTask.action_id == str(a.action.id))) == 1


def test_recovered_executor_failure_is_terminal(ledger_engine, monkeypatch):
    from backend.services.follow_up_action_service import InternalFollowUpExecutor
    case, decision = setup(ledger_engine)
    original = InternalFollowUpExecutor.execute
    def fail(self, *args):
        original(self, *args)
        raise RuntimeError("synthetic local failure after insertion")
    monkeypatch.setattr(InternalFollowUpExecutor, "execute", fail)
    with Session(ledger_engine) as db:
        a = command(db, case, prepared(db, case, decision), "approve")
        failed = command(db, case, a, "execute")
        assert failed.action.status == "FAILED" and failed.result is None
        assert failed.history[-1].transition == "FAILED"
        with pytest.raises(LeadForgeException): command(db, case, failed, "execute")


def test_audit_failure_rolls_back_effect(ledger_engine, monkeypatch):
    case, decision = setup(ledger_engine)
    with Session(ledger_engine) as db:
        a = command(db, case, prepared(db, case, decision), "approve")
        original = service(db).audit
        def fail(self, principal, permission, receipt, action, state, result=None):
            if state == "SUCCEEDED": raise RuntimeError("synthetic audit failure")
            return original(principal, permission, receipt, action, state, result)
        from backend.services.follow_up_action_service import FollowUpActionService
        monkeypatch.setattr(FollowUpActionService, "audit", fail)
        with pytest.raises(RuntimeError): command(db, case, a, "execute")
    with Session(ledger_engine) as db:
        actual = service(db).detail(case["principal"], case["ids"]["lead"], a.action.id)
        assert actual.action.status == "APPROVED" and actual.result is None
        assert len(actual.history) == 2


def test_storage_immutability(ledger_engine):
    case, decision = setup(ledger_engine)
    with Session(ledger_engine) as db:
        a = command(db, case, command(db, case, prepared(db, case, decision), "approve"), "execute")
        with pytest.raises(Exception), transaction(db):
            db.execute(update(FollowUpAction).where(FollowUpAction.id == str(a.action.id)).values(title="changed"))
        with pytest.raises(Exception), transaction(db):
            db.execute(text("DELETE FROM internal_follow_up_tasks WHERE action_id=:id"), {"id": str(a.action.id)})


def test_api_authentication_csrf_and_member_rules(tenant_workspace):
    from tests.api.test_tenant_leads import headers
    w = tenant_workspace
    client = w["clients"]["a"]
    lead = w["ids"]["leads"]["a"]
    url = f"/api/leads/{lead}/follow-up-actions"
    assert client.get(url, headers=headers(w, "a")).status_code == 200
    assert client.post(url, headers=headers(w, "a"), json={"decision_id": str(uuid4())}).status_code == 403
    assert client.post(url, headers=headers(w, "a", csrf=True), json={"decision_id": str(uuid4()), "title": "injected"}).status_code == 422
    client.cookies.clear()
    assert client.get(url, headers=headers(w, "a")).status_code == 401


def test_migration_preserves_audit_and_downgrade_empty(tmp_path, monkeypatch):
    from alembic import command as migrate
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect
    from backend.core.config import settings
    from tests.test_lead_lifecycle_audit import seed_case, change
    url = "sqlite:///" + (tmp_path / "audit-migration.db").as_posix()
    monkeypatch.setattr(settings, "DATABASE_URL", url)
    migrate.upgrade(Config("alembic.ini"), "72b6a8d9e014")
    engine = create_engine(url)
    case = seed_case(engine)
    with Session(engine) as db:
        change(db, case)
    with engine.connect() as c:
        before = [tuple(r) for r in c.execute(text("SELECT * FROM audit_events ORDER BY event_id"))]
    migrate.upgrade(Config("alembic.ini"), "83c7b9e0f125")
    with engine.connect() as c:
        assert [tuple(r) for r in c.execute(text("SELECT * FROM audit_events ORDER BY event_id"))] == before
    assert "follow_up_actions" in inspect(engine).get_table_names()
    migrate.downgrade(Config("alembic.ini"), "72b6a8d9e014")
    with engine.connect() as c:
        assert [tuple(r) for r in c.execute(text("SELECT * FROM audit_events ORDER BY event_id"))] == before
    engine.dispose()


@pytest.mark.parametrize("role", ["owner", "admin", "member"])
@pytest.mark.parametrize("permission", ["FOLLOW_UP_PREPARE", "FOLLOW_UP_REVIEW", "FOLLOW_UP_EXECUTE"])
def test_explicit_permission_matrix(role, permission):
    from backend.schemas.action_permission import ActionPermission, HumanAuthorizationContext, ROLE_PERMISSIONS, PermissionResult
    from backend.schemas.execution_principal import ExecutionPrincipal
    from backend.services.permission_evaluator import evaluate_permission
    principal = ExecutionPrincipal.for_user(1, 1)
    context = HumanAuthorizationContext(principal, role, ROLE_PERMISSIONS[role])
    decision = evaluate_permission(principal, context, getattr(ActionPermission, permission), 1)
    allowed = role in {"owner", "admin"} or permission == "FOLLOW_UP_PREPARE"
    assert decision.result == (PermissionResult.PERMIT if allowed else PermissionResult.DENY)


def test_postgres_migration_offline_is_additive():
    from io import StringIO
    from alembic.config import Config
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from alembic.script import ScriptDirectory
    module = ScriptDirectory.from_config(Config("alembic.ini")).get_revision("83c7b9e0f125").module
    output = StringIO()
    context = MigrationContext.configure(dialect_name="postgresql", opts={"as_sql": True, "output_buffer": output})
    with Operations.context(context):
        module.upgrade()
    ddl = output.getvalue()
    assert "CREATE TABLE follow_up_actions" in ddl and "CREATE TABLE internal_follow_up_tasks" in ddl
    assert "DROP TABLE audit_events" not in ddl
    assert "ALTER TABLE audit_events" in ddl
    assert "lead.followup.execute" in ddl
