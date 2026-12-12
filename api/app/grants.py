"""Rights of the API's own database user (review 2, finding 9). Run after migrations by the database owner.

The API connects as `studio_app`: it may read and write rows and call the rule functions, but it owns no table,
so it cannot disable triggers, change rules or truncate the audit log; it is not a superuser, so it cannot switch
triggers off with session_replication_role either. RLS stays on for Supabase roles; studio_app bypasses it.
Idempotent; does nothing until `bash deploy/studio.sh secure-db` has created the role.
Usage: python -m app.grants [role]
"""
import sys

import psycopg
from psycopg import sql

from .config import get_settings

APP_ROLE = "studio_app"


def grant(database_url: str | None = None, role: str = APP_ROLE) -> bool:
    url = database_url or get_settings().database_url
    with psycopg.connect(url, autocommit=True) as conn:
        if not conn.execute("select 1 from pg_roles where rolname = %s", [role]).fetchone():
            return False
        r, dbname = sql.Identifier(role), sql.Identifier(conn.info.dbname)
        for stmt in (
            "grant connect on database {db} to {r}",
            "grant usage on schema public to {r}",
            "grant select, insert, update, delete on all tables in schema public to {r}",
            "grant usage, select, update on all sequences in schema public to {r}",
            "grant execute on all functions in schema public to {r}",
            # tables, sequences and functions that later migrations add
            "alter default privileges in schema public grant select, insert, update, delete on tables to {r}",
            "alter default privileges in schema public grant usage, select, update on sequences to {r}",
            "alter default privileges in schema public grant execute on functions to {r}",
            # the rules tables are read-only for the API (the reset bug once emptied one)
            "revoke insert, update, delete on pipeline_transitions, schema_migrations from {r}",
            "revoke truncate on all tables in schema public from {r}",
        ):
            conn.execute(sql.SQL(stmt).format(r=r, db=dbname))
    return True


if __name__ == "__main__":
    ok = grant(role=sys.argv[1] if len(sys.argv) > 1 else APP_ROLE)
    print("grants:", "applied" if ok else f"role {APP_ROLE} does not exist yet (run: bash deploy/studio.sh secure-db)")
