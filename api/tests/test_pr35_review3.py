"""PR 35 — third review of the owner (2026-12-18, points 1-5 and identifier kinds).

SIMULATED: the "sites" are a local HTTP server on 127.0.0.1 (tests/test_product_sources.web); every made-up name
resolves there, nothing leaves the machine. No AI call, no paid service."""
import json

import psycopg
import pytest

from app import db
from app.migrate import MIG_DIR, migrate
from app.services import brand_library as bl
from app.services import brand_store, images, photo_checks, photo_test, product_sources as ps, storage
from tests.conftest import TEST_DB
from tests.test_pr35_brand_library import _login, c
from tests.test_product_sources import SEEN, SITES, _article, _page, html_, web  # noqa: F401 - web is a fixture


def _prod_search(u, prods, body="Vichy Minéral 89."):
    aid, v = _article(u, prods, body=body)
    v["article_id"] = aid
    mem = brand_store.load(v, "produkcija")
    return aid, v, mem


def _open(mem, v, product, budget, url, role="Miličin link proizvoda"):
    s = ps.ProductSearch(product, v, ps.media_hosts_for(v), lambda c_, d: None, memory=mem)
    s.net = ps.BudgetView(budget, None)
    s.net.gate = s._gate
    s._open(url, role)
    return s


# ------------------------------------------------------------------ 1. 503 + Retry-After, from the HTTP answer to the pause
def test_503_retry_after_from_the_answer_to_a_real_pause(web):
    u = web
    ten_days = 10 * 86400
    SITES["vichy.test"] = {"/m89": (503, "text/html", b"Odrzavanje", {"Retry-After": str(ten_days)}),
                           "/other": html_(_page("Vichy Minéral 89", "/m/m89.jpg"))}
    p = {"brand": "Vichy", "name": "Minéral 89", "url": u("vichy.test", "/m89"), "link_ok": True}
    aid, v, mem = _prod_search(u, [p])
    budget = ps.production_budget()
    s = _open(mem, v, p, budget, u("vichy.test", "/m89"))
    assert "vichy.test/m89" in SEEN               # the request really reached the (local) site
    assert "vratio 503" in s.attempts[-1]["result"] and f"Retry-After: {ten_days} s" in s.attempts[-1]["result"]
    # in the same search the host is not asked again (no other page, no robots.txt)
    asked = len(SEEN)
    s._open(u("vichy.test", "/other"), "druga stranica")
    assert len(SEEN) == asked and "tražio da sačekamo" in s.attempts[-1]["result"]
    saved = brand_store.record(mem, [s], v)
    assert saved["saved"] is True
    row = db.one("select * from source_checks where outcome = 'greska_servera'")
    assert row["http_status"] == 503 and row["retry_after_s"] == ten_days and row["pause_level"] == "domen"
    # the wait the server asked for, never the shorter default (1 day for a first server error)
    assert (row["pause_until"] - row["created_at"]).total_seconds() >= ten_days - 5
    nxt = brand_store.load(v, "produkcija")
    assert nxt.paused(u("vichy.test", "/other")) and nxt.paused(u("vichy.test", "/m89"))
    # the next search sends nothing to that host
    asked = len(SEEN)
    s2 = _open(nxt, v, p, ps.production_budget(), u("vichy.test", "/other"))
    assert len(SEEN) == asked and "privremeno nedostupan" in s2.attempts[-1]["result"]


def test_503_after_a_redirect_pauses_the_host_that_answered(web):
    u = web
    SITES["vichy.test"] = {"/go": (302, "text/html", u("cdn-vichy.test", "/m89").encode())}
    SITES["cdn-vichy.test"] = {"/m89": (503, "text/html", b"", {"Retry-After": "7200"})}
    p = {"brand": "Vichy", "name": "Minéral 89", "url": u("vichy.test", "/go"), "link_ok": True}
    aid, v, mem = _prod_search(u, [p])
    s = _open(mem, v, p, ps.production_budget(), u("vichy.test", "/go"))
    brand_store.record(mem, [s], v)
    row = db.one("select pause_key, pause_level from source_checks where outcome = 'greska_servera'")
    assert row["pause_level"] == "domen" and row["pause_key"] == "cdn-vichy.test"


