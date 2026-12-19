"""PR 35 — sixth review (2026-12-19): the database fails before the save, or while reading an existing save.

SIMULATED failures; a local HTTP server plays the site. No AI call, no paid service."""
import sys

import psycopg

from app import db
from app.services import brand_store, photo_test, product_sources as ps
from tests.test_pr35_review4 import _lose_answer_once, _search
from tests.test_product_sources import SITES, _article, web  # noqa: F401 - web is a fixture


def _media_down_in_record(monkeypatch):
    real = ps.media_hosts_for

    def media(v):
        if sys._getframe(1).f_code.co_name == "record":      # only the library save meets the outage
            raise psycopg.OperationalError("connection pool exhausted / database unavailable")
        return real(v)
    monkeypatch.setattr(ps, "media_hosts_for", media)


def test_database_down_before_the_save_is_reported_never_raised(web, monkeypatch):
    v, mem, s = _search(web)
    _media_down_in_record(monkeypatch)
    monkeypatch.setattr(brand_store, "_was_saved", lambda run_id: None)      # and it can't be asked either
    out = brand_store.record(mem, s, v)                                         # no exception reaches Nina
    assert out["saved"] is None and "nije ni započet" in out["error"] and "nije poznat" in out["error"]
    assert "ništa iz nje nije upisano" not in out["error"]


def test_database_back_for_the_check_gives_a_certain_answer(web, monkeypatch):
    v, mem, s = _search(web)
    _media_down_in_record(monkeypatch)
    out = brand_store.record(mem, s, v)                    # never saved before: certainly nothing written
    assert out["saved"] is False and "ništa iz nje nije upisano" in out["error"]
    monkeypatch.undo()
    assert brand_store.record(mem, s, v)["saved"] is True  # saved now
    _media_down_in_record(monkeypatch)
    again = brand_store.record(mem, s, v)                  # an outage on a later call: it IS saved, never "nothing"
    assert again["saved"] is True and again["already_saved"]


def test_saved_but_the_counts_cannot_be_read(web, monkeypatch):
    v, mem, s = _search(web)
    _lose_answer_once(monkeypatch)                         # committed, answer lost -> _was_saved() says True
    real_one = db.one

    def one(sql, params=None, conn=None):
        if "from brand_library_runs where run_id" in sql and "exists" not in sql:
            raise psycopg.OperationalError("database unavailable")
        return real_one(sql, params, conn)
    monkeypatch.setattr(db, "one", one)
    out = brand_store.record(mem, s, v)
    assert out["saved"] is True and out["already_saved"] and out["checks"] is None
    assert "sačuvana" in out["error"] and "nije upisano" not in out["error"]


def test_the_photo_test_report_shows_an_outage_honestly(web, monkeypatch):
    u = web
    SITES["lancome.test"] = {"/sr/genifique": (403, "text/html", b"Access Denied")}
    prods = [{"brand": "Lancôme", "name": "Advanced Génifique", "url": u("lancome.test", "/sr/genifique"), "link_ok": True}]
    aid, _v = _article(u, prods, body="Lancôme Advanced Génifique.")
    _media_down_in_record(monkeypatch)
    monkeypatch.setattr(brand_store, "_was_saved", lambda run_id: None)
    rep = photo_test.run(aid)                              # the test finishes; its report tells the truth
    lib = rep["library"]
    assert lib["save_state"] == "nepoznato" and lib["saved"] is None and "nije poznat" in lib["error"]
    assert rep["products"] and db.val("select count(*) from source_checks") == 0
