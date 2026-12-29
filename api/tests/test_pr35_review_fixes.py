"""PR 35 — corrections after the owner's independent review (2026-12-18, points 1-10).

SIMULATED: addresses are made-up test addresses (nothing is opened: the network is refused in every test that could
reach it), Milica's research is a saved output in the test database. No AI call, no paid service."""
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from app import db
from app.main import app
from app.services import brand_library as bl
from app.services import brand_store, images, product_sources as ps, webget
from tests.conftest import assert_isolated_test_db
from tests.test_pr35_brand_library import _beauty_article, _login, _writer_run
from tests.test_product_sources import _article

c = TestClient(app)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("mreža nije dozvoljena u ovim testovima")
    monkeypatch.setattr(webget, "get", refuse)
    monkeypatch.setattr(images, "_get", refuse)


def _page(brand: dict, url: str, product: dict, *, success=True):
    label, key, vol = bl.variant_of(product)
    g = {"url": url, "host": bl.host_of(url), "product_name": product["name"], "product_norm": bl.product_norm(product["brand"], product["name"]),
         "variant": label, "variant_key": key, "volume": vol, "identifiers": bl.ids_of(product), "found_via": "test"}
    return brand_store.upsert_page(brand["id"], None, g, article_id=None, success=success, relevant=1 if success else 0)


def _memory(brand_name: str) -> bl.SearchMemory:
    return brand_store.load({"extra": {"products": [{"brand": brand_name, "name": "x"}]}})


# ------------------------------------------------------------------ 1. several products and variants on one page
def test_three_volvo_models_on_one_page_stay_three_rows():
    b = brand_store.ensure_brand("Volvo")
    url = "https://volvo.example/rs/modeli"
    for name in ("XC40", "XC60", "XC90"):
        _page(b, url, {"brand": "Volvo", "name": name})
    assert db.val("select count(*) from brand_product_pages where url = %s", [url]) == 3
    assert sorted(r["product_name"] for r in db.all("select product_name from brand_product_pages where url = %s", [url])) == ["XC40", "XC60", "XC90"]
    mem = _memory("Volvo")
    for name in ("XC40", "XC60", "XC90"):   # the page is offered to each model, as that model's own row
        assert [u for u, _, _ in mem.extra_pages({"brand": "Volvo", "name": name}, {"extra": {}})] == [url]
    assert mem.extra_pages({"brand": "Volvo", "name": "EX30"}, {"extra": {}}) == []


def test_s25_and_s25_plus_never_share_a_key():
    assert bl.norm("Galaxy S25+") != bl.norm("Galaxy S25") and bl.norm("Galaxy S25+") == bl.norm("Galaxy S25 Plus")
    b = brand_store.ensure_brand("Samsung")
    url = "https://samsung.example/rs/galaxy-s25"
    _page(b, url, {"brand": "Samsung", "name": "Galaxy S25"})
    _page(b, url, {"brand": "Samsung", "name": "Galaxy S25+"})
    assert db.val("select count(distinct product_norm) from brand_product_pages where url = %s", [url]) == 2
    mem = _memory("Samsung")
    plus = mem.extra_pages({"brand": "Samsung", "name": "Galaxy S25+"}, {"extra": {}})
    assert len(plus) == 1   # only its own row (the S25 row is not counted for the S25+)


def test_two_shades_on_one_page():
    b = brand_store.ensure_brand("Estée Lauder")
    url = "https://el.example/double-wear"
    _page(b, url, {"brand": "Estée Lauder", "name": "Double Wear", "shade": "1W1 Bone"})
    _page(b, url, {"brand": "Estée Lauder", "name": "Double Wear", "shade": "2C0 Cool Vanilla"})
    rows = db.all("select variant, variant_key from brand_product_pages where url = %s order by variant", [url])
    assert [r["variant"] for r in rows] == ["1W1 Bone", "2C0 Cool Vanilla"] and rows[0]["variant_key"] != rows[1]["variant_key"]
    g = {**rows[0], "product_norm": bl.product_norm("Estée Lauder", "Double Wear"), "url": url}
    assert bl.page_fits(g, {"brand": "Estée Lauder", "name": "Double Wear", "shade": "1W1 Bone"})[0]
    assert not bl.page_fits(g, {"brand": "Estée Lauder", "name": "Double Wear", "shade": "2C0 Cool Vanilla"})[0]