def test_a_429_on_robots_txt_is_a_wait_not_permission(web):
    u = web
    SITES["vichy.test"] = {"/robots.txt": (429, "text/plain", b"", {"Retry-After": "3600"}),
                           "/m89": html_(_page("Vichy Minéral 89", "/m/m89.jpg"))}
    p = {"brand": "Vichy", "name": "Minéral 89", "url": u("vichy.test", "/m89"), "link_ok": True}
    aid, v, mem = _prod_search(u, [p])
    s = _open(mem, v, p, ps.production_budget(), u("vichy.test", "/m89"))
    assert "vichy.test/robots.txt" in SEEN and "vichy.test/m89" not in SEEN and s.attempts[-1]["ok"] is False
    brand_store.record(mem, [s], v)
    row = db.one("select outcome, pause_level, pause_until - created_at as d from source_checks where outcome = 'robots'")
    assert row["pause_level"] == "domen" and row["d"].total_seconds() >= 86400 - 5   # at least the day; never earlier


def test_pause_for_honours_retry_after_on_every_wait_outcome():
    assert bl.pause_for("domen", "greska_servera", retry_after=30 * 86400) == 30 * 86400
    assert bl.pause_for("domen", "greska_servera", retry_after=60) == 86400          # never shorter than its own rule
    assert bl.pause_for("domen", "robots", robots_unreadable=True, retry_after=5 * 86400) == 5 * 86400
    assert bl.pause_for("domen", "previse_zahteva", retry_after=400 * 86400) == 400 * 86400


# ------------------------------------------------------------------ 2. a cached result is checked against THIS product's gate
def test_a_cached_result_never_reaches_a_product_whose_source_is_rejected(web):
    u = web
    SITES["vichy.test"] = {"/go": (302, "text/html", u("bad-shop.test", "/m89").encode())}
    SITES["bad-shop.test"] = {"/m89": html_(_page("Vichy Minéral 89", "/m/m89.jpg"))}
    budget = ps.Budget(requests=20, max_bytes=5_000_000, seconds=30, per_request=5)
    allowed = lambda url: None                                                       # noqa: E731
    rejected = lambda url: (ps.GATE_STOP + "odbijen izvor") if "bad-shop.test" in url else None  # noqa: E731
    body, _, final = budget.get(u("vichy.test", "/go"), "text/html", 100_000, gate=allowed)   # product 1 fills the cache
    assert "bad-shop.test" in final and body
    asked, hits = len(SEEN), budget.cache_hits
    with pytest.raises(images.ImageRejected, match="odbijen izvor"):   # product 2: the same address, via the cache
        budget.get(u("vichy.test", "/go"), "text/html", 100_000, gate=rejected)
    with pytest.raises(images.ImageRejected, match="odbijen izvor"):   # and the final address itself
        budget.get(u("bad-shop.test", "/m89"), "text/html", 100_000, gate=rejected)
    assert len(SEEN) == asked and budget.cache_hits == hits              # nothing sent, nothing given from the cache
    assert budget.get(u("vichy.test", "/go"), "text/html", 100_000, gate=allowed)[2] == final   # product 1 still may


