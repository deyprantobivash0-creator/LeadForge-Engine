"""Run database validation in disposable Linux containers, never the live checkout.

No host mounts, Docker socket, host network, environment files or database copies
are passed to test containers. Only inventoried source enters the build context.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
UNRELATED = {
    "Dockerfile", "deploy/render/provision.py", "docs/CONFIGURATION.md",
    "docs/RENDER_STAGING.md", "docs/STEP_5F_VERIFICATION.md",
    "_temporary_staging_login.py", "deploy/render/database_identity.py",
    "deploy/render/preflight.py", "docs/STEP_5H_B_REMOTE_VERIFICATION.md",
    "docs/STEP_5H_B_SCHEMA_READINESS_DIAGNOSIS.md", "docs/STEP_5H_B_VERIFICATION.md",
    "package-lock.json", "package.json", "tests/test_render_database_identity.py",
    "tests/test_render_preflight_diagnostics.py",
}


def operational_snapshot(path):
    """Hash a stable regular file, or record confirmed absence; never open SQLite."""
    changed = "STOP: operational database changed during snapshot"
    try:
        initial = path.lstat()
    except FileNotFoundError:
        # A second observation must agree. Other filesystem errors propagate.
        try:
            path.lstat()
        except FileNotFoundError:
            return {"state": "absent", "sha256": None}
        raise RuntimeError(changed)
    if (not stat.S_ISREG(initial.st_mode)
            or getattr(initial, "st_file_attributes", 0) & 0x400):
        raise RuntimeError("STOP: operational database is not a regular file")

    def identity(value):
        return (value.st_dev, value.st_ino, value.st_mode, value.st_size,
                value.st_mtime_ns)

    try:
        with path.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            if identity(opened) != identity(initial):
                raise RuntimeError(changed)
            digest = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
            finished = os.fstat(stream.fileno())
            # Windows may expose different ctime semantics through stat/fstat;
            # compare ctime within each API rather than across the two APIs.
            if (identity(finished) != identity(opened)
                    or finished.st_ctime_ns != opened.st_ctime_ns):
                raise RuntimeError(changed)
        final = path.lstat()
        if (identity(final) != identity(initial)
                or final.st_ctime_ns != initial.st_ctime_ns):
            raise RuntimeError(changed)
    except FileNotFoundError as exc:
        # Once observed present, disappearance is a race, not normal absence.
        raise RuntimeError(changed) from exc
    return {"state": "present", "sha256": digest.hexdigest()}


def stage_source(destination):
    """Tracked files plus explicitly scoped additions; private paths never read."""
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
    additions = [
        "alembic/versions/94d8c0f1a236_sandbox_outreach.py",
        "backend/api/routes/outreach_routes.py", "backend/models/outreach.py",
        "backend/repositories/outreach_repository.py", "backend/schemas/outreach.py",
        "backend/services/outreach_policy.py", "backend/services/outreach_service.py",
        "frontend/src/components/leads/OutreachSandbox.jsx", "frontend/src/services/outreachService.js",
        "frontend/e2e/outreach.spec.js", "docs/v2/P2_G2_SANDBOX_OUTREACH.md",
        "docs/v2/P2_G2_DATABASE_ISOLATION.md",
        "tests/test_follow_up_history_order.py", "tests/test_outreach_api.py",
        "tests/test_outreach_events.py", "tests/test_outreach_sandbox_adapter.py",
        "tests/test_outreach_workflow.py", "tests_postgres/test_outreach_workflow.py",
        "tests/test_outreach_migration.py", "tests_postgres/test_outreach_migration.py",
        "tests_postgres/test_follow_up_history_order.py", "tests/test_database_isolation.py",
        "scripts/database_isolation.py", "scripts/test_sitecustomize.py", "scripts/isolated_tests.py",
    ]
    additions += [p.relative_to(ROOT).as_posix()
                  for p in (ROOT / "backend/integrations/outreach").glob("*.py")]
    hashes = {}
    for name in sorted(set(tracked + additions)):
        if not name:
            continue
        p = Path(name)
        if (p.name.startswith(".env") and p.name != ".env.example"
                or p.suffix.lower() in {".db", ".sqlite", ".sqlite3", ".dump"}
                or any(part in {".git", "backups", "secrets", "node_modules", ".staging-artifacts"} for part in p.parts)):
            continue
        if name in UNRELATED:
            # Retain published source, never inspect private/unrelated local work.
            result = subprocess.run(["git", "show", "HEAD:" + name], cwd=ROOT, capture_output=True)
            if result.returncode:
                continue
            data = result.stdout
        else:
            source = ROOT / name
            if not source.is_file() or source.is_symlink():
                continue
            data = source.read_bytes()
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        hashes[name] = hashlib.sha256(data).hexdigest()
    return hashes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gate", choices=["negative", "subset", "backend", "postgres", "audit"])
    parser.add_argument("--artifacts", type=Path)
    args = parser.parse_args()
    out = args.artifacts or Path(tempfile.mkdtemp(prefix="leadforge-isolated-"))
    out.mkdir(parents=True, exist_ok=True)
    docker = shutil.which("docker.exe") or shutil.which("docker")
    if not docker:
        raise RuntimeError("Docker Linux engine required; no host-test fallback")
    # Never reuse a directory that might contain files absent from the manifest.
    context = Path(tempfile.mkdtemp(prefix="source-", dir=out))
    (out / "source-directory.json").write_text(json.dumps(str(context)))
    hashes = stage_source(context)
    # The application image's context excludes validation scripts. This context
    # was already explicitly inventoried and contains no private database files.
    (context / "Dockerfile.isolation.dockerignore").write_text(".git\n")
    (out / "source-manifest.json").write_text(json.dumps(hashes, indent=2))
    image = "leadforge-isolated:" + hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()[:16]
    recipe = '''FROM python:3.12.14-slim-bookworm@sha256:392307d22300de8b5986851a12d9176dfc0fc073e65bf6523ebd7dcbeb23564e
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements*.txt ./
RUN pip install --no-cache-dir -r requirements-dev.txt -r requirements-ci.txt && pip check
COPY . /app
RUN cp scripts/test_sitecustomize.py /usr/local/lib/python3.12/site-packages/sitecustomize.py
USER 10001:10001
'''
    (context / "Dockerfile.isolation").write_text(recipe)
    operational = ROOT / "leadforge.db"
    before = operational_snapshot(operational)
    def run(command, **kwargs):
        return subprocess.run([docker, *command], check=True, **kwargs)
    names = []
    try:
        run(["build", "-f", str(context / "Dockerfile.isolation"), "-t", image, str(context)])
        network = "none"
        env = ["-e", "LEADFORGE_TEST_BOUNDARY=container-v1", "-e", "LEADFORGE_TEST_ROOT=/tmp/leadforge-tests",
               "-e", "PYTHONPATH=/isolation:/app", "-e", "DATABASE_URL=sqlite:///:memory:",
               "-e", "AI_PROVIDER=mock", "-e", "ENVIRONMENT=development", "-e", "LEADFORGE_CI=1",
               "-e", "LEADFORGE_REQUIRE_NO_SKIPS=1", "-e", "TMPDIR=/tmp/leadforge-tests",
               "-e", "XDG_CACHE_HOME=/tmp/leadforge-tests/cache"]
        if args.gate == "postgres":
            pg = "leadforge-isolated-pg-" + uuid4().hex[:12]
            names.append(pg)
            run(["run", "-d", "--name", pg, "--label", "leadforge.isolation=container-v1", "--network", "none",
                 "--tmpfs", "/var/lib/postgresql/data", "-e", "POSTGRES_USER=leadforge_dev",
                 "-e", "POSTGRES_DB=leadforge_dev", "-e", "POSTGRES_HOST_AUTH_METHOD=trust",
                 "postgres:16.15", "-c", "port=55432"])
            for _ in range(60):
                ready = subprocess.run([docker, "exec", pg, "pg_isready", "-h", "127.0.0.1", "-p", "55432"], capture_output=True)
                if ready.returncode == 0:
                    break
                time.sleep(1)
            else:
                raise RuntimeError("Disposable PostgreSQL unavailable")
            network = "container:" + pg
            env += ["-e", "LEADFORGE_POSTGRES_ADMIN_URL=postgresql+psycopg://leadforge_dev@127.0.0.1:55432/leadforge_dev"]
        commands = {
            "negative": ["python", "-m", "pytest", "-p", "scripts.ci_pytest", "-q", "tests/test_database_isolation.py"],
            "subset": ["python", "-m", "pytest", "-p", "scripts.ci_pytest", "-q", "tests/test_outreach_workflow.py", "tests/test_follow_up_history_order.py", "tests/test_outreach_api.py", "tests/test_outreach_migration.py"],
            "backend": ["python", "scripts/ci.py", "backend"],
            "postgres": ["python", "scripts/ci.py", "postgres"],
            "audit": ["python", "-m", "pip_audit", "--progress-spinner", "off"],
        }
        name = "leadforge-isolated-test-" + uuid4().hex[:12]
        names.insert(0, name)
        # Audits need advisory-network access but still have no host data mounts.
        if args.gate == "audit":
            network = "bridge"
        command = ["run", "--name", name, "--label", "leadforge.isolation=container-v1", "--read-only",
                   "--cap-drop=ALL", "--security-opt=no-new-privileges", "--network", network,
                   "--tmpfs", "/tmp:rw,nosuid,nodev,size=2147483648,mode=1777", *env, image, *commands[args.gate]]
        result = subprocess.run([docker, *command])
        (out / (args.gate + "-result.json")).write_text(json.dumps({"exit_code": result.returncode,
            "image": image, "network": network, "host_mounts": [], "source_sha256": hashes,
            "operational_hash_before": before["sha256"]}, indent=2))
        if result.returncode:
            raise RuntimeError("Isolated gate failed; inspect output")
    finally:
        for name in names:
            subprocess.run([docker, "stop", "--time", "30", name], capture_output=True)
            subprocess.run([docker, "rm", name], capture_output=True)
        after = operational_snapshot(operational)
        (out / (args.gate + "-preservation.json")).write_text(json.dumps({"before": before, "after": after}))
        if after != before:
            raise RuntimeError("STOP: operational database changed")


if __name__ == "__main__":
    main()