def test_serum_30_and_50_ml_on_one_address():
    b = brand_store.ensure_brand("Lancôme")
    url = "https://lancome.example/advanced-genifique"
    _page(b, url, {"brand": "Lancôme", "name": "Advanced Génifique", "volume": "30 ml"})
    _page(b, url, {"brand": "Lancôme", "name": "Advanced Génifique", "volume": "50ml"})
    rows = db.all("select volume, variant_key from brand_product_pages where url = %s order by volume", [url])
    assert [r["volume"] for r in rows] == ["30ml", "50ml"]
    mem = _memory("Lancôme")
    # the remembered address is a place to look for the right volume; it is never offered from the other volume's row
    p30 = {"brand": "Lancôme", "name": "Advanced Génifique", "volume": "30 ml"}
    fits = [bl.page_fits(g, p30)[0] for g in mem.pages]
    assert fits.count(True) == 1
    assert bl.page_fits({**mem.pages[0], "identifiers": {"ean": "3614272623545"}},
                        {**p30, "ean": "3614272623552"}) == (False, "drugi identifikator (GTIN)")
    # a volume written only in the name is read too
    assert bl.variant_of({"name": "Serum 30 ml"})[2] == "30ml"


# ------------------------------------------------------------------ 2. merging duplicated brands
def _two_brands():
    a = brand_store.ensure_brand("Clarins")
    d = db.one("insert into brands(name, norm_name, alias_norms) values ('Clarins Paris', 'clarinsparis', '{clarinsparis}') returning *")
    sa = brand_store.upsert_source(a["id"], "clarins.example", "", kind="zvanicni", trust="verovatan", country="", origins=["nina"], article_id=None)
    sd = brand_store.upsert_source(d["id"], "clarins.example", "", kind="zvanicni", trust="verovatan", country="", origins=["nina"], article_id=None)
    return a, d, sa, sd


def test_merge_with_different_rights_stops_and_changes_nothing():
    own = _login("owner@test.rs")
    a, d, sa, sd = _two_brands()
    db.exec("update brand_sources set rights_status = 'odbijeno', rights = %s where id = %s", [Jsonb({"evidence_note": "PR je odbio"}), sa["id"]])
    db.exec("update brand_sources set rights_status = 'potvrdjeno', rights = %s where id = %s",
            [Jsonb({"license_type": "press", "evidence_note": "mejl"}), sd["id"]])
    plan = c.get(f"/api/brands/{d['id']}/merge-preview?into_id={a['id']}", headers=own).json()
    assert plan["conflicts"] and plan["sources_shared"] == 1
    r = c.post(f"/api/brands/{d['id']}/merge", json={"into_id": str(a["id"])}, headers=own)
    assert r.status_code == 409 and "prava" in r.json()["detail"]
    assert db.val("select status from brands where id = %s", [d["id"]]) == "aktivan"            # nothing changed
    assert db.val("select rights_status from brand_sources where id = %s", [sa["id"]]) == "odbijeno"
    assert db.val("select count(*) from brand_sources where id = %s", [sd["id"]]) == 1


