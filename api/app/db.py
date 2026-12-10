"""Thin database layer over psycopg 3 (plain SQL, dict rows)."""
from contextlib import contextmanager
from typing import Any, Iterator

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb, JsonbDumper, set_json_dumps
from psycopg_pool import ConnectionPool

from .config import get_settings

import json as _json

set_json_dumps(lambda o: _json.dumps(o, default=str, ensure_ascii=False))
psycopg.adapters.register_dumper(dict, JsonbDumper)   # dict params always go to jsonb

_pool: ConnectionPool | None = None


def pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(get_settings().database_url, min_size=1, max_size=10,
                               kwargs={"row_factory": dict_row, "autocommit": False}, open=True)
    return _pool


def reset_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
    _pool = None


@contextmanager
def tx() -> Iterator[psycopg.Connection]:
    """One transaction; commits on success, rolls back on error."""
    with pool().connection() as conn:
        with conn.transaction():
            yield conn


def _wrap(v: Any) -> Any:
    """dicts and lists of objects go to jsonb; lists of scalars stay Postgres arrays.
    Pass Jsonb(...) explicitly for an empty list bound to a jsonb column."""
    if isinstance(v, dict):
        return Jsonb(v)
    if isinstance(v, list) and any(isinstance(x, (dict, list)) for x in v):
        return Jsonb(v)
    return v


def _adapt(params: Any) -> Any:
    if params is None:
        return None
    if isinstance(params, dict):
        return {k: _wrap(v) for k, v in params.items()}
    return [_wrap(v) for v in params]


def all(sql: str, params: Any = None, conn: psycopg.Connection | None = None) -> list[dict]:
    if conn is not None:
        return conn.execute(sql, _adapt(params)).fetchall()
    with tx() as c:
        return c.execute(sql, _adapt(params)).fetchall()


def one(sql: str, params: Any = None, conn: psycopg.Connection | None = None) -> dict | None:
    rows = all(sql, params, conn)
    return rows[0] if rows else None


def val(sql: str, params: Any = None, conn: psycopg.Connection | None = None) -> Any:
    r = one(sql, params, conn)
    return next(iter(r.values())) if r else None


def exec(sql: str, params: Any = None, conn: psycopg.Connection | None = None) -> int:
    if conn is not None:
        return conn.execute(sql, _adapt(params)).rowcount
    with tx() as c:
        return c.execute(sql, _adapt(params)).rowcount


def setting(key: str, default: Any = None, conn: psycopg.Connection | None = None) -> Any:
    r = one("select value from settings where key = %s", [key], conn)
    return r["value"] if r else default


def set_setting(key: str, value: Any, user_id: str | None = None, conn: psycopg.Connection | None = None) -> None:
    exec("""insert into settings(key, value, updated_by) values (%s, %s, %s)
            on conflict (key) do update set value = excluded.value, updated_by = excluded.updated_by, updated_at = now()""",
         [key, Jsonb(value), user_id], conn)


def audit(actor_kind: str, actor_id: str | None, action: str, entity: str | None = None,
          entity_id: str | None = None, details: dict | None = None, conn: psycopg.Connection | None = None) -> None:
    exec("insert into audit_logs(actor_kind, actor_id, action, entity, entity_id, details) values (%s,%s,%s,%s,%s,%s)",
         [actor_kind, actor_id, action, entity, str(entity_id) if entity_id else None, Jsonb(details or {})], conn)


def notify(title: str, body: str = "", level: str = "info", link: str | None = None,
           conn: psycopg.Connection | None = None) -> None:
    exec("insert into notifications(level, title, body, link) values (%s,%s,%s,%s)", [level, title, body, link], conn)
