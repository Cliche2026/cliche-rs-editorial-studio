"""Owner 2026-12-17: Nina finds original product photos in every Cliché category.

SIMULATED: every brand site here is a small local web server (hosts like volvocars.test answer from this machine).
No test opens the real internet: the build sandbox cannot reach brand sites. The real check is the owner's
"Testiraj pronalaženje fotografija" button on the server."""
import http.server
import io
import threading

import pytest
from PIL import Image
from psycopg.types.json import Jsonb

from app import db
from app.agents import handlers as h
from app.services import images, photo_test, product_sources as ps, webget


def _jpeg(w=1600, h=900, color=(90, 100, 110)) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (w, h), color).save(b, "JPEG")
    return b.getvalue()


JPG = _jpeg()
_PHOTOS: dict[str, bytes] = {}


def _photo(path: str, w: int = 1600, h: int = 900) -> bytes:
    """A different picture for every address (a pattern of blocks), so two addresses are never duplicates by accident."""
    if path not in _PHOTOS:
        import hashlib
        seed = hashlib.sha256(path.encode()).digest()
        img = Image.new("RGB", (w, h), (seed[0], seed[1], seed[2]))
        from PIL import ImageDraw
        d = ImageDraw.Draw(img)   # Nina V10: a photograph-like scene of blocks, not a flat packshot background
        for by in range(4):
            for bx in range(8):
                v = seed[(by * 8 + bx) % 32]
                d.rectangle((bx * w // 8, by * h // 4, (bx + 1) * w // 8 - 1, (by + 1) * h // 4 - 1), fill=(v, 255 - v, (v * 7) % 256))
        b = io.BytesIO()
        img.save(b, "JPEG")
        _PHOTOS[path] = b.getvalue()
    return _PHOTOS[path]


def _page(title: str, img: str, extra: str = "") -> bytes:
    return (f"<html><head><title>{title}</title><meta property='og:image' content='{img}'></head>"
            f"<body>{extra}</body></html>").encode()


SITES: dict[str, dict[str, tuple[int, str, bytes]]] = {}
html_ = lambda b: (200, "text/html", b)  # noqa: E731
SEEN: list[str] = []


class _H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        host = (self.headers.get("Host") or "").split(":")[0].removeprefix("www.")
        SEEN.append(host + self.path)
        site = SITES.get(host, {})
        status, ctype, body, *more = site.get(self.path) or (
            (200, "image/jpeg", _photo(self.path)) if self.path.endswith(".jpg") and host in SITES else (404, "text/html", b""))
        self.send_response(status)
        for k, val in (more[0] if more else {}).items():   # optional response headers (PR 35: Retry-After)
            self.send_header(k, val)
        if status in (301, 302):
            self.send_header("Location", body.decode())
            body = b""
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture
def web(monkeypatch):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    monkeypatch.setattr(webget, "check_public_url", lambda url: "127.0.0.1")   # every *.test name -> this machine
    u = lambda host, path="": f"http://{host}:{port}{path}"  # noqa: E731
    html = html_
    SITES.clear()
    SEEN.clear()
    SITES.update({
        # cars: Milica's link works (and the brand's site is also a cited source: it used to be blocked as "media")
        "volvocars.test": {"/rs/xc90": html(_page("Volvo XC90", "/m/xc90-nordic-core.jpg"))},
        # Milica's link refused (403): the brand's sitemap names the model page
        "audi.test": {"/rs/q7": (403, "text/html", b"Access Denied"),
                      "/robots.txt": (200, "text/plain", f"User-agent: *\nSitemap: {u('audi.test', '/sitemap.xml')}\n".encode()),
                      "/sitemap.xml": (200, "application/xml", f"<urlset><url><loc>{u('audi.test', '/rs/modeli/a4/')}</loc></url>"
                                       f"<url><loc>{u('audi.test', '/rs/modeli/q7-suv/')}</loc></url></urlset>".encode()),
                      "/rs/modeli/q7-suv/": html(_page("Audi Q7", "/m/q7.jpg"))},
        # link removed as gone (404): not retried; sitemap index -> models sitemap -> the X3 page
        "bmw.test": {"/sitemap.xml": (200, "application/xml", f"<sitemapindex><sitemap><loc>{u('bmw.test', '/sm-news.xml')}</loc></sitemap>"
                                      f"<sitemap><loc>{u('bmw.test', '/sm-models.xml')}</loc></sitemap></sitemapindex>".encode()),
                     "/sm-models.xml": (200, "application/xml", f"<urlset><url><loc>{u('bmw.test', '/rs/x3/')}</loc></url></urlset>".encode()),
                     "/rs/x3/": html(_page("BMW X3", "/m/x3-20-xdrive.jpg"))},
        "mercedes-benz.test": {"/rs/glc": html(_page("Mercedes GLC", "/m/glc-220d.jpg"))},
        # no link at all; the text cites the brand's home page: the sitemap finds the model
        "lexus.test": {"/": html(b"<html><body>Lexus</body></html>"),
                       "/sitemap.xml": (200, "application/xml", f"<urlset><url><loc>{u('lexus.test', '/rs/modeli/nx-350h/')}</loc></url></urlset>".encode()),
                       "/rs/modeli/nx-350h/": html(_page("Lexus NX", "/m/nx.jpg"))},
        # beauty, fashion, tech, travel
        "loreal-paris.test": {"/sr-rs/maskara/telescopic": html(b"""<html><head><script type="application/ld+json">
            {"@type":"Product","name":"Telescopic","image":["/m/telescopic-maskara.jpg"]}</script></head></html>""")},
        "zara.test": {"/rs/sr/vuneni-kaput-p0123.html": html(b"""<html><body><picture>
            <source srcset="/m/kaput-1000.jpg 1000w, /m/kaput-2000.jpg 2000w"><img src="/m/kaput-400.jpg"></picture></body></html>""")},
        "samsung.test": {"/rs/smartphones/galaxy-s25-ultra/": html(_page("Galaxy S25 Ultra", "/m/galaxy-s25-ultra.jpg"))},
        "hotelmoskva.test": {"/sobe/": html(_page("Hotel Moskva sobe", "/m/soba.jpg"))},
        # an independent portal the text cites: never opened
        "automagazin.test": {"/test-rav4": html(_page("Test RAV4", "/m/rav4.jpg"))},
    })
    yield u
    srv.shutdown()


BODY = """Uvod: porodica se pakuje za planinu, a Volvo [XC90 Nordic Core]({xc90}) prima sve.

## Kad se spisak putnika produži

Audi Q7 nudi treći red sedišta. BMW X3 20 xDrive je kompaktniji.

Mercedes-Benz GLC 220 d 4MATIC je izbor za grad, a Lexus NX 350h FWD za tihe hibridne vožnje.

## Šta još ide u gepek

- L'Oréal Paris Telescopic maskara za hladne dane
- Zara vuneni kaput
- Samsung Galaxy S25 Ultra za fotografije sa staze

Noćenje? Hotel Moskva u centru Beograda. Za proveru, pročitajte i test Toyota RAV4."""


def _article(u, products, body=None, sources=None, link_check=None, run_id=None) -> tuple[str, dict]:
    a = db.one("insert into articles(kind, title, state) values ('article', 'Zimski put', 'awaiting_approval') returning id")
    extra = {"products": products, "link_check": link_check or []}
    body = body or BODY.format(xc90=u("volvocars.test", "/rs/xc90"))
    vid = db.val("""insert into article_versions(article_id, version_no, author_kind, headline, body_md, slug, seo_title,
                    meta_description, sources, extra, run_id) values (%s, 0, 'agent', 'Zimski put', %s, %s, 'SEO', 'Meta', %s, %s, %s)
                    returning id""", [a["id"], body, "zima-" + str(a["id"])[:8], Jsonb(sources or []), Jsonb(extra), run_id])
    db.exec("update articles set current_version_id = %s where id = %s", [vid, a["id"]])
    return str(a["id"]), db.one("select * from article_versions where id = %s", [vid])


def _all_products(u):
    return [
        {"brand": "Volvo", "name": "XC90 Nordic Core", "url": u("volvocars.test", "/rs/xc90"), "link_ok": True},
        {"brand": "Audi", "name": "Q7", "url": u("audi.test", "/rs/q7"), "link_ok": True},
        {"brand": "BMW", "name": "X3 20 xDrive", "url_removed": u("bmw.test", "/x3-staro"), "link_ok": False},
        {"brand": "Mercedes-Benz", "name": "GLC 220 d 4MATIC", "url": u("mercedes-benz.test", "/rs/glc"), "link_ok": True},
        {"brand": "Lexus", "name": "NX 350h FWD", "link_ok": False},
        {"brand": "L'Oréal Paris", "name": "Telescopic maskara", "url": u("loreal-paris.test", "/sr-rs/maskara/telescopic"), "link_ok": True},
        {"brand": "Zara", "name": "vuneni kaput", "url": u("zara.test", "/rs/sr/vuneni-kaput-p0123.html"), "link_ok": True},
        {"brand": "Samsung", "name": "Galaxy S25 Ultra", "url": u("samsung.test", "/rs/smartphones/galaxy-s25-ultra/"), "link_ok": True},
    ]


SOURCES = lambda u: [{"url": u("volvocars.test", "/rs/xc90"), "title": "Volvo XC90"},  # noqa: E731
                     {"url": u("lexus.test", "/"), "title": "Lexus Srbija"},
                     {"url": u("automagazin.test", "/test-rav4"), "title": "Test RAV4"}]


# ------------------------------------------------------------------ classification (no network)
@pytest.mark.parametrize("url,brand,kind", [
    ("https://www.volvocars.com/rs/xc90", "Volvo", "brend"),
    ("https://www.audi.rs/rs/web/sr/modeli/q7.html", "Audi", "brend"),
    ("https://www.bmw.rs/sr/all-models/x3.html", "BMW", "brend"),
    ("https://press.bmwgroup.com/serbia/photo", "BMW", "press"),
    ("https://www.mercedes-benz.rs/passengercars/glc", "Mercedes-Benz", "brend"),
    ("https://www.lexus.rs/press/nx", "Lexus", "press"),
    ("https://www.loreal-paris.rs/maskara", "L'Oréal Paris", "brend"),
    ("https://www.zara.com/rs/sr/kaput-p0123.html", "Zara", "brend"),
    ("https://shop.mango.com/rs/zene/kaput", "Mango", "brend"),
    ("https://www.samsung.com/rs/smartphones/galaxy-s25-ultra/", "Samsung", "brend"),
    ("https://www.hotelmoskva.rs/sobe", "Hotel Moskva", "brend"),
    ("https://www.dm.rs/loreal-telescopic-p3600523", "L'Oréal Paris", "prodavac"),
    # not the brand's site and not a shop: an unknown, unconfirmed source (owner's review 2026-12-17: a blog about BMW
    # is neither BMW nor a shop; it used to be called a "shop")
    ("https://www.bmwblog.com/x3-review", "BMW", "nepoznat"),
    ("https://www.audible.com/x", "Audi", "nepoznat"),             # "audi" inside another word is not Audi
    ("https://www.hotels.com/moskva", "Hotel Moskva", "nepoznat"),   # "hotel" alone names no brand
    ("https://www.carsguide.example/volvo-xc90", "Volvo", "nepoznat"),
    ("https://www.vogue.com/article/x", "Zara", "medij"),
    ("https://www.blic.rs/auto/volvo", "Volvo", "medij"),
])
def test_classify_official_sites_for_every_category(url, brand, kind):
    assert ps.classify(url, brand, images.MEDIA_HOSTS) == kind


def test_classify_is_for_this_products_brand_and_needs_evidence_for_shops():
    # a Volvo page is not a source for the BMW in the same text
    assert ps.classify("https://www.volvocars.com/rs/xc90", "BMW", set(), other_brands=["Volvo", "BMW"]) == "drugi_brend"
    # an unknown site becomes a shop only with evidence on the page (a product with an offer)
    page = '<script type="application/ld+json">{"@type":"Product","name":"X","offers":{"price":"10"}}</script>'
    assert ps.classify("https://www.example-shop.rs/maskara-telescopic", "L'Oréal Paris", set()) == "nepoznat"
    assert ps.classify("https://www.example-shop.rs/maskara-telescopic", "L'Oréal Paris", set(), page=page) == "prodavac"
    # a name match is only a presumption, and it says so
    assert ps.KIND_LABEL["brend"].startswith("pretpostavljeni")


def test_cited_brand_sites_are_no_longer_media_but_cited_portals_are():
    v = {"extra": {"products": [{"brand": "Volvo", "name": "XC90", "url": "https://www.volvocars.com/rs/xc90"}]},
         "sources": [{"url": "https://www.volvocars.com/rs/xc90"}, {"url": "https://www.automagazin.rs/test"},
                     {"url": "https://www.volvocars.com/rs/press"}]}
    media = ps.media_hosts_for(v)
    assert "volvocars.com" not in media and "automagazin.rs" in media and "vogue.com" in media


def test_photo_places_without_headings():
    v = {"body_md": "Prvi pasus o zimi.\n\nNova Telescopic maskara iz L'Oréala daje volumen.\n\nKraj.",
         "extra": {"products": [{"brand": "L'Oréal Paris", "name": "Telescopic maskara", "link_ok": False}]}}
    v["body_md"] = v["body_md"].replace("Nova Telescopic maskara", "Nova Telescopic maskara")
    slots = h._product_slots(v, [])
    assert slots[0]["after_heading"] == "¶ Telescopic maskara"
    parts = images.compose(v["body_md"], [{"id": 1, "placement": slots[0]["after_heading"], "sort": 0}])
    assert [("asset" in p) for p in parts] == [False, True, False]
    assert parts[0]["md"].endswith("daje volumen.")


# ------------------------------------------------------------------ photo test, all categories (simulated sites)
def test_photo_test_finds_every_category_and_blocks_media(web, monkeypatch):
    u = web
    prods = _all_products(u) + [
        {"brand": "Hotel Moskva", "name": "Hotel Moskva", "url": u("hotelmoskva.test", "/sobe/"), "link_ok": True},
        {"brand": "Toyota", "name": "RAV4", "url": u("automagazin.test", "/test-rav4"), "link_ok": True},
    ]
    monkeypatch.setattr(photo_test, "MAX_PRODUCTS", 12)
    aid, v = _article(u, prods, sources=SOURCES(u),
                      link_check=["Proizvod „BMW X3 20 xDrive“ nema ispravan link: stranica ne postoji (404)"])
    rep = photo_test.run(aid)
    by = {p["product"]: p for p in rep["products"]}
    found = {k for k, p in by.items() if p["candidates"]}
    assert found == {"Volvo XC90 Nordic Core", "Audi Q7", "BMW X3 20 xDrive", "Mercedes-Benz GLC 220 d 4MATIC",
                     "Lexus NX 350h FWD", "L'Oréal Paris Telescopic maskara", "Zara vuneni kaput",
                     "Samsung Galaxy S25 Ultra", "Hotel Moskva Hotel Moskva"}
    # primary first, then the fallback that worked
    assert [p["role"] for p in by["Audi Q7"]["pages"]][0] == "Miličin link za proizvod"
    assert by["Audi Q7"]["pages"][0]["ok"] is False and "403" in by["Audi Q7"]["pages"][0]["result"]
    assert by["Audi Q7"]["candidates"][0]["source_role"] == "stranica modela iz mape sajta brenda"
    assert by["BMW X3 20 xDrive"]["candidates"][0]["page_url"].endswith("/rs/x3/")
    assert not any("x3-staro" in s for s in SEEN)   # a page that is gone (404) is not opened again
    assert by["Lexus NX 350h FWD"]["candidates"][0]["page_url"].endswith("/nx-350h/")
    assert by["Volvo XC90 Nordic Core"]["candidates"][0]["source_kind"] == "pretpostavljeni zvanični sajt brenda"
    # the independent portal stays blocked and is never requested
    rav = by["Toyota RAV4"]
    assert not rav["candidates"] and rav["pages"][0]["kind"].startswith("medijski") and not any("automagazin" in s for s in SEEN)
    # places: a paragraph when no heading names the product
    assert by["Mercedes-Benz GLC 220 d 4MATIC"]["placement_kind"] == "pasus"
    assert by["Zara vuneni kaput"]["placement_kind"] == "pasus"
    assert all(c["label"] == "Nepotvrđen kandidat" for p in rep["products"] for c in p["candidates"])


# ------------------------------------------------------------------ production: no stand-ins, no blind picks
def _illustration(prompt, kw) -> bool:
    """Cliché's AI editorial illustration of a place in the text: the mood only, no product, never the cover."""
    return kw.get("role") == "inline" and prompt.startswith("Editorial magazine illustration") and "no object that could be read as a product" in prompt


def _research(monkeypatch, identity="tacan", fail=False):
    from app.agents import mock
    monkeypatch.setattr(h, "_research_enabled", lambda: True)
    monkeypatch.setattr(h, "_stock", lambda: ("pixabay", "kljuc"))
    monkeypatch.setattr(images, "stock_search", lambda *a: pytest.fail("Pixabay se ne koristi za tekst o proizvodima"))
    ai = []   # owner 2026-12-29: only Cliché's own labelled illustration (no product) may stand in a place, never a product
    monkeypatch.setattr(h, "_ai_image", lambda prompt, *a, **k: (ai.append(1) if not _illustration(prompt, k) else None, (None, None))[1])
    orig = mock.GENERATORS["designer"]

    def gen(ctx):
        if ctx.get("pick"):
            if fail:
                raise RuntimeError("model nije odgovorio")
            out = orig(ctx)
            for p in out["picks"]:
                p["identity"] = identity
            return out
        return {**orig(ctx), "featured_photo": {"source": "ai", "image_prompt": "car"}, "brand_pages": []}
    monkeypatch.setitem(mock.GENERATORS, "designer", gen)
    return ai


def test_product_text_uses_only_product_photos(web, monkeypatch):
    ai = _research(monkeypatch)
    aid, v = _article(web, _all_products(web)[:5], sources=SOURCES(web),
                      link_check=["Proizvod „BMW X3 20 xDrive“ nema ispravan link: stranica ne postoji (404)"])
    h.design(aid, move_state=False)
    rows = db.all("select * from visual_assets where article_id = %s and active and social_post_id is null order by sort", [aid])
    feat = next(r for r in rows if r["is_primary"])
    inline = [r for r in rows if r["format"] == "web_inline"]
    assert feat["third_party"] and feat["origin"] != "ai_generated" and not ai
    assert len(inline) >= 3 and all(r["origin"] == "source_image" for r in inline)
    assert all("nisu automatski potvrđeni" in r["license"] and "pripada" not in r["license"] for r in inline)
    assert any(r["placement"].startswith("¶") for r in inline)


def test_failed_visual_check_takes_nothing(web, monkeypatch):
    ai = _research(monkeypatch, fail=True)
    aid, _ = _article(web, _all_products(web)[:1])
    h.design(aid, move_state=False)
    assert db.val("select count(*) from visual_assets where article_id = %s and active and third_party", [aid]) == 0
    assert not ai   # and no AI stand-in for the product, featured included
    note = db.val("select meta->>'visual_note' from articles where id = %s", [aid])
    assert "vizuelna provera nije uspela" in note and "AI i besplatne fotografije se za tekstove o proizvodima ne koriste" in note


def test_unsure_identity_is_not_used(web, monkeypatch):
    _research(monkeypatch, identity="slican")
    aid, _ = _article(web, _all_products(web)[:1])
    h.design(aid, move_state=False)
    assert db.val("select count(*) from visual_assets where article_id = %s and active and third_party", [aid]) == 0
    assert "drugi model ili varijanta" in db.val("select meta->>'visual_note' from articles where id = %s", [aid])


# ------------------------------------------------------------------ owner's review 2026-12-17 (round 2)
def test_photo_addresses_that_fail_do_not_stop_the_search(web, monkeypatch):
    """A page names photos that can't be downloaded or are too small: the search goes on to the brand's sitemap."""
    u = web
    small = _jpeg(500, 300)
    SITES["volvocars.test"].update({
        "/rs/ex30": html_(_page("Volvo EX30", "/m/ex30-broken.jpg", "<img src='/m/ex30-small.jpg' width='1600'>")),
        "/m/ex30-broken.jpg": (404, "text/html", b""),
        "/m/ex30-small.jpg": (200, "image/jpeg", small),
        "/sitemap.xml": (200, "application/xml", f"<urlset><url><loc>{u('volvocars.test', '/rs/modeli/ex30/')}</loc></url></urlset>".encode()),
        "/rs/modeli/ex30/": html_(_page("Volvo EX30", "/m/ex30-front.jpg")),
    })
    aid, v = _article(u, [{"brand": "Volvo", "name": "EX30", "url": u("volvocars.test", "/rs/ex30"), "link_ok": True}],
                      body="Volvo EX30 je mali električni SUV.")
    rep = photo_test.run(aid)
    p = rep["products"][0]
    assert [c["page_url"].endswith("/rs/modeli/ex30/") for c in p["candidates"]] == [True]
    reasons = " | ".join(r["reason"] for r in p["rejected"])
    assert "404" in reasons
    # PR 33: a relevant photo under 800 px is kept as a lead with limited resolution, never used
    assert [(x["width"], x["height"]) for x in p["limited"]] == [(500, 300)] and "ograničena rezolucija" in p["limited"][0]["reason"]
    assert p["pages"][0]["ok"] is True and "nema upotrebljive fotografije" in p["pages"][0]["result"]


def test_photo_addresses_that_fail_do_not_stop_the_search_ex30_ultra(web, monkeypatch):
    """The original case of this test (owner 2026-12-18: kept, not lost): the sitemap leads to the page of the EX30
    ULTRA while the text names the EX30 in general. Ultra is the car's equipment package, not another model: the
    photo stays a partial match for the visual check, with the package written down."""
    u = web
    small = _jpeg(500, 300)
    SITES["volvocars.test"].update({
        "/rs/ex30": html_(_page("Volvo EX30", "/m/ex30-broken.jpg", "<img src='/m/ex30-small.jpg' width='1600'>")),
        "/m/ex30-broken.jpg": (404, "text/html", b""),
        "/m/ex30-small.jpg": (200, "image/jpeg", small),
        "/sitemap.xml": (200, "application/xml", f"<urlset><url><loc>{u('volvocars.test', '/rs/modeli/ex30/')}</loc></url></urlset>".encode()),
        "/rs/modeli/ex30/": html_(_page("Volvo EX30 Ultra", "/m/ex30-ultra.jpg")),
    })
    aid, v = _article(u, [{"brand": "Volvo", "name": "EX30", "url": u("volvocars.test", "/rs/ex30"), "link_ok": True}],
                      body="Volvo EX30 je mali električni SUV.")
    rep = photo_test.run(aid)
    p = rep["products"][0]
    assert [c["page_url"].endswith("/rs/modeli/ex30/") for c in p["candidates"]] == [True]
    c = p["candidates"][0]
    assert c["match"] == "delimicno" and c["trim"] == "ULTRA" and "paket opreme ULTRA" in c["match_reason"]
    assert "404" in " | ".join(r["reason"] for r in p["rejected"])
    assert [(x["width"], x["height"]) for x in p["limited"]] == [(500, 300)]


def test_more_official_pages_when_photos_do_not_name_the_product(web):
    """Usable photos without any sign of the model: the fallbacks are read too; each candidate keeps its own page,
    kind and rights."""
    u = web
    SITES["samsung.test"] = {
        "/rs/ponuda/": html_(b"<html><head><title>Ponuda</title><meta name='copyright' content='Samsung Electronics'>"
                             b"<meta property='og:image' content='/m/hero-1.jpg'></head><body><img src='/m/hero-2.jpg' width='1600'></body></html>"),
        "/robots.txt": (200, "text/plain", f"Sitemap: {u('samsung.test', '/sm.xml')}\n".encode()),
        "/sm.xml": (200, "application/xml", f"<urlset><url><loc>{u('samsung.test', '/rs/galaxy-z-flip7/')}</loc></url></urlset>".encode()),
        "/rs/galaxy-z-flip7/": html_(b'<html><head><title>Galaxy Z Flip7</title><script type="application/ld+json">'
                                     b'{"@type":"ImageObject","contentUrl":"/m/flip7.jpg","license":"https://samsung.test/uslovi"}</script></head></html>'),
    }
    aid, v = _article(u, [{"brand": "Samsung", "name": "Galaxy Z Flip7", "url": u("samsung.test", "/rs/ponuda/"), "link_ok": True}],
                      body="Samsung Galaxy Z Flip7 staje u džep.")
    p = photo_test.run(aid)["products"][0]
    pages = {c["page_url"] for c in p["candidates"]}
    assert pages == {u("samsung.test", "/rs/ponuda/"), u("samsung.test", "/rs/galaxy-z-flip7/")}
    by_page = {c["page_url"]: c["rights"] for c in p["candidates"]}
    assert any("Samsung Electronics" in x for x in by_page[u("samsung.test", "/rs/ponuda/")]["page_says"])
    assert any("license" in x for x in by_page[u("samsung.test", "/rs/galaxy-z-flip7/")]["page_says"])
    assert all(r["note"].startswith("Fotografija je pronađena na navedenom izvoru") for r in by_page.values())


def test_unknown_site_is_not_a_photo_source(web):
    u = web
    SITES["autoportal.test"] = {"/volvo-xc60": html_(_page("Volvo XC60", "/m/xc60.jpg"))}
    aid, v = _article(u, [{"brand": "Volvo", "name": "XC60", "url": u("autoportal.test", "/volvo-xc60"), "link_ok": True}],
                      body="Volvo XC60 za porodicu.")
    p = photo_test.run(aid)["products"][0]
    assert not p["candidates"] and p["pages"][0]["kind"] == "nepoznat, nepotvrđen izvor"
    assert "fotografije se ne uzimaju automatski" in p["pages"][0]["result"]
    assert not any("xc60.jpg" in x for x in SEEN)   # its photos are not even downloaded


def test_redirect_to_another_site_is_checked_at_the_final_address(web):
    u = web
    SITES["mercedes-benz.test"]["/rs/eqa"] = (302, "text/html", u("autoportal.test", "/eqa").encode())
    SITES["autoportal.test"] = {"/eqa": html_(_page("EQA", "/m/eqa.jpg"))}
    aid, v = _article(u, [{"brand": "Mercedes-Benz", "name": "EQA", "url": u("mercedes-benz.test", "/rs/eqa"), "link_ok": True}],
                      body="Mercedes-Benz EQA.")
    p = photo_test.run(aid)["products"][0]
    assert not p["candidates"] and "preusmereno na autoportal.test" in p["pages"][0]["result"]


def test_sitemap_pages_on_other_sites_and_robots_rules(web):
    u = web
    SITES["lexus.test"] = {
        "/": html_(b"<html></html>"),
        "/robots.txt": (200, "text/plain", f"User-agent: *\nDisallow: /privatno/\nSitemap: {u('lexus.test', '/sm.xml')}\n".encode()),
        "/sm.xml": (200, "application/xml", (f"<urlset><url><loc>{u('drugi-sajt.test', '/lexus/rx-500h/')}</loc></url>"
                                             f"<url><loc>{u('lexus.test', '/privatno/rx-500h/')}</loc></url></urlset>").encode()),
        "/privatno/rx-500h/": html_(_page("RX", "/m/rx.jpg")),
    }
    aid, v = _article(u, [{"brand": "Lexus", "name": "RX 500h", "link_ok": False}], body="Lexus RX 500h.",
                      sources=[{"url": u("lexus.test", "/"), "title": "Lexus"}])
    p = photo_test.run(aid)["products"][0]
    assert not p["candidates"]
    assert any("1 adresa na drugom sajtu se ne otvara" in x["result"] for x in p["pages"])
    assert any("robots.txt" in x["result"] for x in p["pages"])
    assert not any(x.startswith("drugi-sajt.test") or "/privatno/" in x for x in SEEN)


def test_one_budget_for_every_request_of_the_test(web, monkeypatch):
    """robots.txt, sitemaps, pages and photos all count; products read in parallel share the limit."""
    monkeypatch.setattr(photo_test, "MAX_REQUESTS", 7)
    monkeypatch.setattr(photo_test, "MAX_PRODUCTS", 12)
    aid, v = _article(web, _all_products(web), sources=SOURCES(web),
                      link_check=["Proizvod „BMW X3 20 xDrive“ nema ispravan link: stranica ne postoji (404)"])
    rep = photo_test.run(aid)
    assert rep["requests"] == len(SEEN) <= 7
    assert any("ograničenje od 7 zahteva" in x["result"] for p in rep["products"] for x in p["pages"]) or \
        any("ograničenje od 7 zahteva" in p["reason"] for p in rep["products"])
    # bytes: a limit smaller than one photo lets pages through and skips the photos
    SEEN.clear()
    monkeypatch.setattr(photo_test, "MAX_REQUESTS", 48)
    monkeypatch.setattr(photo_test, "MAX_TEST_BYTES", 3_000)
    rep = photo_test.run(aid)
    assert rep["downloaded_mb"] <= 0.003 and not any(p["candidates"] for p in rep["products"])


def test_budget_is_strict_under_parallel_requests(monkeypatch):
    import time as _t
    from concurrent.futures import ThreadPoolExecutor
    calls = []

    def fake(url, accept, limit, timeout=None, stats=None, **k):   # reports what it read, as the real one does
        calls.append(limit)
        _t.sleep(0.01)
        n = min(limit, 400)
        if stats is not None:
            stats["bytes"] = stats.get("bytes", 0) + n
        return b"x" * n, "text/html", url
    monkeypatch.setattr(images, "_get", fake)
    b = ps.Budget(requests=10, max_bytes=1_000, seconds=30, per_request=5)

    def one(i):
        try:
            return len(b.get(f"https://a.test/{i}", "*/*", 300)[0])
        except images.ImageRejected:
            return 0
    with ThreadPoolExecutor(8) as ex:
        got = list(ex.map(one, range(40)))
    assert len(calls) <= 10 and sum(got) <= 1_000 and b.bytes <= 1_000


def test_old_article_without_url_removed_uses_the_saved_writer_output(web):
    """Texts written before PR 32: the product's removed link is read from the writer's saved output (never invented)."""
    u = web
    SITES["bmw.test"]["/rs/x5-staro"] = (200, "text/html", _page("BMW X5", "/m/x5.jpg"))
    agent = db.val("select id from agents where key = 'content_writer'")
    run = db.val("""insert into agent_runs(agent_id, trigger, status, output) values (%s, 'workflow', 'succeeded', %s) returning id""",
                 [agent, Jsonb({"products": [{"brand": "BMW", "name": "X5", "url": u("bmw.test", "/rs/x5-staro")},
                                             {"brand": "Audi", "name": "Q8", "url": u("audi.test", "/q8-staro")}]})])
    aid, v = _article(u, [{"brand": "BMW", "name": "X5", "link_ok": False}, {"brand": "Audi", "name": "Q8", "link_ok": False},
                          {"brand": "Lexus", "name": "LX", "link_ok": False}],
                      body="BMW X5. Audi Q8. Lexus LX.",
                      link_check=["Proizvod „BMW X5“ nema ispravan link: prodavnica ne dozvoljava proveru (403), a pretraga je nije našla",
                                  "Proizvod „Audi Q8“ nema ispravan link: stranica ne postoji (404)",
                                  "Proizvod „Lexus LX“ nema ispravan link: stranica ne postoji (404)"], run_id=run)
    by = {p["product"]: p for p in photo_test.run(aid)["products"]}
    bmw = by["BMW X5"]
    assert bmw["candidates"] and bmw["candidates"][0]["page_url"].endswith("/rs/x5-staro")
    assert bmw["pages"][0]["role"] == "stari članak" and "sačuvanog zapisa pisanja" in bmw["pages"][0]["result"]
    # gone (404): not retried, but its site is known, so the brand's sitemap is read
    assert not any("q8-staro" in x for x in SEEN) and any(x.startswith("audi.test/") for x in SEEN)
    # no record at all: said plainly, nothing invented
    assert "nije sačuvan" in by["Lexus LX"]["pages"][0]["result"] and not by["Lexus LX"]["candidates"]


def test_product_text_without_research_gets_no_stand_ins(web, monkeypatch):
    """Owner 2026-12-17: a product text never gets AI or free-library stand-ins, also when the search is off."""
    monkeypatch.setattr(h, "_research_enabled", lambda: False)
    monkeypatch.setattr(h, "_stock", lambda: ("pixabay", "kljuc"))
    monkeypatch.setattr(images, "stock_search", lambda *a: pytest.fail("Pixabay se ne koristi za tekst o proizvodima"))
    ai = []   # owner 2026-12-29: only Cliché's own labelled illustration (no product) may stand in a place, never a product
    monkeypatch.setattr(h, "_ai_image", lambda prompt, *a, **k: (ai.append(1) if not _illustration(prompt, k) else None, (None, None))[1])
    aid, _ = _article(web, _all_products(web)[:2])
    h.design(aid, move_state=False)
    assert not ai and not SEEN   # no AI image, and no page opened either
    assert db.val("""select count(*) from visual_assets where article_id = %s and active and social_post_id is null
                     and (origin in ('ai_generated', 'stock_photo') or format = 'web_inline')""", [aid]) == 0
    note = db.val("select meta->>'visual_note' from articles where id = %s", [aid])
    assert "pretraga fotografija je isključena" in note and "AI i besplatne fotografije se za tekstove o proizvodima ne koriste" in note


def test_pick_instruction_has_no_ai_promise_for_product_texts(web, monkeypatch):
    seen = {}
    _research(monkeypatch)
    real = h.run_agent

    def spy(key, task=None, **k):
        if (task or {}).get("korak") == "izbor_fotografija":
            seen["uputstvo"] = task["uputstvo"]
        return real(key, task=task, **k)
    monkeypatch.setattr(h, "run_agent", spy)
    aid, _ = _article(web, _all_products(web)[:1])
    h.design(aid, move_state=False)
    assert "pravi AI" not in seen["uputstvo"] and "mesto ostaje prazno" in seen["uputstvo"]


# ------------------------------------------------------------------ owner's final check 2026-12-17
def test_page_title_alone_does_not_end_the_search(web):
    """Photos whose only link to the product is the page's title: the search goes on; a photo that names the product
    itself (file name, description, the product's structured data) ranks first; up to five per opened page."""
    u = web
    SITES["bmw.test"].update({
        "/rs/x7/": html_(b"<html><head><title>BMW X7</title><meta property='og:image' content='/m/hero-1.jpg'></head>"
                         b"<body><img src='/m/hero-2.jpg' width='1600'></body></html>"),
        "/robots.txt": (200, "text/plain", f"Sitemap: {u('bmw.test', '/sm-x7.xml')}\n".encode()),
        "/sm-x7.xml": (200, "application/xml", f"<urlset><url><loc>{u('bmw.test', '/rs/x7-galerija/')}</loc></url></urlset>".encode()),
        "/rs/x7-galerija/": html_(b'<html><head><title>Galerija</title><script type="application/ld+json">{"@type":"Product",'
                                  b'"name":"BMW X7 M60i","image":["/m/p-01.jpg"]}</script></head><body>'
                                  b"<img src='/m/a.jpg' width='1600'><img src='/m/b.jpg' width='1600'>"
                                  b"<img src='/m/x7-front.jpg' width='1600' alt='BMW X7 spreda'><img src='/m/c.jpg' width='1600'></body></html>"),
    })
    aid, v = _article(u, [{"brand": "BMW", "name": "X7", "url": u("bmw.test", "/rs/x7/"), "link_ok": True}], body="BMW X7.")
    p = photo_test.run(aid)["products"][0]
    gal = [c for c in p["candidates"] if c["page_url"].endswith("/x7-galerija/")]
    assert len(p["candidates"]) == 5 and len(gal) == 3   # 2 from the first page, then up to the limit of 5
    assert {c["image_url"].rsplit("/", 1)[1] for c in gal[:2]} == {"p-01.jpg", "x7-front.jpg"}   # named photos first
    assert all(c["evidence"].startswith("naziv u opisu") for c in gal[:2])
    # PR 33: candidates are ordered best first; the first page's photos (named only by its title) come after
    first = [c for c in p["candidates"] if c["page_url"].endswith("/rs/x7/")]
    assert len(first) == 2 and all(c["evidence"] == "naziv samo u naslovu ili adresi stranice" for c in first)
    assert p["candidates"].index(first[0]) >= 2


def test_robots_rules_for_photos_sitemaps_and_redirects(web):
    u = web
    SITES["zara.test"].update({
        "/robots.txt": (200, "text/plain", f"User-agent: *\nDisallow: /m/\nDisallow: /tajno\nSitemap: {u('zara.test', '/tajno-sm.xml')}\n".encode()),
        "/rs/kaput-x": html_(_page("Zara kaput X", "/m/kaput-x.jpg")),
        "/rs/kaput-y": (302, "text/html", u("zara.test", "/tajno/kaput-y").encode()),
        "/tajno-sm.xml": (200, "application/xml", b"<urlset></urlset>"),
    })
    aid, v = _article(u, [{"brand": "Zara", "name": "kaput X", "url": u("zara.test", "/rs/kaput-x"), "link_ok": True},
                          {"brand": "Zara", "name": "kaput Y", "url": u("zara.test", "/rs/kaput-y"), "link_ok": True}],
                      body="Zara kaput X. Zara kaput Y.")
    by = {p["product"]: p for p in photo_test.run(aid)["products"]}
    x, y = by["Zara kaput X"], by["Zara kaput Y"]
    assert not x["candidates"] and any("robots.txt" in r["reason"] for r in x["rejected"])     # photo path disallowed
    assert "robots.txt" in y["pages"][0]["result"] and "preusmerenje nije praćeno" in y["pages"][0]["result"]
    assert any(a["role"] == "mapa sajta brenda" and "robots.txt" in a["result"] for a in x["pages"] + y["pages"])
    assert not any(s.startswith("zara.test/m/") or s.startswith("zara.test/tajno") for s in SEEN)


def test_missing_robots_is_no_rules_but_unreachable_robots_stops_the_site(web):
    u = web
    SITES["mercedes-benz.test"]["/robots.txt"] = (503, "text/plain", b"")
    aid, v = _article(u, [{"brand": "Mercedes-Benz", "name": "GLC 220 d 4MATIC", "url": u("mercedes-benz.test", "/rs/glc"), "link_ok": True},
                          {"brand": "Volvo", "name": "XC90 Nordic Core", "url": u("volvocars.test", "/rs/xc90"), "link_ok": True}],
                      body="Mercedes-Benz GLC 220 d 4MATIC. Volvo XC90 Nordic Core.")
    by = {p["product"]: p for p in photo_test.run(aid)["products"]}
    assert "RFC 9309" in by["Mercedes-Benz GLC 220 d 4MATIC"]["pages"][0]["result"]
    assert not any(s.startswith("mercedes-benz.test/rs/") for s in SEEN)
    assert by["Volvo XC90 Nordic Core"]["candidates"]   # volvocars.test has no robots.txt (404): no rules


def test_protection_page_stops_that_page(web):
    u = web
    SITES["audi.test"]["/rs/a6"] = html_(b"<html><title>Just a moment...</title><body>Checking your browser"
                                         b"<img src='/m/a6.jpg' width='1600'></body></html>")
    aid, v = _article(u, [{"brand": "Audi", "name": "A6", "url": u("audi.test", "/rs/a6"), "link_ok": True}], body="Audi A6.")
    p = photo_test.run(aid)["products"][0]
    assert p["pages"][0]["ok"] is False and "zaštitnu stranicu" in p["pages"][0]["result"]
    assert not any("a6.jpg" in s for s in SEEN)


def test_production_downloads_each_photo_once(web, monkeypatch):
    _research(monkeypatch)
    aid, _ = _article(web, _all_products(web)[:2])
    h.design(aid, move_state=False)
    photos = [s for s in SEEN if s.endswith(".jpg")]
    assert photos and len(photos) == len(set(photos))


def test_budget_counts_cut_transfers_and_redirects(web, monkeypatch):
    b = ps.Budget(requests=10, max_bytes=10_000_000, seconds=30, per_request=5)
    SITES["volvocars.test"].update({"/r1": (302, "text/html", web("volvocars.test", "/r2").encode()),
                                    "/r2": (302, "text/html", web("volvocars.test", "/rs/xc90").encode())})
    b.get(web("volvocars.test", "/r1"), "text/html", 100_000, robots=False)
    assert b.requests == 3   # the page and its two redirects

    def cut(url, accept, limit, timeout=None, *, check_redirect=None, stats=None):
        stats["bytes"] = 4_321   # read before the connection broke
        raise images.ImageRejected("x.test: veza nije uspela (ReadError)")
    monkeypatch.setattr(images, "_get", cut)
    before = b.bytes
    with pytest.raises(images.ImageRejected):
        b.get("https://x.test/big.jpg", "image/*", 5_000_000, robots=False)
    assert b.bytes - before == 4_321