def test_merge_keeps_rights_rejection_notes_pages_and_history():
    own = _login("owner@test.rs")
    a, d, sa, sd = _two_brands()
    # the duplicate holds the owner's rejection of the rights, a note and a confirmation; the right brand has nothing yet
    db.exec("""update brand_sources set rights_status = 'odbijeno', rights = %s, owner_notes = 'samo uz pisanu dozvolu',
                      trust_status = 'potvrdjen', trust_method = 'vlasnica', owner_edited = true, success_count = 2 where id = %s""",
            [Jsonb({"evidence_note": "PR je odbio"}), sd["id"]])
    db.exec("""insert into source_checks(mode, brand_id, brand_source_id, url, host, level, outcome)
               values ('produkcija', %s, %s, 'https://clarins.example/x', 'clarins.example', 'stranica', 'uspeh')""", [d["id"], sd["id"]])
    url = "https://clarins.example/double-serum"
    _page(a, url, {"brand": "Clarins", "name": "Double Serum"})
    _page(d, url, {"brand": "Clarins", "name": "Double Serum"})
    r = c.post(f"/api/brands/{d['id']}/merge", json={"into_id": str(a["id"])}, headers=own)
    assert r.status_code == 200, r.text
    s = db.one("select * from brand_sources where id = %s", [sa["id"]])
    assert s["rights_status"] == "odbijeno" and s["trust_status"] == "potvrdjen" and "pisanu dozvolu" in s["owner_notes"]
    assert s["success_count"] == 2
    assert db.val("select count(*) from source_checks where brand_source_id = %s", [sa["id"]]) == 1
    pages = db.all("select * from brand_product_pages where url = %s", [url])
    assert len(pages) == 1 and pages[0]["brand_id"] == a["id"] and pages[0]["success_count"] == 2
    log = db.one("select details from audit_logs where action = 'brand.merge' order by created_at desc limit 1")["details"]
    assert len(log["joined_rows"]) == 2 and any(x.get("owner_notes") == "samo uz pisanu dozvolu" for x in log["joined_rows"])


def test_rejected_rights_never_become_confirmed_by_a_merge():
    own = _login("owner@test.rs")
    a, d, sa, sd = _two_brands()
    db.exec("update brand_sources set rights_status = 'odbijeno' where id = %s", [sa["id"]])
    db.exec("update brand_sources set rights_status = 'potvrdjeno', rights = %s where id = %s", [Jsonb({"license_type": "x"}), sd["id"]])
    assert c.post(f"/api/brands/{d['id']}/merge", json={"into_id": str(a["id"])}, headers=own).status_code == 409
    db.exec("update brand_sources set trust_status = 'odbijen' where id = %s", [sa["id"]])
    db.exec("update brand_sources set rights_status = 'nepoznato', rights = '{}', trust_status = 'potvrdjen' where id = %s", [sd["id"]])
    r = c.post(f"/api/brands/{d['id']}/merge", json={"into_id": str(a["id"])}, headers=own)
    assert r.status_code == 409 and "odbijen" in r.json()["detail"]   # confirmed vs rejected: the owner decides


# ------------------------------------------------------------------ 3. pauses
def test_one_refused_product_page_without_a_folder():
    url = "https://el.example/advanced-night-repair"
    assert bl.section_of(url) == "/" and not bl.is_home(url) and bl.is_home("https://el.example/") and bl.is_home("https://el.example/fr-fr/")
    assert bl.escalate({"/": {url}}, bl.section_of(url)) == "stranica"
    assert bl.pause_key("stranica", url) == url
    # two refused pages of one section never pause another section
    refused = {"/proizvodi": {"https://el.example/proizvodi/a", "https://el.example/proizvodi/b"}, "/press": {"https://el.example/press/c"}}
    assert bl.escalate(refused, "/press") == "stranica"
    assert bl.escalate(refused, "/proizvodi") == "sekcija"


def test_retry_after_as_a_date_and_longer_than_seven_days():
    later = datetime.now(timezone.utc) + timedelta(days=20)
    secs = images.retry_after_seconds(later.strftime("%a, %d %b %Y %H:%M:%S GMT"))
    assert 19 * bl.DAY < secs <= 20 * bl.DAY
    assert bl.pause_for("domen", "previse_zahteva", retry_after=secs) == secs           # not cut to seven days
    assert bl.outcome_of(f"x.example je vratio 429 (sajt odbija automatsko preuzimanje) Retry-After: {secs} s")[2] == secs


