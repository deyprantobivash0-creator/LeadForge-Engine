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


@pytest.fixture
def synthetic_database(tmp_path):
    path = tmp_path / "synthetic.sqlite"
    with sqlite3.connect(str(path)) as db:
        db.execute("CREATE TABLE fixture (value INTEGER)")
        db.execute("INSERT INTO fixture VALUES (17)")
    return path


# The child invokes the real main() and preservation code. Only Docker/source
# plumbing is mocked: no container, migration or customer database is touched.
PRESERVATION_LAUNCH = r'''
from pathlib import Path
import errno, json, subprocess, sys
from scripts import isolated_tests as launcher

root, seed, artifacts = map(Path, sys.argv[1:4])
scenario, gate = sys.argv[4:6]
operational = root / "leadforge.db"
launcher.ROOT = root
launcher.stage_source = lambda destination: {}
launcher.shutil.which = lambda name: "mock-docker"
original_open = Path.open
finished = False
calls = []

def guarded_open(self, *args, **kwargs):
    mode = args[0] if args else kwargs.get("mode", "r")
    if self == operational and mode == "rb":
        if scenario == "unreadable" or (scenario == "final_unreadable" and finished):
            raise PermissionError("synthetic permission denial")
        if scenario == "io_error":
            raise OSError(errno.EIO, "synthetic I/O failure")
        if scenario == "disappearing":
            self.unlink()
    return original_open(self, *args, **kwargs)

Path.open = guarded_open

def docker(args, **kwargs):
    global finished
    calls.append(args)
    if "--read-only" in args:
        finished = True
        if scenario == "created":
            operational.write_bytes(seed.read_bytes())
        elif scenario == "deleted":
            operational.unlink()
        elif scenario == "modified":
            with operational.open("ab") as stream:
                stream.write(b"synthetic mutation")
    return subprocess.CompletedProcess(args, 0)

launcher.subprocess.run = docker
sys.argv = ["isolated_tests.py", gate, "--artifacts", str(artifacts)]
launcher.main()
print(json.dumps({"mock_docker_calls": len(calls), "gate": gate}))
'''


@pytest.mark.parametrize("gate", ["backend", "postgres"])
@pytest.mark.parametrize("scenario", [
    "absent", "unchanged", "created", "deleted", "modified", "unreadable",
    "directory", "io_error", "disappearing", "final_unreadable",
])
def test_launcher_presence_preservation(tmp_path, synthetic_database, gate, scenario):
    import hashlib
    import json
    import subprocess
    import sys

    root = tmp_path / "checkout"
    root.mkdir()
    operational = root / "leadforge.db"
    artifacts = tmp_path / "evidence"
    if scenario == "directory":
        operational.mkdir()
    elif scenario not in {"absent", "created"}:
        operational.write_bytes(synthetic_database.read_bytes())
    original = hashlib.sha256(synthetic_database.read_bytes()).hexdigest()
    result = subprocess.run([sys.executable, "-B", "-c", PRESERVATION_LAUNCH,
                             str(root), str(synthetic_database), str(artifacts),
                             scenario, gate], capture_output=True, text=True,
                            cwd=Path(__file__).resolve().parents[1])
    if scenario in {"absent", "unchanged"}:
        assert result.returncode == 0, result.stderr
        report = json.loads((artifacts / (gate + "-preservation.json")).read_text())
        expected = {"state": "absent", "sha256": None} if scenario == "absent" else {
            "state": "present", "sha256": original}
        assert report == {"before": expected, "after": expected}
        if scenario == "absent":
            assert not operational.exists()
        else:
            assert hashlib.sha256(operational.read_bytes()).hexdigest() == original
    else:
        assert result.returncode != 0
        reason = {
            "created": "STOP: operational database changed",
            "deleted": "STOP: operational database changed",
            "modified": "STOP: operational database changed",
            "unreadable": "PermissionError: synthetic permission denial",
            "final_unreadable": "PermissionError: synthetic permission denial",
            "directory": "not a regular file",
            "io_error": "synthetic I/O failure",
            "disappearing": "changed during snapshot",
        }[scenario]
        assert reason in result.stderr
        if scenario in {"created", "deleted", "modified"}:
            report = json.loads((artifacts / (gate + "-preservation.json")).read_text())
            assert report["before"] != report["after"]
        if scenario in {"unreadable", "directory", "io_error", "disappearing"}:
            assert not (artifacts / (gate + "-result.json")).exists()


@pytest.mark.parametrize("kind", ["symlink", "fifo", "reparse"])
def test_snapshot_rejects_invalid_file_type(tmp_path, monkeypatch, kind):
    import stat
    from types import SimpleNamespace
    from scripts.isolated_tests import operational_snapshot
    alias = tmp_path / "alias.sqlite"
    original = Path.lstat
    mode = stat.S_IFLNK if kind == "symlink" else stat.S_IFIFO if kind == "fifo" else stat.S_IFREG
    metadata = SimpleNamespace(st_mode=mode, st_file_attributes=0x400 if kind == "reparse" else 0)
    monkeypatch.setattr(Path, "lstat", lambda self: metadata if self == alias else original(self))
    with pytest.raises(RuntimeError, match="not a regular file"):
        operational_snapshot(alias)


def test_snapshot_detects_appearance_during_absence_check(tmp_path, monkeypatch):
    from scripts.isolated_tests import operational_snapshot
    path = tmp_path / "appearing.sqlite"
    original = Path.lstat
    calls = 0

    def appeared(self):
        nonlocal calls
        if self == path:
            calls += 1
            if calls == 1:
                raise FileNotFoundError("synthetic absence")
            path.write_bytes(b"synthetic new file")
        return original(self)

    monkeypatch.setattr(Path, "lstat", appeared)
    with pytest.raises(RuntimeError, match="changed during snapshot"):
        operational_snapshot(path)


def test_snapshot_detects_mutation_during_capture(synthetic_database, monkeypatch):
    from scripts import isolated_tests as launcher
    original = launcher.os.fstat
    calls = 0

    def changed(fd):
        nonlocal calls
        calls += 1
        if calls == 2:
            with synthetic_database.open("ab") as stream:
                stream.write(b"synthetic concurrent mutation")
        return original(fd)

    monkeypatch.setattr(launcher.os, "fstat", changed)
    with pytest.raises(RuntimeError, match="changed during snapshot"):
        launcher.operational_snapshot(synthetic_database)
