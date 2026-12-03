# P2-G2 validation database isolation

Run `python scripts/isolated_tests.py negative`, then `subset`, before `backend`
or `postgres`. Docker Linux engine is required; there is no host-test fallback.
Optional `--artifacts <external-directory>` retains the source inventory and gate
results. GitHub backend/PostgreSQL jobs use the same launcher.

The launcher inventories tracked source and explicit P2-G2/isolation additions.
Private environment files, database files, backups, operator helpers and unrelated
untracked work do not enter the context. Preserved unrelated tracked files use
published HEAD content, not local edits. The source manifest records every input.

Tests run with a read-only container filesystem, no host mounts, no Docker socket,
no capabilities, no host ports and no external network. SQLite data is disposable
tmpfs under `/tmp/leadforge-tests`, outside the source checkout. PostgreSQL uses a
new, labelled container with tmpfs data and no external network; the test process
shares only that container's network namespace. The bootstrap database is
`leadforge_dev`; existing guarded fixtures generate random `leadforge_ci_*`,
`leadforge_test_*`, `leadforge_p1g_*`, `leadforge_p2a_*`, `leadforge_p2b_*` databases.
Trust authentication is confined to this private, unreachable disposable namespace.
The runner stops and removes only its own named containers after each gate.

An image-installed `sitecustomize` fails closed before Python executes if the
container boundary configuration is absent. Canonical test entry points also
require explicit database configuration. Configuration-only subprocesses can
exercise startup diagnostics; connection guards remain installed even when a
test deliberately removes or invalidates `DATABASE_URL`.
SQLite DBAPI audit events normalize decoded URI paths,
relative paths and filesystem aliases and reject targets outside disposable
storage, including the operational filename. Psycopg's synchronous connection
entry points require the disposable identity. These checks cover shared sessions,
direct engines, recorder connections, bootstrap subprocesses and Alembic's
engine. Canonical pytest conftests and CI database gates require the boundary.
Normal production startup does not import or install these hooks.

Python hooks are not a hostile-code security boundary: native clients, a Python
process with site initialization disabled, or modified tests could bypass them.
The separate container/VM filesystem and network boundary protects the host
operational database and forensic evidence even then. This does not claim to
protect against a privileged Docker daemon compromise or operator deliberately
mounting host data. Do not run arbitrary alternate host-side test commands.

Browser and container integration use the existing unique disposable Compose
projects from a sanitized source copy. They never mount the operational checkout
or database. Password browser tests use synthetic mocked HTTP responses.
Security audits may access advisory services but receive no database mounts.

The routing inventory includes `backend/database/session.py`, recorder DBAPI
connections, `alembic/env.py`, backend and PostgreSQL fixtures, bootstrap/recovery
utilities, CI migration provisioning and Compose migration/application services.
Application lifespan logs startup and disposes the engine; it does not initialize
the schema. Operational startup remains stopped during validation.

Operational hash checkpoints are mandatory before/after isolation tests, subset,
backend, PostgreSQL, browser and final reporting. A mismatch stops work without
restoration or automatic rebaselining. The earlier historical discrepancy remains
unresolved; accepted operational baseline is a separate owner decision.