def test_try_again_keeps_to_its_own_source_and_never_lifts_retry_after():
    own = _login("owner@test.rs")
    b = brand_store.ensure_brand("BMW")
    site = brand_store.upsert_source(b["id"], "bmw.example", "", kind="zvanicni", trust="verovatan", country="", origins=["nina"], article_id=None)
    press = brand_store.upsert_source(b["id"], "bmw.example", "/press", kind="press", trust="verovatan", country="", origins=["nina"], article_id=None)

    def pause(key, level, outcome="odbijeno", days=7):
        db.exec("""insert into source_checks(mode, brand_id, url, host, level, outcome, pause_level, pause_key, pause_until)
                   values ('produkcija', %s, '', 'bmw.example', 'stranica', %s, %s, %s, now() + make_interval(days => %s))""",
                [b["id"], outcome, level, key, days])
    pause("bmw.example/press", "sekcija")
    pause("https://bmw.example/press/x5", "stranica")
    pause("bmw.example/modeli", "sekcija")
    pause("https://bmw.example/modeli/x3", "stranica", outcome="previse_zahteva", days=20)
    r = c.post(f"/api/brand-sources/{press['id']}/retry", headers=own).json()
    assert r["cleared"] == 2                                     # only the press centre's own pauses
    active = brand_store._active_pauses()
    assert "bmw.example/modeli" in active and "bmw.example/press" not in active
    r = c.post(f"/api/brand-sources/{site['id']}/retry", headers=own).json()
    assert r["cleared"] == 1 and r["kept"]                       # the site asked to wait: that pause stays
    assert "https://bmw.example/modeli/x3" in brand_store._active_pauses()


# ------------------------------------------------------------------ 4. rights validity
def test_expired_permission_is_not_green_and_earns_nothing():
    today = date(2026, 12, 18)
    r = {"license_type": "press", "valid_until": "2026-12-01"}
    assert bl.rights_state("potvrdjeno", r, today) == "isteklo"
    assert bl.rights_state("potvrdjeno", {**r, "valid_until": "2027-01-05"}, today) == "uskoro_istice"
    assert bl.rights_state("potvrdjeno", {**r, "valid_until": "2027-06-01"}, today) == "potvrdjeno"
    assert bl.rights_state("potvrdjeno", {**r, "valid_until": "nije datum"}, today) == "u_proveri"
    src = {"host": "x.example", "path_prefix": "", "trust_status": "potvrdjen", "brand_norm": "clarins", "rights_status": "potvrdjeno",
           "rights": {"valid_until": "2020-01-01"}}
    mem = bl.SearchMemory(brands={"clarins": {"norm_name": "clarins", "alias_norms": []}}, sources=[src])
    import app.services.product_match as pm
    p = {"brand": "Clarins", "name": "Double Serum"}
    sc_expired, why = mem.score("https://x.example/double-serum", "x", p, pm.Identity(p), "tekst")
    src["rights"] = {"valid_until": "2099-01-01"}
    sc_valid, _ = mem.score("https://x.example/double-serum", "x", p, pm.Identity(p), "tekst")
    assert sc_valid == sc_expired + 5 and not any("prava" in w for w in why)


