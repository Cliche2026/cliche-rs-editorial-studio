"""PR 35 — seventh review (2026-12-19): a failing call never says "not saved" while another save of the same search
is still running. SIMULATED; a local HTTP server plays the site. No AI call, no paid service."""
import sys
import threading
import time

import psycopg

from app import db
from app.services import brand_store, product_sources as ps
from tests.test_pr35_review4 import _search
from tests.test_product_sources import web  # noqa: F401 - web is a fixture


def _race(web, monkeypatch, hold_s):
    v, mem, s = _search(web)
    real_record, real_media = brand_store._record, ps.media_hosts_for
    claimed = threading.Event()

    def slow(*a, **k):              # call A: inside its transaction, run_id claimed, not committed yet
        claimed.set()
        time.sleep(hold_s)
        return real_record(*a, **k)

    def media(v_):                  # call B: the database fails before its own save starts
        if threading.current_thread().name == "B" and sys._getframe(1).f_code.co_name == "record":
            raise psycopg.OperationalError("database unavailable")
        return real_media(v_)
    monkeypatch.setattr(brand_store, "_record", slow)
    monkeypatch.setattr(ps, "media_hosts_for", media)
    out = {}
    a = threading.Thread(target=lambda: out.__setitem__("A", brand_store.record(mem, s, v)), name="A")
    a.start()
    assert claimed.wait(10)
    b = threading.Thread(target=lambda: out.__setitem__("B", brand_store.record(mem, s, v)), name="B")
    b.start()
    a.join(30)
    b.join(30)
    return out


def test_a_failing_call_waits_for_the_running_save_and_says_saved(web, monkeypatch):
    out = _race(web, monkeypatch, hold_s=1.5)
    assert out["A"]["saved"] is True and not out["A"].get("already_saved")
    assert out["B"]["saved"] is True and out["B"]["already_saved"]           # never "certainly not saved"
    assert db.val("select count(*) from brand_library_runs") == 1             # the probe left no row


def test_if_the_running_save_takes_too_long_the_answer_is_unknown(web, monkeypatch):
    monkeypatch.setattr(brand_store, "SAVE_WAIT_S", 0.5)
    out = _race(web, monkeypatch, hold_s=2.5)
    assert out["A"]["saved"] is True
    assert out["B"]["saved"] is None and "nije poznat" in out["B"]["error"]
    assert "ništa iz nje nije upisano" not in out["B"]["error"]


def test_the_probe_never_leaves_a_row_and_a_rolled_back_save_is_certain():
    assert brand_store._was_saved("00000000-0000-0000-0000-000000000001") is False
    assert db.val("select count(*) from brand_library_runs") == 0
