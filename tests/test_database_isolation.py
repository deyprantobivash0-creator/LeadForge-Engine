"""Reject routing before a DBAPI connection, never using customer data."""
import os
from pathlib import Path
import sqlite3

import pytest

from scripts.database_isolation import IsolationError, postgres_target, sqlite_target


@pytest.mark.parametrize("target", [
    "/app/leadforge.db", "leadforge.db", "file:/app/leadforge.db?mode=ro",
    "/evidence/leadforge-forensic.db", "/backups/preserved.db", None, "",
    "/unknown/other.db", "file://server/share/test.db",
])
def test_protected_or_unknown_sqlite_rejected(target):
    with pytest.raises(IsolationError):
        sqlite_target(target, os.environ["LEADFORGE_TEST_ROOT"])


def test_direct_dbapi_rejected():
    with pytest.raises(IsolationError):
        sqlite3.connect("/app/leadforge.db")
    assert not Path("/app/leadforge.db").exists()


def test_direct_sqlalchemy_rejected():
    from sqlalchemy import create_engine
    with pytest.raises(IsolationError):
        with create_engine("sqlite:////app/leadforge.db").connect():
            pytest.fail("Protected connection reached")


def test_symlink_alias_rejected(tmp_path):
    link = tmp_path / "alias.db"
    link.symlink_to("/app/leadforge.db")
    with pytest.raises(IsolationError):
        sqlite_target(str(link), os.environ["LEADFORGE_TEST_ROOT"])


def test_disposable_sqlite_allowed(tmp_path):
    with sqlite3.connect(str(tmp_path / "isolated.db")) as db:
        assert db.execute("SELECT 1").fetchone() == (1,)


@pytest.mark.parametrize("name", ["production", "staging", "unknown", "", "leadforge_test_not-random"])
def test_non_disposable_postgres_rejected(name):
    with pytest.raises(IsolationError):
        postgres_target({"host": "127.0.0.1", "user": "leadforge_dev", "dbname": name})


@pytest.mark.parametrize("mode", ["missing", "fallback", "environment", "alembic"])
def test_subprocess_configuration_fails_closed(mode):
    import subprocess
    import sys
    env = os.environ.copy()
    if mode in {"missing", "fallback"}:
        env.pop("DATABASE_URL", None)
        code = ("from scripts.database_isolation import require_test_boundary; require_test_boundary()"
                if mode == "missing" else "from backend.database.session import engine; engine.connect()")
        command = [sys.executable, "-c", code]
    else:
        env["DATABASE_URL"] = "sqlite:////app/leadforge.db"
        command = ([sys.executable, "-m", "alembic", "upgrade", "head"] if mode == "alembic"
                   else [sys.executable, "-c", "from backend.database.session import engine; engine.connect()"])
    result = subprocess.run(command, env=env, capture_output=True, text=True)
    assert result.returncode != 0
    assert not Path("/app/leadforge.db").exists()