def test_rights_need_full_record_and_a_real_date():
    own = _login("owner@test.rs")
    b = brand_store.ensure_brand("Clarins")
    s = brand_store.upsert_source(b["id"], "clarins.example", "", kind="zvanicni", trust="verovatan", country="", origins=["nina"], article_id=None)
    full = {"rights_status": "potvrdjeno", "license_type": "press", "evidence_note": "mejl PR službe", "scope": "fotografije proizvoda",
            "platforms": ["portal"], "uses": ["urednicka"]}
    for missing in ("scope", "platforms", "uses", "license_type"):
        r = c.patch(f"/api/brand-sources/{s['id']}/rights", json={k: v for k, v in full.items() if k != missing}, headers=own)
        assert r.status_code == 400, missing
    assert c.patch(f"/api/brand-sources/{s['id']}/rights", json={**full, "valid_until": "31.02.2027"}, headers=own).status_code == 400
    r = c.patch(f"/api/brand-sources/{s['id']}/rights", json={**full, "valid_until": "2020-05-01"}, headers=own)
    assert r.status_code == 200 and r.json()["rights"]["valid_until"] == "2020-05-01"
    view = c.get(f"/api/brands/{b['id']}", headers=own).json()["sources"][0]
    assert view["rights_state"] == "isteklo" and view["rights_label"] == "isteklo" and view["rights_limits"]
    assert c.get("/api/brands", headers=own).json()[0]["rights"] == "istekla"


# ------------------------------------------------------------------ 5. Milica's new research is kept automatically
def test_new_unopened_regional_domain_from_milicas_research_is_kept():
    products = [{"brand": "Vichy", "name": "Minéral 89"}]
    run = _writer_run({"products": products, "_web": {"sources": [
        "https://www.vichy.rs/mineral-89", "https://www.vogue.com/vichy-mineral-89", "https://shop.example/kategorija",
        "https://cdn.vichy.rs/x.jpg?X-Amz-Signature=abc&X-Amz-Expires=60"]}})
    aid, v = _article(lambda h, p="": f"https://{h}{p}", products, body="Vichy Minéral 89.", run_id=run)
    v = {**v, "article_id": aid}
    mem = brand_store.load(v, "test")
    assert brand_store.record(mem, [], v).get("sources", 0) == 0          # the photo test never fills production
    assert db.val("select count(*) from brand_sources") == 0
    mem = brand_store.load(v, "produkcija")
    brand_store.record(mem, [], v)                                       # a production search, nothing opened
    rows = db.all("select host, kind, trust_status, country, discovered_from from brand_sources")
    assert [(r["host"], r["kind"], r["trust_status"], r["country"]) for r in rows] == [("vichy.rs", "regionalni", "verovatan", "rs")]
    assert rows[0]["discovered_from"] == ["milicina_pretraga"]
    assert db.val("select count(*) from brand_product_pages where url = 'https://www.vichy.rs/mineral-89'") == 1
    assert db.val("select count(*) from brand_sources where host like '%vogue%' or host like '%shop.example%'") == 0


# ------------------------------------------------------------------ 6. a confirmed other domain before the limit
def test_other_domain_comes_before_the_failing_host_uses_the_four_pages(monkeypatch):
    b = brand_store.ensure_brand("Audi")
    db.exec("""insert into brand_sources(brand_id, host, url, kind, country, trust_status, trust_method)
               values (%s, 'audi.example', 'https://audi.example', 'regionalni', 'de', 'potvrdjen', 'vlasnica')""", [b["id"]])
    mem = _memory("Audi")
    p = {"brand": "Audi", "name": "Q7"}
    s = ps.ProductSearch(p, {"extra": {"products": [p]}}, set(), lambda c_, d: None, memory=mem)
    s.queue = [("https://weak.example/q7-a", "x", True), ("https://weak.example/q7-b", "x", True)]
    s.host_opened = {"weak.example": 2}
    s.opened = 2

    class Net:
        def left(self):
            return ""
    s.net = Net()
    monkeypatch.setattr(ps, "_sitemap_pages", lambda base, ident, attempts, net, *a: [base + "/modeli/q7"])
    s._alternate_before_limit()
    assert s.queue[0][0] == "https://audi.example/modeli/q7" and s.alternates == ["https://audi.example"]
    assert s.opened < ps.MAX_PAGES and ps.MAX_PAGES == 4                    # the limit itself is unchanged
    s._alternate_before_limit()                                            # once per product
    assert len(s.alternates) == 1


