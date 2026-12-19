"""PR 35 — fifth review (2026-12-19): the photo test keeps all three save outcomes; one save uses one connection.

SIMULATED: a local HTTP server plays the site; nothing leaves the machine. No AI call, no paid service."""
import json
import threading
import time

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app import db
from app.config import get_settings
from app.services import brand_store, photo_test, storage
from tests.test_pr35_brand_library import _login, c
from tests.test_pr35_review4 import _search
from tests.test_product_sources import SITES, _article, web  # noqa: F401 - web is a fixture


def _run_test(u, monkeypatch, outcome):
    SITES["lancome.test"] = {"/sr/genifique": (403, "text/html", b"Access Denied")}
    prods = [{"brand": "Lancôme", "name": "Advanced Génifique", "url": u("lancome.test", "/sr/genifique"), "link_ok": True}]
    aid, _v = _article(u, prods, body="Lancôme Advanced Génifique.")
    if outcome is not None:
        monkeypatch.setattr(brand_store, "record", lambda *a, **k: outcome)
    rep = photo_test.run(aid)
    stored = json.loads(storage.read(photo_test._path(aid)).decode())
    shown = c.get(f"/api/articles/{aid}/photo-test", headers=_login("owner@test.rs")).json()
    return rep, stored, shown


@pytest.mark.parametrize("outcome,state", [
    (None, "sacuvano"),
    ({"checks": 0, "pages": 0, "sources": 0, "saved": False, "error": "nije sačuvala; ništa iz nje nije upisano"}, "nije_sacuvano"),
    ({"checks": 0, "pages": 0, "sources": 0, "saved": None, "error": "ishod upisa nije poznat"}, "nepoznato"),
])
def test_the_stored_and_shown_report_keeps_the_save_outcome(web, monkeypatch, outcome, state):
    rep, stored, shown = _run_test(web, monkeypatch, outcome)
    for r in (rep, stored, shown):
        lib = r["library"]
        assert lib["save_state"] == state and lib["saved"] == {"sacuvano": True, "nije_sacuvano": False, "nepoznato": None}[state]
        if state == "nepoznato":
            assert "nije poznat" in lib["error"] and "ništa" not in lib["error"]


def test_parallel_saves_work_with_a_pool_of_one_connection(web, monkeypatch):
    """Each save holds exactly ONE pool connection: with a pool of one, parallel saves of the same search queue up
    and finish at once. With the 5cd9e9d code a repeated save asked for a second connection while holding the only
    one: it waited the whole pool timeout (5 s here, 30 s in production) and was rescued only by the retry path."""
    v, mem, s = _search(web)
    small = ConnectionPool(get_settings().database_url, min_size=1, max_size=1, timeout=5,
                           kwargs={"row_factory": dict_row, "autocommit": False}, open=True)
    monkeypatch.setattr(db, "_pool", small)
    out, errors = [], []

    def save():
        try:
            out.append(brand_store.record(mem, s, v))
        except Exception as e:  # noqa: BLE001
            errors.append(e)
    t = [threading.Thread(target=save) for _ in range(4)]
    started = time.monotonic()
    [x.start() for x in t]
    [x.join(30) for x in t]
    took = time.monotonic() - started
    small.close()
    assert took < 4, f"čekanje na vezu iz pool-a ({took:.1f} s)"
    assert not errors and len(out) == 4 and all(o["saved"] is True for o in out)
    assert sum(1 for o in out if not o.get("already_saved")) == 1 and "error" not in str(out)
    assert all(o["checks"] == out[0]["checks"] for o in out)
