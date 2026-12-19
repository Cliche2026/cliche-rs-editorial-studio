"""PR 35 — second review of the owner (2026-12-18, points 2-6; point 1 is in test_pr35_review_fixes).

SIMULATED: made-up test addresses; the network is replaced by a recorder that answers locally (nothing leaves the
machine). No AI call, no paid service."""
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from app import db
from app.migrate import MIG_DIR
from app.services import brand_library as bl
from app.services import brand_store, images, product_sources as ps, webget
from tests.test_pr35_brand_library import _login
from tests.test_pr35_review_fixes import _memory, c

REAL_IMAGES_GET = images._get
REAL_WEBGET_GET = webget.get


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("mreža nije dozvoljena u ovim testovima")
    monkeypatch.setattr(webget, "get", refuse)
    monkeypatch.setattr(images, "_get", refuse)


def _g(url: str, ids: dict, name="Advanced Génifique") -> dict:
    return {"url": url, "host": bl.host_of(url), "product_name": name, "product_norm": bl.product_norm("Lancôme", name),
            "variant": "30 ml", "variant_key": "30ml", "volume": "30ml", "identifiers": ids, "found_via": "test"}


# ------------------------------------------------------------------ 2. contradicting identifiers are never merged
def test_different_gtins_on_one_page_stay_two_rows():
    b = brand_store.ensure_brand("Lancôme")
    url = "https://lancome.example/genifique"
    a = brand_store.upsert_page(b["id"], None, _g(url, {"gtin13": "3614273069540"}), article_id=None, success=True)
    z = brand_store.upsert_page(b["id"], None, _g(url, {"gtin13": "3614273069557"}), article_id=None, success=True)
    assert a["id"] != z["id"]
    rows = db.all("select id_key, identifiers from brand_product_pages where url = %s order by id_key", [url])
    assert len(rows) == 2 and rows[0]["identifiers"] != rows[1]["identifiers"]
    # the same GTIN written as EAN-13 is the same product: it joins its own row, never the other one
    e = brand_store.upsert_page(b["id"], None, _g(url, {"ean": "3614273069540"}), article_id=None, success=True)
    assert e["id"] == a["id"] and e["success_count"] == 2
    assert db.val("select count(*) from brand_product_pages where url = %s", [url]) == 2


def test_only_identifiers_of_the_same_kind_are_compared():
    b = brand_store.ensure_brand("Lancôme")
    url = "https://lancome.example/genifique-2"
    a = brand_store.upsert_page(b["id"], None, _g(url, {"gtin13": "3614273069540", "mpn": "LC-123"}), article_id=None)
    # the same MPN joins (a shared value); a shop's SKU is never compared (third review: a SKU alone is no proof either)
    m = brand_store.upsert_page(b["id"], None, _g(url, {"mpn": "lc-123", "sku": "shop-998"}), article_id=None)
    assert a["id"] == m["id"]
    assert set(db.val("select identifiers from brand_product_pages where id = %s", [a["id"]])) == {"gtin13", "mpn", "sku"}
    # a second, different MPN is a contradiction: its own row
    m2 = brand_store.upsert_page(b["id"], None, _g(url, {"mpn": "LC-999"}), article_id=None)
    assert m2["id"] != a["id"]
    assert bl.ids_conflict(bl.comparable_ids({"mpn": "LC-123"}), bl.comparable_ids({"mpn": " lc-123 "})) == ""
    assert bl.ids_conflict(bl.comparable_ids({"ean": "3614273069540"}), bl.comparable_ids({"gtin14": "03614273069540"})) == ""


def test_a_page_with_another_gtin_is_not_offered_to_this_product():
    b = brand_store.ensure_brand("Lancôme")
    url = "https://lancome.example/genifique-3"
    brand_store.upsert_page(b["id"], None, _g(url, {"gtin13": "3614273069557"}), article_id=None, success=True)
    mem = _memory("Lancôme")
    mine = {"brand": "Lancôme", "name": "Advanced Génifique", "size": "30 ml", "gtin13": "3614273069540"}
    assert [u for u, _, _ in mem.extra_pages(mine, {"extra": {}})] == []


def test_merging_brands_keeps_contradicting_pages_apart():
    own = _login("owner@test.rs")
    a = brand_store.ensure_brand("Lancome Paris")
    z = brand_store.ensure_brand("Lancôme")
    url = "https://lancome.example/genifique-4"
    brand_store.upsert_page(a["id"], None, _g(url, {"gtin13": "3614273069540"}), article_id=None)
    brand_store.upsert_page(z["id"], None, _g(url, {"gtin13": "3614273069557"}), article_id=None)
    p = c.get(f"/api/brands/{a['id']}/merge-preview?into_id={z['id']}", headers=own)
    assert p.status_code == 200 and p.json()["pages_shared"] == 0 and p.json()["pages_moved"] == 1
    r = c.post(f"/api/brands/{a['id']}/merge", json={"into_id": str(z["id"])}, headers=own)
    assert r.status_code == 200, r.text
    assert db.val("select count(*) from brand_product_pages where url = %s and brand_id = %s", [url, z["id"]]) == 2


