"""Isolated test fixtures. Each test gets its own PostgreSQL schema."""
import os
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from social import domain as d
from social.install import SCHEMAS

@pytest.fixture
def env(monkeypatch):
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("Requires PostgreSQL QA database")
    schema = "domain_qa_" + uuid4().hex
    with psycopg.connect(url, autocommit=True) as setup:
        if (
            not setup.execute("SELECT current_database()")
            .fetchone()[0]
            .endswith(("_qa", "_test"))
        ):
            pytest.skip("Requires explicit QA database")
        setup.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    pool = ConnectionPool(
        url,
        min_size=1,
        max_size=12,
        open=True,
        kwargs={"row_factory": dict_row, "options": f"-c search_path={schema}"},
    )
    try:
        with pool.connection() as c:
            for name in SCHEMAS:
                c.execute(
                    (Path(__file__).resolve().parents[1] / "social" / f"{name}.sql").read_text()
                )
            ws = c.execute(
                "INSERT INTO workspaces(name) VALUES('QA') RETURNING id"
            ).fetchone()
        monkeypatch.setattr(d, "connect", pool.connection)
        who = {"workspace_id": ws["id"], "user_id": 5, "role": "admin"}
        persona = d.create_persona(d.PersonaIn(name="QA persona"), who)
        pr = d.create_profile(
            who, d.ProfileIn(persona_id=persona["id"], platform="medium", handle="qa")
        )
        yield who, persona["id"], pr["id"], pool
    finally:
        pool.close()
        with psycopg.connect(url, autocommit=True) as setup:
            setup.execute(
                sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema))
            )
