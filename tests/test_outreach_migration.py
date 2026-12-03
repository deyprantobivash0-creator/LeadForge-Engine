"""Upgrade populated P2-F storage without erasing prior immutable evidence."""
from pathlib import Path

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from tests.test_decision_ledger import configured_engine
from tests.test_follow_up_actions import setup, prepared, command as action_command


@pytest.fixture
def migration_url(tmp_path):
    return "sqlite:///" + (tmp_path / "populated-upgrade.db").as_posix()


def contents(engine, tables):
    with engine.connect() as connection:
        return {name: sorted(repr(tuple(row)) for row in connection.execute(
            text('SELECT * FROM "' + name + '"'))) for name in tables}


def test_populated_p2f_upgrade_preserves_rows_and_refuses_evidence_loss(migration_url, monkeypatch):
    from backend.core.config import settings
    monkeypatch.setattr(settings, "DATABASE_URL", migration_url)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(config, "83c7b9e0f125")
    engine = configured_engine(migration_url)
    try:
        case, decision = setup(engine)
        with Session(engine) as db:
            action = prepared(db, case, decision)
            approved = action_command(db, case, action, "approve")
            action_command(db, case, approved, "execute")
        tables = set(inspect(engine).get_table_names()) - {"alembic_version"}
        before = contents(engine, tables)
        assert len(before["audit_events"]) >= 4
        assert before["follow_up_actions"] and before["internal_follow_up_tasks"]
        columns = {name: [(c["name"], str(c["type"]), c["nullable"])
                          for c in inspect(engine).get_columns(name)] for name in tables}
        command.upgrade(config, "head")
        assert contents(engine, tables) == before
        assert {name: [(c["name"], str(c["type"]), c["nullable"])
                       for c in inspect(engine).get_columns(name)] for name in tables} == columns
        assert len(set(inspect(engine).get_table_names()) - tables - {"alembic_version"}) == 9
        # AuditEvent's published boundary is ORM-only; P2-F results and the
        # Decision Ledger additionally have database-enforced immutable storage.
        from backend.models import AuditEvent
        for mutation in ["update", "delete"]:
            with Session(engine) as db:
                item = db.query(AuditEvent).first()
                if mutation == "update":
                    item.actor_id = "modified"
                else:
                    db.delete(item)
                with pytest.raises(ValueError, match="append-only"):
                    db.flush()
                db.rollback()
        for statement in ["DELETE FROM internal_follow_up_tasks", "DELETE FROM decision_ledger"]:
            with engine.begin() as connection, pytest.raises(DBAPIError):
                connection.execute(text(statement))
        with engine.begin() as connection:
            connection.execute(text("INSERT INTO outreach_controls (organization_id, disabled, epoch) VALUES (:org, :disabled, 1)"),
                               {"org": case["ids"]["org"], "disabled": False})
        # The migration entrypoint deliberately redacts the underlying error.
        with pytest.raises(RuntimeError, match="migration operation failed") as blocked:
            command.downgrade(config, "83c7b9e0f125")
        assert "erase outreach evidence" in str(blocked.value.__context__)
        assert contents(engine, tables) == before
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "94d8c0f1a236"
            assert connection.scalar(text("SELECT count(*) FROM outreach_controls")) == 1
    finally:
        engine.dispose()