def test_two_brands_share_a_page_and_only_one_rejected_the_shop(web):
    u = web
    SITES["beauty-hub.test"] = {"/go": (302, "text/html", u("shop.test", "/serumi").encode())}
    SITES["shop.test"] = {"/serumi": html_(_page("Vichy Minéral 89 i La Roche-Posay Hyalu B5", "/m/s.jpg"))}
    a = brand_store.ensure_brand("La Roche-Posay")
    b = brand_store.ensure_brand("Vichy")
    s = brand_store.upsert_source(b["id"], "shop.test", "", kind="prodavac", trust="otkriven", country="", origins=["nina"], article_id=None)
    db.exec("update brand_sources set trust_status = 'odbijen', owner_edited = true where id = %s", [s["id"]])
    p1 = {"brand": "La Roche-Posay", "name": "Hyalu B5"}
    p2 = {"brand": "Vichy", "name": "Minéral 89"}
    v = {"extra": {"products": [p1, p2]}}
    mem = brand_store.load(v, "produkcija")
    budget = ps.production_budget()
    s1 = _open(mem, v, p1, budget, u("beauty-hub.test", "/go"), "link iz teksta")
    assert "shop.test/serumi" in SEEN and s1.attempts[-1]["final_url"].endswith("/serumi") and a   # the cache is filled
    asked = len(SEEN)
    s2 = _open(mem, v, p2, budget, u("beauty-hub.test", "/go"), "link iz teksta")
    assert s2.attempts[-1]["ok"] is False and "odbila" in s2.attempts[-1]["result"] and len(SEEN) == asked
    assert not [x for x in s2.usable if "shop.test" in (x.get("page_url") or "")]


# ------------------------------------------------------------------ 3. a failed save is reported, and a retry never doubles
def _one_check_search(u):
    SITES["vichy.test"] = {"/m89": (403, "text/html", b"Access Denied")}
    p = {"brand": "Vichy", "name": "Minéral 89", "url": u("vichy.test", "/m89"), "link_ok": True}
    aid, v, mem = _prod_search(u, [p])
    return v, mem, _open(mem, v, p, ps.production_budget(), u("vichy.test", "/m89"))


def test_a_rolled_back_save_says_so_with_zero_counts(web, monkeypatch):
    v, mem, s = _one_check_search(web)
    real = brand_store._record

    def half(cn, memory, searches, vv, done, **kw):
        real(cn, memory, searches, vv, done, **kw)    # writes checks, a page, a source ... then fails
        raise RuntimeError("disk pun https://x.example/a?token=s3cr3t")
    monkeypatch.setattr(brand_store, "_record", half)
    out = brand_store.record(mem, [s], v)
    assert out["saved"] is False and out["checks"] == out["pages"] == out["sources"] == 0
    assert "nije sačuvala" in out["error"] and "s3cr3t" not in out["error"]
    assert db.val("select count(*) from source_checks") == 0 and db.val("select count(*) from brand_sources") == 0
    assert db.val("select count(*) from brands") == 0     # the brand made inside the transaction is gone too


def test_a_short_database_error_is_retried_once_and_never_doubles(web, monkeypatch):
    v, mem, s = _one_check_search(web)
    real = brand_store._record
    calls = []

    def flaky(cn, memory, searches, vv, done, **kw):
        calls.append(1)
        real(cn, memory, searches, vv, done, **kw)
        if len(calls) == 1:
            raise psycopg.errors.SerializationFailure("simulirano")
    monkeypatch.setattr(brand_store, "_record", flaky)
    out = brand_store.record(mem, [s], v)
    assert out["saved"] is True and len(calls) == 2
    n = db.val("select count(*) from source_checks")
    fails = db.val("select fail_count from brand_sources where host = 'vichy.test'")
    # saving the same search again (e.g. the answer of the first commit was lost): nothing is written twice
    again = brand_store.record(mem, [s], v)
    assert again["saved"] and again.get("already_saved")
    assert db.val("select count(*) from source_checks") == n
    assert db.val("select fail_count from brand_sources where host = 'vichy.test'") == fails


def test_a_failed_save_is_shown_in_the_photo_test_report(web, monkeypatch):
    u = web
    SITES["lancome.test"] = {"/sr/genifique": (403, "text/html", b"Access Denied")}
    prods = [{"brand": "Lancôme", "name": "Advanced Génifique", "url": u("lancome.test", "/sr/genifique"), "link_ok": True}]
    aid, v = _article(u, prods, body="Lancôme Advanced Génifique.")
    monkeypatch.setattr(brand_store, "_record", lambda *a: (_ for _ in ()).throw(RuntimeError("baza")))
    rep = photo_test.run(aid)
    assert rep["library"]["saved"] is False and rep["library"]["test_rows"] == 0 and rep["library"]["error"]
    assert db.val("select count(*) from source_checks") == 0


