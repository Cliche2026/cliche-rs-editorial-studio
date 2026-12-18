"""PR 35 (owner 2026-12-18): Cliché Brand & Media Library — Nina's lasting memory of brands and photo sources.

SIMULATED: brand sites are the local test web server of test_product_sources (hosts like lancome.test answer from this
machine); Milica's search results are saved outputs in the test database. No test opens the real internet, makes an AI
call or uses a paid service."""
from datetime import datetime, timedelta, timezone

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from app import db
from app.main import app
from app.migrate import MIG_DIR
from app.reset_content import reset
from app.services import brand_library as bl
from app.services import brand_store, images, photo_test, product_sources as ps, webget
from tests.test_product_sources import SEEN, SITES, _article, _page, html_, web  # noqa: F401 - web is a fixture

c = TestClient(app)


def _login(email):
    if email == "owner@test.rs":      # other modules turn 2FA on for the seeded owner; a second owner here
        email = "owner.brands@test.rs"
        if not db.one("select 1 from app_users where email = %s", [email]):
            from app.security import hash_password
            db.exec("insert into app_users(email, name, password_hash, role) values (%s, 'Vlasnica 2', %s, 'owner')",
                    [email, hash_password("Lozinka-123")])
    r = c.post("/api/auth/login", json={"email": email, "password": "Lozinka-123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture
def no_network(monkeypatch):
    """The first fill and the harvest never open an address."""
    def refuse(*a, **k):
        raise AssertionError("mreža nije dozvoljena u ovom koraku")
    monkeypatch.setattr(webget, "get", refuse)
    monkeypatch.setattr(images, "_get", refuse)


def _writer_run(output: dict) -> str:
    agent = db.val("select id from agents where key = 'content_writer'")
    return db.val("insert into agent_runs(agent_id, trigger, status, output) values (%s, 'workflow', 'succeeded', %s) returning id",
                  [agent, Jsonb(output)])


def _web_sources(n_media=60, n_dupes=40) -> list[str]:
    urls = []
    urls += [f"https://www.vogue.com/article/serum-{i}" for i in range(n_media // 2)]
    urls += [f"https://www.blic.rs/lepota/{i}" for i in range(n_media // 2)]
    urls += ["https://www.lancome-usa.com/skincare/advanced-genifique-serum.html?utm_source=x",
             "https://www.lancome.fr/soin/advanced-genifique-serum",
             "https://www.lancome.fr/", "https://www.clarins.com/double-serum",
             "https://www.vichy.rs/mineral-89", "https://press.loreal.com/lancome-genifique",
             "https://www.dm.rs/lancome-advanced-genifique-serum-p123456",       # a shop page that names the product
             "https://www.dm.rs/kategorija/serumi",                              # a shop page that does not: dropped
             "https://www.random-blog.example/top-serumi"]                       # unknown, names nothing: dropped
    urls += ["https://www.lancome.fr/soin/advanced-genifique-serum#reviews"] * n_dupes
    while len(urls) < 200:
        urls.append(f"https://www.noizz.rs/x/{len(urls)}")
    return urls[:200]


BEAUTY = [{"brand": "Lancôme", "name": "Advanced Génifique serum", "url": "https://www.lancome-usa.com/skincare/advanced-genifique-serum.html", "link_ok": True},
          {"brand": "Clarins", "name": "Double Serum", "url": "https://www.clarins.com/double-serum", "link_ok": True},
          {"brand": "Vichy", "name": "Minéral 89", "link_ok": False, "url_removed": "https://www.vichy.rs/mineral-89"}]


# ------------------------------------------------------------------ names and duplicates
def test_one_brand_whatever_the_spelling():
    assert bl.norm("Lancôme") == bl.norm("Lancome") == bl.norm("LANCÔME") == "lancome"
    assert bl.norm("L’Oréal Paris") == bl.norm("L'Oreal Paris") == bl.norm("l oreal paris") == "lorealparis"
    assert bl.norm("Mercedes-Benz") == bl.norm("Mercedes Benz") == "mercedesbenz"
    assert bl.norm("Estée Lauder") == "esteelauder"
    # the same company is not the same brand
    assert len({bl.norm(x) for x in ("L'Oréal Paris", "Lancôme", "Vichy", "La Roche-Posay")}) == 4


def test_alternative_names_resolve_to_one_profile():
    a = brand_store.ensure_brand("Lancome")
    b = brand_store.ensure_brand("Lancôme")
    m1 = brand_store.ensure_brand("Mercedes-Benz")
    m2 = brand_store.ensure_brand("Mercedes")          # a known other name of the same brand
    assert a["id"] == b["id"] and m1["id"] == m2["id"]
    assert db.one("select name from brands where id = %s", [a["id"]])["name"] == "Lancôme"   # pilot spelling
    assert db.val("select count(*) from brands") == 2
    lo = brand_store.ensure_brand("L'Oréal Paris")
    vi = brand_store.ensure_brand("Vichy")
    assert lo["id"] != vi["id"] != a["id"]


def test_the_database_refuses_two_brands_with_one_name():
    brand_store.ensure_brand("Clarins")
    with pytest.raises(psycopg.Error):
        db.exec("insert into brands(name, norm_name, alias_norms) values ('Clarins Paris', 'clarinsparis', '{clarins}')")


# ------------------------------------------------------------------ Milica's saved search (no network, no AI)
def test_milicas_200_addresses_are_classified_locally_without_opening_them(no_network):
    v = {"extra": {"products": BEAUTY}, "sources": [], "body_md": ""}
    h = bl.harvest(v, [{"products": BEAUTY, "_web": {"searches": 6, "sources": _web_sources()}}], [])
    st = h["stats"]
    assert st["milica_urls"] == 200 and st["milica_unique"] < 200          # duplicates and #anchors counted once
    assert st["milica_media"] >= 60                                         # media sites never become sources
    hosts = {(s["brand"], s["host"]): s for s in h["sources"]}
    assert ("lancome", "lancome.fr") in hosts and hosts[("lancome", "lancome.fr")]["country"] == "fr"
    assert hosts[("lancome", "lancome.fr")]["kind"] == "regionalni" and hosts[("lancome", "lancome.fr")]["trust"] == "verovatan"
    assert hosts[("lancome", "lancome-usa.com")]["country"] == "us"
    assert ("lancome", "dm.rs") in hosts and hosts[("lancome", "dm.rs")]["kind"] == "prodavac"
    assert hosts[("lancome", "dm.rs")]["trust"] == "otkriven"
    assert not any(s["host"] in ("vogue.com", "blic.rs", "noizz.rs", "random-blog.example") for s in h["sources"])
    # a brand's name in a host is only "verovatan", never "potvrdjen"
    assert all(s["trust"] != "potvrdjen" for s in h["sources"])
    # product pages: the addresses that name the product, tracking parameters removed
    urls = {g["url"] for g in h["pages"]}
    assert "https://www.lancome.fr/soin/advanced-genifique-serum" in urls
    assert "https://www.lancome-usa.com/skincare/advanced-genifique-serum.html" in urls
    assert not any("utm_" in u for u in urls)
    assert st["milica_kept"] >= 5 and st["milica_kept"] < 20


def test_milicas_search_results_reach_ninas_search_without_a_new_search():
    v = {"extra": {"products": BEAUTY[:1]}, "sources": [], "body_md": ""}
    mem = bl.SearchMemory("produkcija", web_sources=_web_sources())
    pages = mem.extra_pages(BEAUTY[0], v)
    assert ("https://www.lancome.fr/soin/advanced-genifique-serum",
            "stranica iz Miličinog istraživanja (već plaćeno, bez nove pretrage)", "milicina_pretraga") in pages
    assert not any("vogue" in u or "dm.rs/kategorija" in u for u, _, _ in pages)


# ------------------------------------------------------------------ trust and rights are separate
def test_confirmed_source_is_not_confirmed_rights(no_network):
    own, adm = _login("owner@test.rs"), _login("admin@test.rs")
    b = brand_store.ensure_brand("Clarins")
    s = brand_store.upsert_source(b["id"], "clarins.com", "", kind="zvanicni", trust="verovatan", country="", origins=["nina"], article_id=None)
    assert c.patch(f"/api/brand-sources/{s['id']}", json={"trust_status": "potvrdjen"}, headers=adm).status_code == 403
    r = c.patch(f"/api/brand-sources/{s['id']}", json={"trust_status": "potvrdjen", "reason": "zvanični sajt"}, headers=own)
    assert r.status_code == 200 and r.json()["trust_status"] == "potvrdjen" and r.json()["rights_status"] == "nepoznato"
    # rights: owner only, with type and evidence; a success never sets them
    assert c.patch(f"/api/brand-sources/{s['id']}/rights", json={"rights_status": "potvrdjeno"}, headers=own).status_code == 400
    assert c.patch(f"/api/brand-sources/{s['id']}/rights", json={"rights_status": "potvrdjeno", "license_type": "press uslovi",
                                                                "evidence_url": "https://press.clarins.com/terms"}, headers=adm).status_code == 403
    r = c.patch(f"/api/brand-sources/{s['id']}/rights", json={
        "rights_status": "potvrdjeno", "license_type": "press uslovi", "evidence_url": "https://press.clarins.com/terms",
        "scope": "press fotografije proizvoda", "credit_required": "Foto: Clarins", "platforms": ["portal", "instagram"],
        "uses": ["urednicka"]}, headers=own)
    assert r.status_code == 200 and r.json()["rights"]["platforms"] == ["portal", "instagram"]
    # another source of the same brand keeps unknown rights
    s2 = brand_store.upsert_source(b["id"], "clarins.fr", "", kind="regionalni", trust="verovatan", country="fr", origins=["nina"], article_id=None)
    assert s2["rights_status"] == "nepoznato"
    assert db.val("select count(*) from audit_logs where action in ('brand_source.edit', 'brand_source.rights')") >= 2


def test_rejected_source_never_comes_back_and_is_not_opened():
    b = brand_store.ensure_brand("Vichy")
    s = brand_store.upsert_source(b["id"], "vichy-shop.example", "", kind="prodavac", trust="otkriven", country="", origins=["nina"], article_id=None)
    db.exec("update brand_sources set trust_status = 'odbijen', owner_edited = true where id = %s", [s["id"]])
    s = brand_store.upsert_source(b["id"], "vichy-shop.example", "", kind="prodavac", trust="verovatan", country="",
                                  origins=["milicina_pretraga"], article_id=None)
    assert s["trust_status"] == "odbijen"
    mem = bl.SearchMemory("produkcija", brands={"vichy": b}, sources=[{**s, "brand_norm": "vichy"}])
    assert mem.kind_override("https://vichy-shop.example/mineral-89", "Vichy") == "odbijen"
    order, log = bl.rank_queue(mem, {"brand": "Vichy", "name": "Minéral 89"}, {"extra": {}},
                               [("https://vichy-shop.example/mineral-89", "Miličin link za proizvod")])
    assert order == [] and log[0]["skipped"].startswith("vlasnica je odbila")


def test_hreflang_confirms_only_from_an_owner_confirmed_site():
    html = ('<link rel="alternate" hreflang="fr-fr" href="https://www.lancome.fr/">'
            '<link rel="alternate" hreflang="en-us" href="https://www.lancome-usa.com/">'
            '<link rel="alternate" hreflang="x" href="https://www.other-brand.com/">')
    base = {"brand_norm": "lancome", "host": "lancome.co.uk", "path_prefix": "", "kind": "regionalni", "trust_status": "potvrdjen"}
    mem = bl.SearchMemory(sources=[{**base, "trust_method": "izbor_zemalja"}])
    mem.observe_page("https://www.lancome.co.uk/x", html, "Lancôme")
    assert mem.observed == []                               # a site confirmed automatically confirms nothing further
    mem = bl.SearchMemory(sources=[{**base, "trust_method": "vlasnica"}])
    mem.observe_page("https://www.lancome.co.uk/x", html, "Lancôme")
    assert {o["host"] for o in mem.observed} == {"lancome.fr", "lancome-usa.com"}


# ------------------------------------------------------------------ pauses
def test_one_403_page_pauses_that_page_not_the_domain():
    one = {"/rs/proizvodi": {"https://x.rs/rs/proizvodi/a"}}
    assert bl.escalate(one, "/rs/proizvodi") == "stranica"
    assert bl.escalate({"/rs/proizvodi": {"https://x.rs/rs/proizvodi/a", "https://x.rs/rs/proizvodi/b"}}, "/rs/proizvodi") == "sekcija"
    two = {"/rs/proizvodi": {"https://x.rs/rs/proizvodi/a", "https://x.rs/rs/proizvodi/b"}, "/rs/press": {"https://x.rs/rs/press/c"}}
    assert bl.escalate(two, "/rs/press") == "stranica"     # two pages of another section never reach this one
    three = {**two, "/rs/karijera": {"https://x.rs/rs/karijera/d"}}
    assert bl.escalate(three, "/rs/karijera") == "domen"
    assert bl.pause_for("stranica", "nije_pronadjeno") == 30 * bl.DAY
    assert bl.pause_for("domen", "nije_pronadjeno") is None            # a 404 concerns the address only
    assert bl.pause_for("domen", "previse_zahteva", retry_after=120) == 120   # Retry-After honoured
    assert bl.pause_for("stranica", "odbijeno", streak=1) == 7 * bl.DAY
    assert bl.pause_for("stranica", "odbijeno", streak=9) == 90 * bl.DAY      # never longer than 90 days
    assert bl.pause_for("stranica", "robots") is None                         # robots.txt is checked live, every time
    assert bl.outcome_of("x.rs je vratio 429 (sajt odbija automatsko preuzimanje) Retry-After: 120 s") == ("previse_zahteva", 429, 120)


def test_pauses_end_by_themselves():
    now = datetime.now(timezone.utc)
    mem = bl.SearchMemory(pauses={"lancome-usa.com": {"until": now + timedelta(days=3), "level": "domen", "outcome": "odbijeno", "note": "403"},
                                  "old.example": {"until": now - timedelta(minutes=1), "level": "domen", "outcome": "odbijeno", "note": ""}})
    assert mem.paused("https://www.lancome-usa.com/any/page")["level"] == "domen"
    assert mem.paused("https://old.example/page") is None


def test_production_403_on_one_page_pauses_only_that_page(web):
    u = web
    SITES["lancome.test"] = {"/sr/genifique": (403, "text/html", b"Access Denied"),
                             "/sr/other": html_(_page("Lancôme", "/m/x.jpg"))}
    prods = [{"brand": "Lancôme", "name": "Advanced Génifique", "url": u("lancome.test", "/sr/genifique"), "link_ok": True}]
    aid, v = _article(u, prods, body="Lancôme Advanced Génifique.")
    v["article_id"] = aid
    mem = brand_store.load(v, "produkcija")
    s = ps.search_many([prods[0]], v, ps.media_hosts_for(v), ps.production_budget(), lambda c_, d: None, workers=1, memory=mem)
    brand_store.record(mem, s, v)
    rows = db.all("select level, outcome, pause_level, pause_key, pause_until from source_checks where outcome = 'odbijeno'")
    assert rows and all(r["pause_level"] == "stranica" for r in rows)
    mem2 = brand_store.load(v, "produkcija")
    assert mem2.paused(u("lancome.test", "/sr/genifique")) and not mem2.paused(u("lancome.test", "/sr/other"))


# ------------------------------------------------------------------ pages that worked are remembered
def test_a_product_page_that_worked_is_tried_first_next_time(web):
    u = web
    SITES["clarins.test"] = {"/rs/double-serum": html_(_page("Clarins Double Serum", "/m/double-serum.jpg")),
                             "/rs/kategorija": html_(_page("Serumi", "/m/banner.jpg"))}
    prod = {"brand": "Clarins", "name": "Double Serum", "url": u("clarins.test", "/rs/double-serum"), "link_ok": True}
    aid, v = _article(u, [prod], body="Clarins Double Serum.")
    v["article_id"] = aid
    mem = brand_store.load(v, "produkcija")
    s = ps.search_many([prod], v, ps.media_hosts_for(v), ps.production_budget(), lambda c_, d: None, workers=1, memory=mem)
    assert s[0].good()
    brand_store.record(mem, s, v)
    page = db.one("select * from brand_product_pages where url = %s", [u("clarins.test", "/rs/double-serum")])
    assert page["status"] == "uspesna" and page["success_count"] == 1 and page["max_width"] == 1600
    src = db.one("select * from brand_sources where host = 'clarins.test'")
    assert src["success_count"] == 1 and src["trust_status"] == "verovatan"     # success is not confirmation
    # a later text about the same product, whose link points elsewhere: the page that worked comes first
    prod2 = {**prod, "url": u("clarins.test", "/rs/kategorija")}
    aid2, v2 = _article(u, [prod2], body="Clarins Double Serum.")
    v2["article_id"] = aid2
    mem2 = brand_store.load(v2, "produkcija")
    order, log = bl.rank_queue(mem2, prod2, v2, ps.candidate_pages(prod2, v2))
    assert order[0][0] == u("clarins.test", "/rs/double-serum")
    assert "ranije dala fotografije" in " ".join(log[0]["why"])


def test_another_variant_never_takes_the_page_of_this_variant():
    label, key, vol = bl.variant_of({"shade": "1W1 Bone"})
    page = {"brand_norm": "esteelauder", "url": "https://x.example/dw-01", "product_norm": bl.product_norm("Estée Lauder", "Double Wear"),
            "variant": label, "variant_key": key, "volume": vol, "status": "uspesna"}
    mem = bl.SearchMemory(pages=[page])
    same = mem.extra_pages({"brand": "Estée Lauder", "name": "Double Wear", "shade": "1W1 Bone"}, {"extra": {}})
    other = mem.extra_pages({"brand": "Estée Lauder", "name": "Double Wear", "shade": "2C0 Cool Vanilla"}, {"extra": {}})
    assert [u for u, _, _ in same] == ["https://x.example/dw-01"] and other == []


def test_four_pages_are_not_spent_on_one_weak_site():
    s = ps.ProductSearch({"brand": "Vichy", "name": "Minéral 89"}, {"extra": {"products": []}}, set(), lambda c_, d: None,
                         memory=bl.SearchMemory())
    s.queue = [("https://weak.example/a", "x", True), ("https://weak.example/b", "x", True), ("https://other.example/c", "x", True)]
    s.host_opened = {"weak.example": 2}
    assert s._pick() == 2 and s.deferred                       # the other site goes first
    s.queue = [("https://weak.example/a", "x", True)]
    assert s._pick() == 0                                       # no alternative: the rule is not a ban


def test_a_confirmed_regional_site_replaces_a_refused_one():
    v = {"extra": {"products": [{"brand": "Lancôme", "name": "Advanced Génifique", "url": "https://www.lancome-usa.com/genifique"}]},
         "sources": [], "body_md": ""}
    now = datetime.now(timezone.utc)
    mem = bl.SearchMemory(sources=[{"brand_norm": "lancome", "host": "lancome.fr", "path_prefix": "", "url": "https://www.lancome.fr",
                                    "kind": "regionalni", "country": "fr", "trust_status": "potvrdjen", "success_count": 2},
                                   {"brand_norm": "lancome", "host": "lancome.example-guess", "path_prefix": "", "kind": "regionalni",
                                    "country": "", "trust_status": "verovatan"}],
                          pauses={"lancome-usa.com": {"until": now + timedelta(days=7), "level": "domen", "outcome": "odbijeno", "note": "403"}})
    s = ps.ProductSearch(v["extra"]["products"][0], v, set(), lambda c_, d: None, memory=mem)
    sites = s._sites()
    assert sites == [("https://www.lancome.fr", "potvrđen regionalni sajt (FR)")]   # only confirmed, never guessed
    assert s.queue == []    # the paused primary page is not even queued
    assert any("privremeno nedostupan" in o["skipped"] for o in s.order_log)


def test_a_general_home_page_never_beats_the_products_own_page():
    mem = bl.SearchMemory(sources=[{"brand_norm": "audi", "host": "audi.rs", "path_prefix": "", "kind": "regionalni", "country": "rs",
                                    "trust_status": "potvrdjen"}])
    prod = {"brand": "Audi", "name": "Q7"}
    order, _ = bl.rank_queue(mem, prod, {"extra": {}}, [("https://www.audi.rs/", "drugi link iz teksta na sajtu brenda"),
                                                       ("https://shop.example/audi-q7", "Miličin link za proizvod")])
    assert order[0][0] == "https://shop.example/audi-q7"


# ------------------------------------------------------------------ test vs production
def test_the_photo_test_writes_only_test_rows(web):
    u = web
    SITES["lancome.test"] = {"/sr/genifique": (403, "text/html", b"Access Denied")}
    prods = [{"brand": "Lancôme", "name": "Advanced Génifique", "url": u("lancome.test", "/sr/genifique"), "link_ok": True}]
    aid, v = _article(u, prods, body="Lancôme Advanced Génifique.")
    rep = photo_test.run(aid)
    assert rep["library"]["used"] and rep["library"]["test_rows"] >= 1
    assert db.val("select count(*) from source_checks where mode = 'produkcija'") == 0
    assert db.val("select count(*) from source_checks where pause_until is not null") == 0
    assert db.val("select count(*) from brand_sources") == 0 and db.val("select count(*) from brands") == 0
    lib = rep["products"][0]["library"]
    assert lib["order"][0]["role"] == "Miličin link za proizvod"
    # and the test never changes the article
    assert db.val("select count(*) from visual_assets where article_id = %s", [aid]) == 0


def test_a_content_reset_keeps_the_library_and_removes_test_rows():
    b = brand_store.ensure_brand("Volvo")
    s = brand_store.upsert_source(b["id"], "volvocars.com", "", kind="zvanicni", trust="verovatan", country="", origins=["nina"], article_id=None)
    db.exec("update brand_sources set trust_status = 'potvrdjen', owner_edited = true where id = %s", [s["id"]])
    for mode in ("produkcija", "test"):
        db.exec("insert into source_checks(mode, brand_id, url, host, level, outcome) values (%s, %s, 'https://volvocars.com/x', 'volvocars.com', 'stranica', 'uspeh')",
                [mode, b["id"]])
    reset()
    assert db.val("select trust_status from brand_sources where id = %s", [s["id"]]) == "potvrdjen"
    assert db.val("select count(*) from source_checks where mode = 'test'") == 0
    assert db.val("select count(*) from source_checks where mode = 'produkcija'") == 1


# ------------------------------------------------------------------ first fill
def _beauty_article(u=None) -> str:
    run = _writer_run({"products": BEAUTY, "_web": {"searches": 6, "sources": _web_sources()}})
    aid, v = _article(u or (lambda h, p="": f"https://{h}{p}"), BEAUTY, body="Lancôme, Clarins i Vichy.",
                      sources=[{"url": "https://www.vogue.com/x", "title": "Vogue"}], run_id=run)
    db.exec("""insert into visual_assets(article_id, format, storage_path, origin, content_hash, alt_text, caption, source_page_url,
               third_party, width, height) values (%s, 'web_inline', 'x.jpg', 'source_image', 'h1', 'Clarins Double Serum',
               'Clarins Double Serum', 'https://www.clarins.com/double-serum', true, 1600, 1600)""", [aid])
    return aid


def test_first_fill_preview_writes_nothing_and_apply_is_idempotent(no_network):
    _beauty_article()
    p = brand_store.preview()
    assert db.val("select count(*) from brands") == 0                                   # a preview writes nothing
    assert p["brands"] == 3 and p["milica_urls"] == 200 and p["milica_kept"] >= 5
    assert p["regional"] >= 2 and p["successful_pages"] >= 1 and p["domains"] >= 4
    assert {b["brand"] for b in p["per_brand"]} == {"Lancôme", "Clarins", "Vichy"}
    first = brand_store.apply()
    counts = {t: db.val(f"select count(*) from {t}") for t in ("brands", "brand_sources", "brand_product_pages")}
    # the owner confirms one source and rejects another; a second fill keeps both decisions and adds nothing twice
    fr = db.one("select * from brand_sources where host = 'lancome.fr'")
    dm = db.one("select * from brand_sources where host = 'dm.rs'")
    db.exec("update brand_sources set trust_status = 'potvrdjen', trust_method = 'vlasnica', owner_edited = true where id = %s", [fr["id"]])
    db.exec("update brand_sources set trust_status = 'odbijen', owner_edited = true where id = %s", [dm["id"]])
    brand_store.apply()
    assert counts == {t: db.val(f"select count(*) from {t}") for t in ("brands", "brand_sources", "brand_product_pages")}
    assert db.val("select trust_status from brand_sources where id = %s", [fr["id"]]) == "potvrdjen"
    assert db.val("select trust_status from brand_sources where id = %s", [dm["id"]]) == "odbijen"
    assert len(db.val("select seen_articles from brand_sources where id = %s", [fr["id"]])) == 1
    page = db.one("select * from brand_product_pages where url = 'https://www.clarins.com/double-serum'")
    assert page["status"] == "uspesna" and page["success_count"] == 1
    assert first["brands"] == 3


def test_first_fill_is_for_the_pilot_unless_asked_and_only_the_owner_writes(no_network):
    _beauty_article()
    run = _writer_run({"products": [{"brand": "Zara", "name": "kaput", "url": "https://www.zara.com/rs/kaput-p1.html"}]})
    _article(lambda h, p="": f"https://{h}{p}", [{"brand": "Zara", "name": "kaput", "url": "https://www.zara.com/rs/kaput-p1.html"}],
             body="Zara kaput.", run_id=run)
    own, adm = _login("owner@test.rs"), _login("admin@test.rs")
    r = c.get("/api/brands-backfill/preview", headers=adm)
    assert r.status_code == 200 and "Zara" not in {b["brand"] for b in r.json()["per_brand"]}
    assert "Zara" in {b["brand"] for b in c.get("/api/brands-backfill/preview?all_brands=true", headers=own).json()["per_brand"]}
    assert c.post("/api/brands-backfill/apply", json={}, headers=adm).status_code == 403
    assert c.post("/api/brands-backfill/apply", json={}, headers=own).status_code == 200
    lst = c.get("/api/brands", headers=own).json()
    assert {b["name"] for b in lst} == {"Lancôme", "Clarins", "Vichy"}
    lan = next(b for b in lst if b["name"] == "Lancôme")
    assert lan["sources"] >= 2 and lan["confirmed"] == 0 and lan["rights"] == "nepoznato"
    prof = c.get(f"/api/brands/{lan['id']}", headers=own).json()
    assert {s["trust_label"] for s in prof["sources"]} <= {"verovatan", "otkriven"}
    assert c.get("/api/brands?status=ceka_potvrdu", headers=own).json()
    assert c.get("/api/brands?q=lancome", headers=own).json()[0]["name"] == "Lancôme"


# ------------------------------------------------------------------ owner's edits over the API
def test_owner_corrects_merges_and_retries_with_audit():
    own, ed = _login("owner@test.rs"), _login("editor@test.rs")
    a = c.post("/api/brands", json={"name": "Estée Lauder"}, headers=ed).json()
    assert c.post("/api/brands", json={"name": "Estee Lauder"}, headers=ed).status_code == 409     # same brand
    dup = db.one("""insert into brands(name, norm_name, alias_norms) values ('E. Lauder', 'elauder', '{elauder}') returning *""")
    s = brand_store.upsert_source(dup["id"], "esteelauder.rs", "", kind="regionalni", trust="verovatan", country="rs", origins=["nina"], article_id=None)
    assert c.post(f"/api/brands/{dup['id']}/merge", json={"into_id": a["id"]}, headers=ed).status_code == 403
    r = c.post(f"/api/brands/{dup['id']}/merge", json={"into_id": a["id"]}, headers=own)
    assert r.status_code == 200 and "E. Lauder" in r.json()["aliases"]
    assert str(db.val("select brand_id from brand_sources where id = %s", [s["id"]]) ) == a["id"]
    assert str(brand_store.resolve("E. Lauder")["id"]) == a["id"]
    r = c.patch(f"/api/brands/{a['id']}", json={"parent_company": "The Estée Lauder Companies", "parent_company_note": "vlasnica"}, headers=ed)
    assert r.status_code == 200 and r.json()["owner_edited"]
    # "Probaj ponovo" ends a pause, but never one that robots.txt set, and never for a rejected source
    db.exec("""insert into source_checks(mode, brand_id, brand_source_id, url, host, level, outcome, pause_level, pause_key, pause_until)
               values ('produkcija', %s, %s, 'https://esteelauder.rs/x', 'esteelauder.rs', 'stranica', 'odbijeno', 'domen', 'esteelauder.rs',
                       now() + interval '7 days')""", [a["id"], s["id"]])
    assert c.post(f"/api/brand-sources/{s['id']}/retry", headers=ed).json()["cleared"] == 1
    assert brand_store.load({"extra": {"products": [{"brand": "Estée Lauder"}]}}).paused("https://esteelauder.rs/x") is None
    db.exec("""insert into source_checks(mode, brand_id, brand_source_id, url, host, level, outcome, pause_level, pause_key, pause_until)
               values ('produkcija', %s, %s, 'https://esteelauder.rs/', 'esteelauder.rs', 'robots', 'robots', 'domen', 'esteelauder.rs',
                       now() + interval '1 day')""", [a["id"], s["id"]])
    assert c.post(f"/api/brand-sources/{s['id']}/retry", headers=ed).status_code == 409
    assert db.val("select count(*) from audit_logs where action like 'brand%%'") >= 4


# ------------------------------------------------------------------ limits and safety
def test_network_limits_are_unchanged():
    b = ps.production_budget()
    assert (b.max_requests, b.max_bytes, b.seconds) == (60, 120_000_000, 150)
    assert (photo_test.MAX_REQUESTS, photo_test.MAX_TEST_BYTES, photo_test.DEADLINE) == (48, 120_000_000, 120)
    assert ps.MAX_PAGES == 4 and ps.ROUND_TIME == {1: 0.55, 2: 0.65, 3: 1.0}


def test_no_secret_or_signed_address_is_kept():
    assert bl.clean_url("https://cdn.example/p.jpg?X-Amz-Signature=abc&X-Amz-Expires=60") == ""
    kept = bl.clean_url("https://user:pass@www.Brand.example/p?id=7&utm_source=x&token=secret#top")
    assert "user" not in kept and "pass" not in kept and "utm_" not in kept and "secret" not in kept and "#" not in kept


def test_migration_026_is_additive_rerunnable_and_rolls_back():
    sql = (MIG_DIR / "026_brand_library.sql").read_text()
    for word in ("drop table", "drop column", "alter table visual_assets", "delete from", "update "):
        assert word not in sql.lower().replace("on update", "").replace("insert or update", "")
    brand_store.ensure_brand("Audi")
    with db.tx() as cn:
        cn.execute(sql)                     # running again changes nothing and loses nothing
    assert db.val("select count(*) from brands") == 1
    # the approval guard of visual_assets is untouched
    with pytest.raises(psycopg.Error):
        aid = db.val("insert into articles(kind, title, state) values ('article', 'x', 'planned') returning id")
        vid = db.val("""insert into visual_assets(article_id, format, storage_path, origin, content_hash) values (%s, 'web_inline', 'a', 'placeholder', 'h')
                        returning id""", [aid])
        db.exec("update visual_assets set caption = 'drugo' where id = %s", [vid])
    # rollback removes only what 026 added, and the migration applies again
    down = (MIG_DIR.parent / "rollback" / "026_brand_library_down.sql").read_text()
    before = db.val("select count(*) from information_schema.tables where table_schema = 'public'")
    with db.tx() as cn:   # without the explicit confirmation the destructive script refuses and deletes nothing
        with pytest.raises(psycopg.Error):
            cn.execute(down.replace("begin;", "").replace("commit;", ""))
    assert db.val("select count(*) from information_schema.tables where table_schema = 'public'") == before
    with db.tx() as cn:
        cn.execute("set local cliche.potvrda_brisanja = 'BRISEM_BIBLIOTEKU'")
        cn.execute(down.replace("begin;", "").replace("commit;", ""))
    assert db.val("select count(*) from information_schema.tables where table_schema = 'public'") == before - 4
    assert db.val("select count(*) from visual_assets") >= 1
    assert db.val("select count(*) from schema_migrations where version in ('026_brand_library', '027_brand_library_upgrade')") == 0
    up = (MIG_DIR / "027_brand_library_upgrade.sql").read_text()
    with db.tx() as cn:
        cn.execute(sql)
        cn.execute(up)
        cn.execute("insert into schema_migrations(version) values ('026_brand_library'), ('027_brand_library_upgrade') on conflict do nothing")
    assert db.val("select count(*) from brands") == 0
