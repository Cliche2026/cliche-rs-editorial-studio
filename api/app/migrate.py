"""Apply SQL migrations in db/migrations in order. Usage: python -m app.migrate"""
from pathlib import Path

import psycopg

from .config import get_settings

MIG_DIR = Path(__file__).resolve().parents[2] / "db" / "migrations"


def migrate(database_url: str | None = None) -> list[str]:
    url = database_url or get_settings().database_url
    applied: list[str] = []
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("create table if not exists schema_migrations (version text primary key, applied_at timestamptz not null default now())")
        done = {r[0] for r in conn.execute("select version from schema_migrations").fetchall()}
        for f in sorted(MIG_DIR.glob("*.sql")):
            if f.stem in done:
                continue
            with conn.transaction():
                conn.execute(f.read_text())
                conn.execute("insert into schema_migrations(version) values (%s) on conflict do nothing", [f.stem])
            applied.append(f.stem)
    return applied


if __name__ == "__main__":
    print("applied:", migrate() or "nothing new")
