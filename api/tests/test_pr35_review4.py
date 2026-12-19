"""PR 35 — fourth review of the owner (2026-12-19): atomic re-save, photo Retry-After, parallel pauses.

SIMULATED: a local HTTP server on 127.0.0.1 plays the sites; nothing leaves the machine. No AI call, no paid service."""
import threading
from contextlib import contextmanager

import psycopg
import pytest

from app import db
from app.migrate import migrate
from app.services import brand_library as bl
from app.services import brand_store, product_sources as ps
from tests.conftest import TEST_DB
from tests.test_pr35_brand_library import _login, c
from tests.test_product_sources import SEEN, SITES, _article, _page, html_, web  # noqa: F401 - web is a fixture


def _search(u):
    SITES["vichy.test"] = {"/m89": (403, "text/html", b"Access Denied")}
    p = {"brand": "Vichy", "name": "Minéral 89", "url": u("vichy.test", "/m89"), "link_ok": True}
    aid, v = _article(u, [p], body="Vichy Minéral 89.")
    v["article_id"] = aid
    mem = brand_store.load(v, "produkcija")
    s = ps.search_many([p], v, ps.media_hosts_for(v), ps.production_budget(), lambda c_, d: None, workers=1, memory=mem)
    return v, mem, s


def _totals():
    return (db.val("select count(*) from source_checks"), db.val("select coalesce(sum(fail_count), 0) from brand_sources"),
            db.val("select count(*) from brand_library_runs"))


# ------------------------------------------------------------------ 1. migration state
def test_027_brings_the_run_table_and_run_id_through_the_runner():
    assert migrate(f"postgresql://postgres@/{TEST_DB}?host=/tmp/pg") == []      # nothing pending after the suite's own run
    assert db.val("select to_regclass('public.brand_library_runs') is not null")
    assert db.val("select count(*) from information_schema.columns where table_name = 'source_checks' and column_name = 'run_id'") == 1


# ------------------------------------------------------------------ 2. re-saving one search is atomic
def test_two_parallel_saves_of_one_search_write_it_once(web, monkeypatch):
    v, mem, s = _search(web)
    real = brand_store._record
    gate = threading.Barrier(2)

    def slow(cn, memory, searches, vv, done, **kw):
        real(cn, memory, searches, vv, done, **kw)
        threading.Event().wait(0.4)              # both saves are inside their transactions at the same time
    monkeypatch.setattr(brand_store, "_record", slow)
    out: list[dict] = []

    def save():
        gate.wait()
        out.append(brand_store.record(mem, s, v))
    t = [threading.Thread(target=save) for _ in range(2)]
    [x.start() for x in t]
    [x.join() for x in t]
    assert all(o["saved"] is True for o in out) and sum(1 for o in out if o.get("already_saved")) == 1
    checks, fails, runs = _totals()
    assert runs == 1 and fails == 1 and checks == out[0]["checks"] == out[1]["checks"] >= 1


def _lose_answer_once(monkeypatch, *, ask_fails=False):
    """The commit reaches the database, then the connection drops before the answer (once)."""
    real_tx = db.tx
    real_record = brand_store._record
    state = {"n": 0, "depth": 0, "armed": False}

    def arming(*a, **k):                 # the save's own transaction is the one whose answer gets lost
        state["armed"] = True
        return real_record(*a, **k)
    monkeypatch.setattr(brand_store, "_record", arming)

    @contextmanager
    def tx():
        state["depth"] += 1
        try:
            with real_tx() as conn:
                yield conn
        finally:
            state["depth"] -= 1
        if state["depth"] == 0 and state["armed"]:   # the outer transaction of the save: committed now
            state["armed"] = False
            state["n"] += 1
            if state["n"] == 1:
                raise psycopg.OperationalError("server closed the connection unexpectedly")
    monkeypatch.setattr(db, "tx", tx)
    if ask_fails:
        monkeypatch.setattr(brand_store, "_was_saved", lambda run_id: None)


def test_a_lost_answer_after_a_real_commit_is_saved_and_never_doubled(web, monkeypatch):
    v, mem, s = _search(web)
    _lose_answer_once(monkeypatch)
    first = brand_store.record(mem, s, v)
    assert first["saved"] is True and first.get("already_saved") and first["checks"] >= 1
    before = _totals()
    again = brand_store.record(mem, s, v)
    assert again["saved"] is True and again.get("already_saved") and _totals() == before


def test_an_unknown_outcome_is_never_reported_as_nothing_written(web, monkeypatch):
    v, mem, s = _search(web)
    _lose_answer_once(monkeypatch, ask_fails=True)
    out = brand_store.record(mem, s, v)
    assert out["saved"] is None and "nije poznat" in out["error"] and "ništa iz nje nije upisano" not in out["error"]
    before = _totals()                       # it WAS written; saving again later changes nothing
    monkeypatch.undo()
    assert brand_store.record(mem, s, v).get("already_saved") and _totals() == before


def test_a_search_with_no_check_is_saved_once_too():
    mem = brand_store.load({"extra": {"products": []}}, "produkcija")
    assert brand_store.record(mem, [], {"extra": {"products": []}})["saved"] is True
    assert brand_store.record(mem, [], {"extra": {"products": []}}).get("already_saved")
    assert db.val("select count(*) from brand_library_runs") == 1 and db.val("select count(*) from source_checks") == 0