# ------------------------------------------------------------------ 3. no request ever reaches a rejected or paused domain
def _recorder(monkeypatch, sent: list, redirects: dict):
    """The network replaced by a local recorder: every request that would leave the machine is written down."""
    monkeypatch.setattr(images, "_get", REAL_IMAGES_GET)
    monkeypatch.setattr(webget, "get", REAL_WEBGET_GET)
    monkeypatch.setattr(webget, "curl_requests", None)
    monkeypatch.setattr(webget, "check_public_url", lambda url: "203.0.113.10")

    def once(url, ip, accept, limit, timeout, stats):
        sent.append(url)
        stats["bytes"] = stats.get("bytes", 0) + 10
        if url.endswith("/robots.txt"):
            return 404, "text/plain", None, b""
        for start, target in redirects.items():
            if url.startswith(start):
                return 302, "text/html", target, b""
        return 200, "text/html", None, b"<html><body>Vichy Mineral 89</body></html>"
    monkeypatch.setattr(webget, "_httpx_once", once)


def _vichy_search(reject: str = "", pause: str = "") -> ps.ProductSearch:
    b = brand_store.ensure_brand("Vichy")
    if reject:
        s = brand_store.upsert_source(b["id"], reject, "", kind="prodavac", trust="otkriven", country="", origins=["nina"], article_id=None)
        db.exec("update brand_sources set trust_status = 'odbijen', owner_edited = true where id = %s", [s["id"]])
    if pause:
        db.exec("""insert into source_checks(mode, url, host, level, outcome, pause_level, pause_key, pause_until)
                   values ('produkcija', %s, %s, 'stranica', 'previse_zahteva', 'domen', %s, now() + interval '400 days')""",
                [f"https://{pause}/", pause, bl.pause_key("domen", f"https://{pause}/")])
    mem = _memory("Vichy")
    p = {"brand": "Vichy", "name": "Minéral 89"}
    return ps.ProductSearch(p, {"extra": {"products": [p]}}, set(), lambda c_, d: None, memory=mem)


def test_no_request_reaches_a_rejected_domain_first_or_after_a_redirect(monkeypatch):
    sent: list[str] = []
    _recorder(monkeypatch, sent, {"https://www.vichy.example/go": "https://bad-shop.example/mineral-89"})
    srch = _vichy_search(reject="bad-shop.example")
    net = ps.Budget(requests=10, max_bytes=5_000_000, seconds=30, per_request=5)
    with pytest.raises(images.ImageRejected, match="odbila"):
        net.get("https://bad-shop.example/mineral-89", "text/html", 100_000, gate=srch._gate)
    assert sent == []      # not even its robots.txt
    with pytest.raises(images.ImageRejected, match="odbila"):
        net.get("https://www.vichy.example/go", "text/html", 100_000, gate=srch._gate)
    assert sent == ["https://www.vichy.example/robots.txt", "https://www.vichy.example/go"]
    assert not any("bad-shop" in u for u in sent)
    # the refusal is not remembered for another product: a search without the library may still be told the truth
    assert ("https://bad-shop.example/mineral-89", "text/html") not in net._cache


def test_no_request_reaches_a_paused_domain_even_after_a_redirect(monkeypatch):
    sent: list[str] = []
    _recorder(monkeypatch, sent, {"https://www.vichy.example/go": "https://slow-shop.example/m89"})
    srch = _vichy_search(pause="slow-shop.example")
    net = ps.Budget(requests=10, max_bytes=5_000_000, seconds=30, per_request=5)
    with pytest.raises(images.ImageRejected, match="privremeno nedostupan"):
        net.get("https://www.vichy.example/go", "text/html", 100_000, gate=srch._gate)
    assert not any("slow-shop" in u for u in sent)


def test_the_search_itself_uses_the_gate(monkeypatch):
    sent: list[str] = []
    _recorder(monkeypatch, sent, {"https://www.vichy.example/go": "https://bad-shop.example/mineral-89"})
    srch = _vichy_search(reject="bad-shop.example")
    budget = ps.Budget(requests=10, max_bytes=5_000_000, seconds=30, per_request=5)
    srch.net = ps.BudgetView(budget, None)
    srch.net.gate = srch._gate
    srch._open("https://www.vichy.example/go", "Miličin link proizvoda")
    assert srch.attempts[-1]["ok"] is False and not any("bad-shop" in u for u in sent)
    # the outcome is a gate stop, never a check that would pause the allowed site
    assert bl.outcome_of(srch.attempts[-1]["result"])[0] == "ogranicenje"