# ------------------------------------------------------------------ 7. trust and data safety
def test_rejected_source_stays_closed_when_the_library_is_down(monkeypatch):
    b = brand_store.ensure_brand("Vichy")
    s = brand_store.upsert_source(b["id"], "vichy-shop.example", "", kind="prodavac", trust="otkriven", country="", origins=["nina"], article_id=None)
    db.exec("update brand_sources set trust_status = 'odbijen', owner_edited = true where id = %s", [s["id"]])
    monkeypatch.setattr(brand_store, "_load", lambda v, mode: (_ for _ in ()).throw(RuntimeError("tabela nedostupna")))
    mem = brand_store.load({"extra": {"products": [{"brand": "Vichy", "name": "Minéral 89"}]}})
    assert mem.degraded and mem.kind_override("https://vichy-shop.example/mineral-89", "Vichy") == "odbijen"
    assert mem.extra_pages({"brand": "Vichy", "name": "Minéral 89"}, {"extra": {}}) == []
    # without even the rejections nothing is searched: the error goes up (the step is retried later)
    monkeypatch.setattr(brand_store, "_load_minimal", lambda v, mode, why: (_ for _ in ()).throw(RuntimeError("baza nedostupna")))
    with pytest.raises(RuntimeError):
        brand_store.load({"extra": {"products": [{"brand": "Vichy", "name": "Minéral 89"}]}})


def test_hreflang_is_strong_evidence_not_confirmation():
    b = brand_store.ensure_brand("Lancôme")
    db.exec("""insert into brand_sources(brand_id, host, url, kind, country, trust_status, trust_method)
               values (%s, 'lancome.fr', 'https://lancome.fr', 'regionalni', 'fr', 'potvrdjen', 'vlasnica')""", [b["id"]])
    mem = _memory("Lancôme")
    mem.observe_page("https://www.lancome.fr/x", '<link rel="alternate" hreflang="de-de" href="https://www.lancome.de/x">', "Lancôme")
    brand_store.record(mem, [], {"extra": {"products": []}})
    de = db.one("select * from brand_sources where host = 'lancome.de'")
    assert de["trust_status"] == "verovatan" and de["trust_method"] == "izbor_zemalja" and "hreflang" in de["trust_evidence"]
    # a rejected source stays rejected when it is found again this way
    db.exec("update brand_sources set trust_status = 'odbijen', owner_edited = true where id = %s", [de["id"]])
    mem = _memory("Lancôme")
    mem.observe_page("https://www.lancome.fr/x", '<link rel="alternate" hreflang="de-de" href="https://www.lancome.de/x">', "Lancôme")
    brand_store.record(mem, [], {"extra": {"products": []}})
    assert db.val("select trust_status from brand_sources where id = %s", [de["id"]]) == "odbijen"


def test_no_token_or_signature_is_stored():
    signed = "https://cdn.example/p/serum.jpg?X-Amz-Signature=abc123&X-Amz-Credential=key&token=s3cr3t"
    assert bl.pause_key("fotografija", signed) == "https://cdn.example/p/serum.jpg"
    assert bl.pause_key("stranica", "https://user:pass@x.example/a?session=1&utm_source=x") .find("pass") == -1
    note = bl.scrub(f"preuzimanje sa {signed} nije uspelo")
    assert "abc123" not in note and "s3cr3t" not in note and "cdn.example/p/serum.jpg" in note
    assert bl.rights_problems("u_proveri", {"evidence_url": signed})       # a signed evidence address is refused
    own = _login("owner@test.rs")
    b = brand_store.ensure_brand("Clarins")
    s = brand_store.upsert_source(b["id"], "clarins.example", "", kind="zvanicni", trust="verovatan", country="", origins=["nina"], article_id=None)
    r = c.patch(f"/api/brand-sources/{s['id']}/rights", json={"rights_status": "u_proveri", "evidence_url": signed}, headers=own)
    assert r.status_code == 400
    r = c.patch(f"/api/brand-sources/{s['id']}", json={"reason": f"vidi {signed}"}, headers=own)
    assert r.status_code == 200
    blob = str(db.all("select details from audit_logs")) + str(db.all("select * from brand_sources"))
    assert "abc123" not in blob and "s3cr3t" not in blob


