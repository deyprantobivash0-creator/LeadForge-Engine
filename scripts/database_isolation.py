"""Fail-closed database checks for the isolated validation process only.

Not a hostile-code sandbox: the launcher supplies a container without host data
mounts, Docker socket or external network. Normal application startup is unchanged.
"""
import os
from pathlib import Path
import re
import sys
from urllib.parse import parse_qs, unquote, urlsplit


class IsolationError(RuntimeError):
    pass


def sqlite_target(database, root):
    """Validate the DBAPI target, including URI and filesystem aliases."""
    if database is None:
        raise IsolationError("Missing test database target")
    value = os.fsdecode(database)
    if value == ":memory:":
        return
    if value.startswith("file:"):
        uri = urlsplit(value)
        if uri.netloc:
            raise IsolationError("SQLite authority is not permitted")
        query = parse_qs(uri.query)
        if query.get("mode") == ["memory"]:
            return
        value = unquote(uri.path)
    if not value or "\x00" in value:
        raise IsolationError("Ambiguous test database target")
    target = Path(value).resolve()
    disposable = Path(root).resolve()
    if (not target.is_relative_to(disposable) or target == disposable
            or target.name.casefold() == "leadforge.db"):
        raise IsolationError("Database target is outside disposable storage")


def postgres_target(parameters):
    name = parameters.get("dbname", "")
    host = parameters.get("hostaddr") or parameters.get("host", "")
    if (host not in {"127.0.0.1", "localhost", "::1"}
            or parameters.get("user") != "leadforge_dev"
            or not (name == "leadforge_dev"
                    or re.fullmatch(r"leadforge_(?:ci|test|p1g|p2a|p2b)_[0-9a-f]{12}", name))):
        raise IsolationError("Only the isolated disposable PostgreSQL service is allowed")


_installed = False


def install():
    global _installed
    if _installed:
        return
    root = os.environ.get("LEADFORGE_TEST_ROOT")
    if (os.environ.get("LEADFORGE_TEST_BOUNDARY") != "container-v1"
            or not Path("/.dockerenv").is_file() or not root
            or Path(root).resolve() != Path("/tmp/leadforge-tests")):
        raise IsolationError("Use scripts/isolated_tests.py; isolated test configuration required")
    Path(root).mkdir(parents=True, exist_ok=True)
    import tempfile
    tempfile.tempdir = root

    def audit(event, args):
        if event == "sqlite3.connect":
            sqlite_target(args[0], root)

    sys.addaudithook(audit)
    # Guard psycopg itself, including direct DBAPI and SQLAlchemy callers.
    import psycopg
    from psycopg.conninfo import conninfo_to_dict
    original = psycopg.Connection.connect.__func__

    def connect(cls, conninfo="", **kwargs):
        parameters = conninfo_to_dict(conninfo)
        parameters.update({k: v for k, v in kwargs.items()
                           if k in {"host", "hostaddr", "dbname", "user", "port"}})
        postgres_target(parameters)
        return original(cls, conninfo, **kwargs)

    psycopg.Connection.connect = classmethod(connect)
    psycopg.connect = psycopg.Connection.connect
    _installed = True


def require_test_boundary():
    install()
    if not os.environ.get("DATABASE_URL") or os.environ.get("LEADFORGE_ENV_FILE"):
        raise IsolationError("Explicit disposable test configuration required")