# ------------------------------------------------------------------ 4. a token or signature in the path is never stored
SECRET_PATHS = [
    ("https://cdn.example/download/token/AbC123xYz789QwE456rTy012/serum.jpg", "AbC123xYz789QwE456rTy012"),
    ("https://shop.example/s/9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08/p", "9f86d081884c7d659a2feaa0c55ad015"),
    ("https://img.example/eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abcDEF123/p.jpg", "eyJhbGciOiJIUzI1NiJ9"),
    ("https://img.example/sig=Zx81kQ0aPp/photo.jpg", "Zx81kQ0aPp"),
]


@pytest.mark.parametrize("url,secret", SECRET_PATHS)
def test_secret_path_segments_never_reach_keys_or_notes(url, secret):
    assert bl.clean_url(url) == ""                    # such an address is never kept as a page or a photo
    for level in ("fotografija", "stranica", "sekcija", "domen"):
        assert secret not in bl.pause_key(level, url)
    assert secret not in bl.safe_key(url) and secret not in bl.scrub(f"preuzimanje {url} nije uspelo")
    # the same secret path always gives the same masked key (a pause still works); a fingerprinted one differs per
    # secret, a "name=value" segment is cut to "…" (stricter: such addresses share one pause)
    assert bl.safe_key(url) == bl.safe_key(url)
    if "…h" in bl.safe_key(url):
        assert bl.safe_key(url) != bl.safe_key(url.replace(secret, secret[::-1]))


def test_product_slugs_and_models_are_not_mistaken_for_secrets():
    for url in ("https://www.lancome.example/advanced-genifique-serum-30ml", "https://volvo.example/rs/xc90",
                "https://www.samsung.example/rs/smartphones/galaxy-s25-ultra/buy/", "https://el.example/p/double-wear-1w1-bone"):
        assert bl.clean_url(url) and "…h" not in bl.safe_key(url) and "…h" not in bl.pause_key("sekcija", url)


def test_bare_tokens_in_notes_are_masked():
    note = bl.scrub("odgovor: Bearer abcdefghijklmnop12 token=xyz123 eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abc")
    for s in ("abcdefghijklmnop12", "xyz123", "eyJhbGci"):
        assert s not in note


def test_a_failed_check_of_a_secret_path_stores_no_secret():
    url, secret = SECRET_PATHS[0]
    mem = _memory("Vichy")
    b = brand_store.ensure_brand("Vichy")
    with db.tx() as cn:
        brand_store._check_row(cn, mem, b["id"], None, None, url, "fotografija", "odbijeno", code=403,
                               note=f"{url} vratio 403", pause_level="fotografija",
                               pause_key=bl.pause_key("fotografija", url), pause_s=3600)
    blob = str(db.all("select * from source_checks"))
    assert secret not in blob and "…h" in blob
    # the pause still applies to that photo (the masked key is stable)
    assert brand_store.load({"extra": {"products": [{"brand": "Vichy", "name": "x"}]}}).paused(url, photo=True)
    # and a reason the owner writes with such an address goes to the audit without the secret
    own = _login("owner@test.rs")
    s = brand_store.upsert_source(b["id"], "vichy.example", "", kind="zvanicni", trust="verovatan", country="", origins=["nina"], article_id=None)
    assert c.patch(f"/api/brand-sources/{s['id']}", json={"reason": f"vidi {url}"}, headers=own).status_code == 200
    assert secret not in str(db.all("select details from audit_logs")) + str(db.all("select * from brand_sources"))


# ------------------------------------------------------------------ 5. migration 027 upgrades an earlier 026
def test_027_upgrades_the_first_draft_of_026_without_losing_rows():
    up = (MIG_DIR / "027_brand_library_upgrade.sql").read_text()
    assert "drop table" not in up.lower() and "delete from" not in up.lower() and "drop column" not in up.lower()
    b = brand_store.ensure_brand("Volvo")
    # the structure of the first PR 35 draft (713a8c4): no variant/volume/identity, one page per brand+address, int wait
    with db.tx() as cn:
        cn.execute("""alter table brand_product_pages drop constraint if exists brand_product_pages_identity;
                      alter table brand_product_pages drop column id_key, drop column variant_key, drop column volume;
                      alter table brand_product_pages add constraint brand_product_pages_brand_id_url_key unique (brand_id, url);
                      alter table source_checks alter column retry_after_s type int;
                      alter table brands drop column edited_by, drop column edited_role;
                      alter table brand_sources drop column edited_by, drop column edited_role;""")
        cn.execute("""insert into brand_product_pages(brand_id, url, host, product_name, product_norm)
                      values (%s, 'https://volvo.example/rs/xc90', 'volvo.example', 'XC90', 'volvoxc90')""", [b["id"]])
    with db.tx() as cn:
        cn.execute(up)
    with db.tx() as cn:
        cn.execute(up)     # a second run changes nothing
    assert db.val("select count(*) from brand_product_pages where url = 'https://volvo.example/rs/xc90'") == 1
    assert db.val("select data_type from information_schema.columns where table_name = 'source_checks' and column_name = 'retry_after_s'") == "bigint"
    assert [r["conname"] for r in db.all("select conname from pg_constraint where conrelid = 'brand_product_pages'::regclass and contype = 'u'")] \
        == ["brand_product_pages_identity"]
    # the old one-page-per-address rule is gone: two models on that page are two rows again
    brand_store.upsert_page(b["id"], None, {"url": "https://volvo.example/rs/xc90", "host": "volvo.example", "product_name": "XC60",
                                            "product_norm": "volvoxc60", "identifiers": {}}, article_id=None)
    assert db.val("select count(*) from brand_product_pages where url = 'https://volvo.example/rs/xc90'") == 2