# ------------------------------------------------------------------ 4. migration 027 through the real migration runner
def _admin_db_url():
    return f"postgresql://postgres@/{TEST_DB}?host=/tmp/pg"


def test_027_stops_on_an_unknown_rule_and_changes_nothing_through_the_runner():
    b = brand_store.ensure_brand("Volvo")
    db.exec("""insert into brand_product_pages(brand_id, url, host, product_name, product_norm)
               values (%s, 'https://volvo.example/rs/xc90', 'volvo.example', 'XC90', 'volvoxc90')""", [b["id"]])
    db.exec("alter table brand_product_pages add constraint by_hand unique (brand_id, host, product_norm)")
    db.exec("delete from schema_migrations where version = '027_brand_library_upgrade'")
    try:
        with pytest.raises(psycopg.Error, match="by_hand"):
            migrate(_admin_db_url())
        assert not db.val("select exists(select 1 from schema_migrations where version = '027_brand_library_upgrade')")
        assert db.val("select count(*) from pg_constraint where conname = 'by_hand'") == 1      # nothing removed
        assert db.val("select count(*) from brand_product_pages") == 1                          # no row lost
        assert db.val("select count(*) from pg_constraint where conname = 'brand_product_pages_identity'") == 1
    finally:
        db.exec("alter table brand_product_pages drop constraint if exists by_hand")
        migrate(_admin_db_url())          # after the decision: the same file runs and is recorded
    assert db.val("select exists(select 1 from schema_migrations where version = '027_brand_library_upgrade')")


def test_027_stops_on_a_column_of_the_wrong_type():
    up = (MIG_DIR / "027_brand_library_upgrade.sql").read_text()
    db.exec("alter table brand_product_pages alter column id_key type varchar(5) using left(id_key, 5)")
    try:
        with pytest.raises(psycopg.Error, match="neočekivan tip"):
            with db.tx() as cn:
                cn.execute(up)
    finally:
        db.exec("alter table brand_product_pages alter column id_key type text")


def test_027_upgrades_known_earlier_forms_through_the_runner():
    b = brand_store.ensure_brand("Volvo")
    with db.tx() as cn:   # the first draft (713a8c4)
        cn.execute("""alter table brand_product_pages drop constraint brand_product_pages_identity;
                      alter table brand_product_pages drop column id_key, drop column variant_key, drop column volume;
                      alter table brand_product_pages add constraint brand_product_pages_brand_id_url_key unique (brand_id, url);
                      alter table source_checks drop column run_id;
                      alter table source_checks alter column retry_after_s type int;""")
        cn.execute("""insert into brand_product_pages(brand_id, url, host, product_name, product_norm)
                      values (%s, 'https://volvo.example/rs/xc90', 'volvo.example', 'XC90', 'volvoxc90')""", [b["id"]])
        cn.execute("delete from schema_migrations where version = '027_brand_library_upgrade'")
    assert migrate(_admin_db_url()) == ["027_brand_library_upgrade"]
    assert migrate(_admin_db_url()) == []
    assert db.val("select count(*) from brand_product_pages") == 1
    assert [r["conname"] for r in db.all("select conname from pg_constraint where conrelid = 'brand_product_pages'::regclass and contype = 'u'")] \
        == ["brand_product_pages_identity"]


# ------------------------------------------------------------------ 5. no secret address in the stored report, screen or log
SECRET_PATH = "/download/token/AbC123xYz789QwE456rTy012/genifique"
SECRET_QUERY = "?X-Amz-Signature=sig0123456789&token=tok987654&id=7"