def test_staff_edits_are_never_shown_as_the_owners():
    ed = _login("editor@test.rs")
    r = c.post("/api/brands", json={"name": "Dior"}, headers=ed)
    assert r.status_code == 200 and r.json()["created_from"] == "urednistvo" and r.json()["edited_role"] == "editor"
    bid = r.json()["id"]
    r = c.post(f"/api/brands/{bid}/sources", json={"url": "https://dior.example", "kind": "zvanicni"}, headers=ed)
    assert r.status_code == 200 and r.json()["discovered_from"] == ["urednistvo"] and r.json()["edited_role"] == "editor"
    view = c.get(f"/api/brands/{bid}", headers=ed).json()
    assert view["edited_label"] == "urednik" and view["sources"][0]["edited_label"] == "urednik"
    assert view["sources"][0]["from_labels"] == ["dodalo uredništvo (ne vlasnica)"] and view["sources"][0]["trust_status"] == "otkriven"


def test_redirect_to_a_rejected_source_is_not_used(monkeypatch):
    b = brand_store.ensure_brand("Vichy")
    s = brand_store.upsert_source(b["id"], "bad-shop.example", "", kind="prodavac", trust="otkriven", country="", origins=["nina"], article_id=None)
    db.exec("update brand_sources set trust_status = 'odbijen', owner_edited = true where id = %s", [s["id"]])
    mem = _memory("Vichy")
    p = {"brand": "Vichy", "name": "Minéral 89"}
    srch = ps.ProductSearch(p, {"extra": {"products": [p]}}, set(), lambda c_, d: None, memory=mem)

    class Net:
        def refused(self, url):
            return ""

        def get(self, url, accept, limit):
            return b"<html><body>Vichy Mineral 89</body></html>", "text/html", "https://bad-shop.example/mineral-89"

        def left(self):
            return ""
    srch.net = Net()
    srch._open("https://www.vichy.example/mineral-89", "Miličin link proizvoda")
    att = srch.attempts[-1]
    assert att["ok"] is False and "odbila" in att["result"]


# ------------------------------------------------------------------ 8. first fill and the interface
def test_brand_list_filters_and_bad_ids():
    own = _login("owner@test.rs")
    brand_store.ensure_brand("Clarins")
    assert c.get("/api/brands?category=", headers=own).status_code == 200
    assert c.get("/api/brands?category=nije-uuid", headers=own).status_code == 400
    assert c.get("/api/brands/nije-uuid", headers=own).status_code == 404
    assert c.get("/api/brands?status=svasta", headers=own).status_code == 400
    assert c.post("/api/brand-sources/nije-uuid/retry", headers=own).status_code == 404


def test_pilot_preview_ignores_milicas_addresses_of_unrelated_texts():
    _beauty_article()                       # Lancôme, Clarins, Vichy: pilot brands, 200 addresses of Milica
    pilot_only = brand_store.preview()
    everything = brand_store.preview(pilot_only=False)
    run = _writer_run({"products": [{"brand": "Zara", "name": "kaput"}],
                       "_web": {"sources": [f"https://www.zara.com/rs/kaput-{i}-p{i}.html" for i in range(50)]}})
    _article(lambda h, p="": f"https://{h}{p}", [{"brand": "Zara", "name": "kaput"}], body="Zara kaput.", run_id=run)
    p = brand_store.preview()
    for k in ("milica_urls", "milica_unique", "milica_kept", "milica_product_pages", "sources", "domains"):
        assert p[k] == pilot_only[k], k     # Zara's text adds nothing to the pilot's counts
    assert p["articles"] == pilot_only["articles"] + 1 and p["articles_with_brands"] == pilot_only["articles_with_brands"]
    assert brand_store.preview(pilot_only=False)["milica_urls"] == everything["milica_urls"] + 50   # counted only when asked for all
    # every proposed source of a brand is in the preview (the screen shows them all on request)
    lan = next(b for b in p["per_brand"] if b["brand"] == "Lancôme")
    assert len(lan["sources"]) == lan["domains"] or len(lan["sources"]) >= lan["domains"]


