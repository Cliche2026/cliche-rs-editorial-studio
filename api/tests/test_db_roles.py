"""Review 2, finding 9: the API's own database user cannot switch the rules off."""
import os

import psycopg
import pytest

from app.grants import grant

ADMIN = os.environ["DATABASE_URL"]
APP = ADMIN.replace("postgresql://postgres@", "postgresql://studio_app@")


@pytest.fixture(scope="module")
def app_conn():
    with psycopg.connect(ADMIN, autocommit=True) as c:
        if not c.execute("select 1 from pg_roles where rolname = 'studio_app'").fetchone():
            c.execute("create role studio_app login nosuperuser nocreatedb nocreaterole bypassrls")
    assert grant(ADMIN)
    with psycopg.connect(APP, autocommit=True) as c:
        yield c


def test_app_user_works_with_rows_and_rule_functions(app_conn):
    assert app_conn.execute("select count(*) from articles").fetchone()[0] >= 0
    app_conn.execute("select article_publish_hash(gen_random_uuid())")
    app_conn.execute("insert into notifications(title) values ('uloga test')")
    app_conn.execute("select pg_advisory_xact_lock(1)")


@pytest.mark.parametrize("stmt", [
    "alter table publications disable trigger all",
    "alter table articles disable trigger articles_state_guard_t",
    "set session_replication_role = replica",
    "drop trigger publications_guard_t on publications",
    "create or replace function claim_publication_job(p_job uuid, p_worker text) returns jsonb language sql as $$ select '{}'::jsonb $$",
    "truncate audit_logs",
    "delete from pipeline_transitions",
    "insert into pipeline_transitions values ('planned', 'published')",
    "alter role studio_app superuser",
])
def test_app_user_cannot_touch_the_rules(app_conn, stmt):
    with pytest.raises(psycopg.Error):
        app_conn.execute(stmt)


def test_app_user_cannot_write_publications_directly(app_conn):
    with pytest.raises(psycopg.Error):
        app_conn.execute("""insert into publications(job_id, channel, content_type, content_key, content_hash, mode)
                            values (gen_random_uuid(), 'website', 'article', 'x', 'y', 'live')""")