def test_the_stored_photo_test_report_holds_no_secret(web):
    u = web
    SITES["lancome.test"] = {SECRET_PATH + SECRET_QUERY: html_(_page("Lancôme Advanced Génifique",
                                                                     "/m/genifique.jpg?X-Amz-Signature=imgsig555"))}
    SITES["shop.test"] = {"/s/9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08/genifique":
                          (403, "text/html", b"Access Denied")}
    prods = [{"brand": "Lancôme", "name": "Advanced Génifique", "url": u("lancome.test", SECRET_PATH + SECRET_QUERY), "link_ok": True,
              "fallback_urls": [u("shop.test", "/s/9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08/genifique")]}]
    aid, v = _article(u, prods, body="Lancôme Advanced Génifique.")
    rep = photo_test.run(aid)
    stored = storage.read(photo_test._path(aid)).decode()
    shown = json.dumps(c.get(f"/api/articles/{aid}/photo-test", headers=_login("owner@test.rs")).json(), ensure_ascii=False)
    checks = str(db.all("select * from source_checks"))
    for blob in (stored, shown, json.dumps(rep, ensure_ascii=False, default=str), checks):
        for secret in ("AbC123xYz789QwE456rTy012", "sig0123456789", "tok987654", "imgsig555", "9f86d081884c7d659a2feaa0c55ad015"):
            assert secret not in blob, secret
    assert "lancome.test" in stored          # the address is still there, only its secret parts are masked
    assert rep["products"][0]["library"]["order"], "the library order log is in the report"


def test_safe_url_drops_credentials_and_masks_path_secrets():
    s = photo_checks.safe_url("https://user:pass@cdn.example/download/token/AbC123xYz789QwE456rTy012/p.jpg?sig=1&id=7")
    assert "user" not in s and "pass" not in s and "AbC123xYz789QwE456rTy012" not in s and "id=7" in s
    assert photo_checks.safe_url("https://www.lancome.example/advanced-genifique-serum-30ml") == \
        "https://www.lancome.example/advanced-genifique-serum-30ml"
    assert "tok" not in photo_checks.scrub_text("greška: Bearer tokabcdefghijklmn i token=tok12345")


# ------------------------------------------------------------------ identifier kinds: no conflict is not proof
def _g(url, ids):
    return {"url": url, "host": bl.host_of(url), "product_name": "Advanced Génifique", "product_norm": bl.product_norm("Lancôme", "Advanced Génifique"),
            "variant": "30 ml", "variant_key": "30ml", "volume": "30ml", "identifiers": ids, "found_via": "test"}


def test_a_gtin_only_and_an_mpn_only_record_stay_apart():
    b = brand_store.ensure_brand("Lancôme")
    url = "https://lancome.example/genifique"
    g = brand_store.upsert_page(b["id"], None, _g(url, {"gtin13": "3614273069540"}), article_id=None, success=True)
    m = brand_store.upsert_page(b["id"], None, _g(url, {"mpn": "LC-123"}), article_id=None, success=True)
    n = brand_store.upsert_page(b["id"], None, _g(url, {}), article_id=None)
    assert len({g["id"], m["id"], n["id"]}) == 3
    # a record that shows BOTH (the GTIN and the MPN) joins the row it shares a value with, never makes them one
    both = brand_store.upsert_page(b["id"], None, _g(url, {"gtin13": "3614273069540", "mpn": "LC-123"}), article_id=None)
    assert both["id"] == g["id"] and db.val("select count(*) from brand_product_pages where url = %s", [url]) == 3
    assert bl.same_identity({}, {}) and not bl.same_identity({"gtin": {"1"}}, {"mpn": {"a"}})


def test_a_page_known_only_by_another_kind_of_identifier_gets_no_success_bonus():
    b = brand_store.ensure_brand("Lancôme")
    url = "https://lancome.example/genifique-mpn"
    brand_store.upsert_page(b["id"], None, _g(url, {"mpn": "LC-123"}), article_id=None, success=True)
    mem = brand_store.load({"extra": {"products": [{"brand": "Lancôme", "name": "x"}]}})
    mine = {"brand": "Lancôme", "name": "Advanced Génifique", "size": "30 ml", "gtin13": "3614273069540"}
    pages = mem.extra_pages(mine, {"extra": {}})
    assert [(x[0], x[2]) for x in pages] == [(url, "biblioteka")] and "nije potvrđen" in pages[0][1]
    same = {**mine, "mpn": "lc-123"}
    assert [x[2] for x in mem.extra_pages(same, {"extra": {}})] == ["biblioteka_uspesna"]