def test_refill_after_a_new_text_version_keeps_counts_and_owner_data():
    aid = _beauty_article()
    brand_store.apply()
    page = db.one("select * from brand_product_pages where url = 'https://www.clarins.com/double-serum'")
    src = db.one("select * from brand_sources where host = 'clarins.com'")
    db.exec("""update brand_sources set rights_status = 'odbijeno', owner_notes = 'ne', trust_status = 'potvrdjen',
                      owner_edited = true where id = %s""", [src["id"]])
    v = db.one("select * from article_versions where article_id = %s order by version_no desc limit 1", [aid])
    nv = db.val("""insert into article_versions(article_id, version_no, author_kind, headline, body_md, slug, seo_title, meta_description,
                   sources, extra, run_id) values (%s, %s, 'agent', %s, %s, %s, 'SEO', 'Meta', %s, %s, %s) returning id""",
                [aid, v["version_no"] + 1, v["headline"], v["body_md"] + " Izmena.", v["slug"] + "-2", Jsonb(v["sources"]), Jsonb(v["extra"]), v["run_id"]])
    db.exec("update articles set current_version_id = %s where id = %s", [nv, aid])
    brand_store.apply()
    brand_store.apply()
    again = db.one("select * from brand_product_pages where id = %s", [page["id"]])
    assert again["success_count"] == page["success_count"] == 1
    s2 = db.one("select * from brand_sources where id = %s", [src["id"]])
    assert (s2["rights_status"], s2["owner_notes"], s2["trust_status"], s2["success_count"]) == ("odbijeno", "ne", "potvrdjen", src["success_count"])


# ------------------------------------------------------------------ 9. tests never touch another database
def test_the_suite_runs_only_on_its_own_new_database():
    import psycopg
    from tests import conftest
    name = db.val("select current_database()")
    assert name == conftest.TEST_DB and name.startswith("studio_test_") and name != "studio_test"
    assert_isolated_test_db()               # passes here; anywhere else it stops the run before any TRUNCATE
    # any other database — even one called like a test database, on the same local server — is refused
    with psycopg.connect(conftest.ADMIN_URL) as other:
        assert conftest.isolation_problem(other)
    fake = f"studio_test_{conftest.secrets.token_hex(4)}"
    with psycopg.connect(conftest.ADMIN_URL, autocommit=True) as a:
        a.execute(f'create database "{fake}"')                  # someone else's database, no token
    try:
        with psycopg.connect(conftest.ADMIN_URL.replace("/postgres?", f"/{fake}?")) as c2:
            assert "oznaku" in conftest.isolation_problem(c2) or "nije baza" in conftest.isolation_problem(c2)
        assert conftest.drop_run_db(conftest.ADMIN_URL, fake) is False   # never dropped without this run's token
        with pytest.raises(RuntimeError):
            conftest.create_run_db(conftest.ADMIN_URL, fake)          # an existing name is never reused or dropped
        with psycopg.connect(conftest.ADMIN_URL) as a:
            assert a.execute("select 1 from pg_database where datname = %s", [fake]).fetchone()
    finally:
        with psycopg.connect(conftest.ADMIN_URL, autocommit=True) as a:
            a.execute(f'drop database if exists "{fake}"')          # this test's own throw-away database