# ------------------------------------------------------------------ 3. Retry-After on photos, after a redirect
def test_a_photo_429_after_a_redirect_pauses_the_answering_domain_for_the_next_search(web):
    u = web
    five_days = 5 * 86400
    SITES["vichy.test"] = {"/m89": html_(_page("Vichy Minéral 89", u("img-vichy.test", "/p/m89.jpg")))}
    SITES["img-vichy.test"] = {"/p/m89.jpg": (302, "text/html", u("cdn-photos.test", "/m89.jpg").encode())}
    SITES["cdn-photos.test"] = {"/m89.jpg": (429, "text/html", b"", {"Retry-After": str(five_days)})}
    p = {"brand": "Vichy", "name": "Minéral 89", "url": u("vichy.test", "/m89"), "link_ok": True}
    aid, v = _article(u, [p], body="Vichy Minéral 89.")
    v["article_id"] = aid
    mem = brand_store.load(v, "produkcija")
    s = ps.search_many([p], v, ps.media_hosts_for(v), ps.production_budget(), ps.production_prepare, workers=1, memory=mem)
    assert "cdn-photos.test/m89.jpg" in SEEN                 # the photo request really reached the (local) CDN
    assert brand_store.record(mem, s, v)["saved"] is True
    row = db.one("select * from source_checks where level = 'fotografija' and outcome = 'previse_zahteva'")
    assert row["pause_level"] == "domen" and row["pause_key"] == "cdn-photos.test" and row["retry_after_s"] == five_days
    assert (row["pause_until"] - row["created_at"]).total_seconds() >= five_days - 5
    nxt = brand_store.load(v, "produkcija")
    assert nxt.paused(u("cdn-photos.test", "/other.jpg"), photo=True)
    asked = len(SEEN)       # the next search sends nothing to that CDN
    ps.search_many([p], v, ps.media_hosts_for(v), ps.production_budget(), ps.production_prepare, workers=1, memory=nxt)
    assert not [x for x in SEEN[asked:] if x.startswith("cdn-photos.test")]


def _photo_wait(v, mem, url, code, seconds):
    s = ps.ProductSearch({"brand": "Vichy", "name": "Minéral 89"}, v, set(), lambda c_, d: None, memory=mem)
    s.rejected.append({"stage": "preuzimanje", "image_url": url,
                       "reason": f"{bl.host_of(url)} je vratio {code} (sajt odbija automatsko preuzimanje) Retry-After: {seconds} s"})
    return s


def test_a_later_shorter_wait_never_shortens_a_longer_running_pause():
    v = {"extra": {"products": [{"brand": "Vichy", "name": "Minéral 89"}]}}
    # two requests to one CDN that were already running in parallel: the 10-day answer is saved first, the 1-hour last
    m1 = brand_store.load(v, "produkcija")
    m2 = brand_store.load(v, "produkcija")
    brand_store.record(m1, [_photo_wait(v, m1, "https://cdn.example/a.jpg", 503, 10 * 86400)], v)
    brand_store.record(m2, [_photo_wait(v, m2, "https://cdn.example/b.jpg", 429, 3600)], v)
    assert db.val("select count(*) from source_checks where pause_key = 'cdn.example'") == 2
    p = brand_store.load(v, "produkcija").paused("https://cdn.example/c.jpg", photo=True)
    assert p and (p["until"] - db.val("select now()")).total_seconds() > 9 * 86400
    # the screen shows the same longest pause, and "Probaj ponovo" can't lift a wait the site asked for
    own = _login("owner@test.rs")
    b = brand_store.ensure_brand("Vichy")
    src = brand_store.upsert_source(b["id"], "cdn.example", "", kind="prodavac", trust="otkriven", country="", origins=["nina"], article_id=None)
    view = c.get(f"/api/brands/{b['id']}", headers=own).json()
    shown = next(x for x in view["sources"] if x["id"] == str(src["id"]))["pause"]
    assert shown and shown["until"] > db.val("select (now() + interval '9 days')::text")[:10]
    assert c.post(f"/api/brand-sources/{src['id']}/retry", json={"reason": "probaj"}, headers=own).status_code == 409
    assert brand_store.load(v, "produkcija").paused("https://cdn.example/c.jpg", photo=True)


def test_a_manual_retry_still_ends_an_ordinary_pause():
    v = {"extra": {"products": [{"brand": "Vichy", "name": "Minéral 89"}]}}
    key = bl.pause_key("stranica", "https://shop.example/m89")
    db.exec("""insert into source_checks(mode, url, host, level, outcome, pause_level, pause_key, pause_until, created_at)
               values ('produkcija', 'https://shop.example/m89', 'shop.example', 'stranica', 'odbijeno', 'stranica', %s,
                       now() + interval '7 days', now() - interval '1 hour')""", [key])
    assert brand_store.load(v, "produkcija").paused("https://shop.example/m89")
    db.exec("""insert into source_checks(mode, url, host, level, outcome, pause_level, pause_key)
               values ('produkcija', 'https://shop.example/m89', 'shop.example', 'stranica', 'rucno', 'stranica', %s)""", [key])
    assert not brand_store.load(v, "produkcija").paused("https://shop.example/m89")
