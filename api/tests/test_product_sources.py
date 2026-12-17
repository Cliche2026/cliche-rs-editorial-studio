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


def _page(title: str, img: str, extra: str = "") -> bytes:
    return (f"<html><head><title>{title}</title><meta property='og:image' content='{img}'></head>"
            f"<body>{extra}</body></html>").encode()


SITES: dict[str, dict[str, tuple[int, str, bytes]]] = {}
SEEN: list[str] = []


class _H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        host = (self.headers.get("Host") or "").split(":")[0].removeprefix("www.")
        SEEN.append(host + self.path)
        site = SITES.get(host, {})
        status, ctype, body = site.get(self.path) or (
            (200, "image/jpeg", JPG) if self.path.endswith(".jpg") and host in SITES else (404, "text/html", b""))
        self.send_response(status)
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
    html = lambda b: (200, "text/html", b)  # noqa: E731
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


def _article(u, products, body=None, sources=None, link_check=None) -> tuple[str, dict]:
    a = db.one("insert into articles(kind, title, state) values ('article', 'Zimski put', 'awaiting_approval') returning id")
    extra = {"products": products, "link_check": link_check or []}
    body = body or BODY.format(xc90=u("volvocars.test", "/rs/xc90"))
    vid = db.val("""insert into article_versions(article_id, version_no, author_kind, headline, body_md, slug, seo_title,
                    meta_description, sources, extra) values (%s, 0, 'agent', 'Zimski put', %s, %s, 'SEO', 'Meta', %s, %s)
                    returning id""", [a["id"], body, "zima-" + str(a["id"])[:8], Jsonb(sources or []), Jsonb(extra)])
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
    ("https://www.dm.rs/loreal-telescopic-p123", "L'Oréal Paris", "prodavac"),
    ("https://www.bmwblog.com/x3-review", "BMW", "prodavac"),      # not BMW's site (and not on the media list)
    ("https://www.audible.com/x", "Audi", "prodavac"),             # "audi" inside another word is not Audi
    ("https://www.hotels.com/moskva", "Hotel Moskva", "prodavac"),   # "hotel" alone names no brand
    ("https://www.vogue.com/article/x", "Zara", "medij"),
    ("https://www.blic.rs/auto/volvo", "Volvo", "medij"),
])
def test_classify_official_sites_for_every_category(url, brand, kind):
    assert ps.classify(url, [brand], images.MEDIA_HOSTS) == kind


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
                      link_check=[f"Proizvod „BMW X3 20 xDrive“ nema ispravan link: stranica ne postoji (404)"])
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
    assert by["Volvo XC90 Nordic Core"]["candidates"][0]["source_kind"] == "zvanični sajt brenda"
    # the independent portal stays blocked and is never requested
    rav = by["Toyota RAV4"]
    assert not rav["candidates"] and rav["pages"][0]["kind"].startswith("medijski") and not any("automagazin" in s for s in SEEN)
    # places: a paragraph when no heading names the product
    assert by["Mercedes-Benz GLC 220 d 4MATIC"]["placement_kind"] == "pasus"
    assert by["Zara vuneni kaput"]["placement_kind"] == "pasus"
    assert all(c["label"] == "Nepotvrđen kandidat" for p in rep["products"] for c in p["candidates"])


# ------------------------------------------------------------------ production: no stand-ins, no blind picks
def _research(monkeypatch, identity="tacan", fail=False):
    from app.agents import mock
    monkeypatch.setattr(h, "_research_enabled", lambda: True)
    monkeypatch.setattr(h, "_stock", lambda: ("pixabay", "kljuc"))
    monkeypatch.setattr(images, "stock_search", lambda *a: pytest.fail("Pixabay se ne koristi za tekst o proizvodima"))
    ai = []
    monkeypatch.setattr(h, "_ai_image", lambda *a, **k: (ai.append(1), (None, None))[1])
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
    assert all("Zvaničan izvor ne znači da su prava korišćenja potvrđena" in r["license"] for r in inline)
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
