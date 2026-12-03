"""Run the populated upgrade proof on an independently disposable database."""
from uuid import uuid4

import psycopg
from psycopg import sql
import pytest
from sqlalchemy.engine import make_url

from tests.test_outreach_migration import test_populated_p2f_upgrade_preserves_rows_and_refuses_evidence_loss


@pytest.fixture
def migration_url(pg_database):
    url = make_url(pg_database["url"])
    name = "leadforge_test_" + uuid4().hex[:12]
    parameters = dict(host=url.host, port=url.port, user=url.username,
                      password=url.password, dbname="leadforge_dev")
    with psycopg.connect(**parameters, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        yield url.set(database=name).render_as_string(hide_password=False)
    finally:
        with psycopg.connect(**parameters, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