def test_027_refuses_a_structure_it_cannot_bring_to_the_final_form():
    up = (MIG_DIR / "027_brand_library_upgrade.sql").read_text()
    db.exec("alter table brand_product_pages add constraint extra_rule unique (brand_id, host, url)")
    try:
        # third review, point 4: an unknown uniqueness rule is never dropped: the migration stops and changes nothing
        with pytest.raises(psycopg.Error, match="extra_rule"):
            with db.tx() as cn:
                cn.execute(up)
        assert db.val("select count(*) from pg_constraint where conname = 'extra_rule'") == 1
    finally:
        db.exec("alter table brand_product_pages drop constraint if exists extra_rule")
    # a missing table is refused and nothing changes (the migration's own transaction rolls back)
    with pytest.raises(psycopg.Error):
        with db.tx() as cn:
            cn.execute("alter table brand_product_pages rename to brand_product_pages_x")
            cn.execute(up)
    assert db.val("select to_regclass('public.brand_product_pages') is not null")


# ------------------------------------------------------------------ 6. a Retry-After past 365 days is honoured in full
def test_retry_after_of_400_days_and_200_years():
    assert bl.pause_for("domen", "previse_zahteva", retry_after=400 * 86400) == 400 * 86400
    assert brand_store.pause_until(200 * 365 * 86400) == brand_store.NO_END
    assert brand_store.pause_until(10 ** 30) == brand_store.NO_END
    long = brand_store.pause_until(400 * 86400)
    assert long > datetime.now(timezone.utc) + timedelta(days=399)


def test_an_old_row_with_a_long_pause_still_pauses():
    key = bl.pause_key("domen", "https://slow.example/")
    db.exec("""insert into source_checks(mode, url, host, level, outcome, retry_after_s, pause_level, pause_key, pause_until, created_at)
               values ('produkcija', 'https://slow.example/', 'slow.example', 'stranica', 'previse_zahteva', %s, 'domen', %s,
                       now() + interval '200 days', now() - interval '500 days')""", [700 * 86400, key])
    mem = _memory("Vichy")
    assert mem.paused("https://slow.example/any/page")
    own = _login("owner@test.rs")
    b = brand_store.ensure_brand("Vichy")
    s = brand_store.upsert_source(b["id"], "slow.example", "", kind="prodavac", trust="otkriven", country="", origins=["nina"], article_id=None)
    view = c.get(f"/api/brands/{b['id']}", headers=own).json()
    src = next(x for x in view["sources"] if x["id"] == str(s["id"]))
    assert src["pause"] and src["pause"]["level"] == "domen"
    # "try again" never lifts a site's own Retry-After, however long
    r = c.post(f"/api/brand-sources/{s['id']}/retry", json={"reason": "probaj"}, headers=own)
    assert mem.paused("https://slow.example/any/page") and brand_store.load(
        {"extra": {"products": [{"brand": "Vichy", "name": "x"}]}}).paused("https://slow.example/any/page"), r.text


def test_a_huge_retry_after_is_recorded_as_a_pause_without_end():
    mem = _memory("Vichy")
    b = brand_store.ensure_brand("Vichy")
    url = "https://slow2.example/p"
    with db.tx() as cn:
        brand_store._check_row(cn, mem, b["id"], None, None, url, "stranica", "previse_zahteva", code=429, retry=10 ** 30,
                               note="429", pause_level="domen", pause_key=bl.pause_key("domen", url),
                               pause_s=bl.pause_for("domen", "previse_zahteva", retry_after=10 ** 30))
    row = db.one("select retry_after_s, pause_until from source_checks where host = 'slow2.example'")
    assert row["retry_after_s"] == bl.FOREVER and row["pause_until"].year == 9999
    assert brand_store.load({"extra": {"products": [{"brand": "Vichy", "name": "x"}]}}).paused(url)
