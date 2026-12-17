"""PR 33 (owner 2026-12-17): Nina reads the whole page, ranks every photo address before downloading, knows which
product a photo names, finds larger versions, keeps small relevant photos as leads, drops duplicates and standalone
logos, and computes sites with the Public Suffix List.

SIMULATED: every site is the local test web server of test_product_sources (hosts like volvocars.test and
images.netdirector.co.uk answer from this machine). No test opens the real internet."""
import io

import pytest
from PIL import Image, ImageDraw

from app import db
from app.services import images, page_images, photo_checks, photo_test
from app.services import product_match as pm
from test_product_sources import SEEN, SITES, _article, html_, web  # noqa: F401 - the shared simulated web


# ------------------------------------------------------------------ pictures
def _pattern(seed: int, w: int, h: int) -> Image.Image:
    """A photo-like picture: smooth gradients and blocks that survive resizing, different for every seed."""
    big = Image.new("RGB", (64, 36))
    px = big.load()
    for y in range(36):
        for x in range(64):
            px[x, y] = ((x * 4 + seed * 37) % 256, (y * 7 + seed * 91) % 256, ((x + y) * 3 + seed * 53) % 256)
    d = ImageDraw.Draw(big)
    d.ellipse((10 + seed % 20, 5, 40 + seed % 20, 30), fill=((seed * 71) % 256, 40, 120))
    return big.resize((w, h), Image.BICUBIC)


def jpg(seed: int, w: int = 1600, h: int = 900) -> bytes:
    b = io.BytesIO()
    _pattern(seed, w, h).save(b, "JPEG", quality=90)
    return b.getvalue()


def bottle(colour: tuple, w: int = 1200, h: int = 1600) -> bytes:
    """A product bottle on a transparent background (a packshot)."""
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for i in range(w // 3):   # a shaded body: many colours, like a real render
        shade = tuple(max(0, min(255, c - 60 + i * 120 // (w // 3))) for c in colour)
        d.line((w // 3 + i, h // 4, w // 3 + i, h - h // 10), fill=shade + (255,))
    d.rectangle((w // 2 - w // 12, h // 10, w // 2 + w // 12, h // 4), fill=(40, 40, 40, 255))
    b = io.BytesIO()
    img.save(b, "PNG")
    return b.getvalue()


def logo(w: int = 2400, h: int = 600) -> bytes:
    img = Image.new("RGB", (w, h), (255, 255, 255))
    ImageDraw.Draw(img).rectangle((w // 8, h // 3, w - w // 8, 2 * h // 3), fill=(10, 10, 10))
    b = io.BytesIO()
    img.save(b, "PNG")
    return b.getvalue()


def run(u, product: dict, body: str = "Tekst.") -> dict:
    aid, _ = _article(u, [product], body=body)
    return photo_test.run(aid)["products"][0]


def names(items: list[dict]) -> list[str]:
    return [x["image_url"].split("/")[-1] for x in items]


# ------------------------------------------------------------------ domains (Public Suffix List, local copy)
def test_sites_with_multi_part_suffixes():
    assert images._site("images.netdirector.co.uk") == "netdirector.co.uk"
    assert images._site("www.graziadaily.co.uk") == "graziadaily.co.uk"
    assert images._site("shop.example.co.rs") == "example.co.rs"
    assert images._site("cdn.udruzenje.org.rs") == "udruzenje.org.rs"
    assert images._site("media.brand.com.au") == "brand.com.au"
    assert images._site("volvocars.test") == "volvocars.test"   # an unknown ending: the last two labels
    assert images._site("co.uk") == "co.uk"


def test_rss_source_never_blocks_a_whole_suffix():
    db.exec("insert into sources(name, url) values ('Grazia', 'https://feeds.graziadaily.co.uk/rss') on conflict do nothing")
    db.exec("insert into sources(name, url) values ('Portal', 'https://vesti.portal.co.rs/rss') on conflict do nothing")
    hosts = images.media_hosts()
    assert "graziadaily.co.uk" in hosts and "portal.co.rs" in hosts
    assert not {"co.uk", "uk", "co.rs", "rs"} & hosts
    assert not images.is_media("https://images.netdirector.co.uk/glc.jpg", hosts)
    assert not images.is_media("https://shop.drugi.co.rs/p.jpg", hosts)
    assert images.is_media("https://www.graziadaily.co.uk/x.jpg", hosts)


# ------------------------------------------------------------------ reading the page (nothing is executed)
def test_reader_finds_lazy_srcset_picture_noscript_css_and_script_photos():
    html = """<html><head><title>T</title><style>.hero{background-image:url('/css/hero-bg.jpg')}</style>
      <script type="application/ld+json">{"@type":"Product","name":"Serum X","sku":"80018814","image":"/ld/serum-x.jpg"}</script>
      </head><body>
      <img src="data:image/gif;base64,R0lGOD" data-src="/lazy/a.jpg" alt="A">
      <img src="/x/b-400.jpg" srcset="/x/b-800.jpg 800w, /x/b-1600.jpg 1600w">
      <img srcset="/x/c.jpg, /x/c@2x.jpg 2x">
      <img src="/x/d.jpg" data-zoom-image="/x/d-zoom.jpg">
      <picture><source srcset="/p/e-desk.jpg 1400w"><img src="/p/e-mob.jpg"></picture>
      <noscript><img src="/n/f.jpg" alt="F"></noscript>
      <div data-bg="/bg/g.jpg"></div><div style="background-image:url(/st/h.jpg)"></div>
      <img src="/assets/lazyload-product.png" width="740">
      <script>window.__DATA__={"gallery":["https:\\/\\/cdn.brand.test\\/js\\/i.jpg"]}</script>
      </body></html>"""
    page = page_images.read(html, "https://brand.test/p/serum-x")
    by = {x["url"].split("/")[-1]: x for x in page["images"]}
    assert by["a.jpg"]["how"] == "data atribut"
    assert by["b-1600.jpg"]["how"] == "srcset" and by["b-1600.jpg"]["width"] == 1600
    assert "c@2x.jpg" in by                                    # density descriptor
    assert by["d-zoom.jpg"]["how"] == "data atribut (veća verzija)" and by["d-zoom.jpg"]["larger"][0].endswith("/x/d.jpg")
    assert by["e-desk.jpg"]["how"] == "picture/source"
    assert by["f.jpg"]["how"] == "noscript"
    assert by["g.jpg"]["how"] == "CSS pozadina" or by["g.jpg"]["how"] == "data atribut"
    assert "h.jpg" in by and "hero-bg.jpg" in by and "i.jpg" in by
    assert by["serum-x.jpg"]["how"] == "ld+json Product" and by["serum-x.jpg"]["ld_product"]["codes"] == "80018814"
    assert by["lazyload-product.png"]["how"] == "privremena slika"
    assert not page_images.parse_srcset("") and page_images.parse_srcset("/a.jpg 2x, /b.jpg")[0] == ("/a.jpg", 2000.0)


# ------------------------------------------------------------------ which product a photo names
@pytest.mark.parametrize("product,text,level", [
    ({"brand": "Volvo", "name": "XC90"}, "Volvo XC40 Recharge", "pogresno"),
    ({"brand": "Audi", "name": "Q7"}, "audi q5 sportback", "pogresno"),
    ({"brand": "Samsung", "name": "Galaxy S25 Ultra"}, "Galaxy S24 Ultra", "pogresno"),
    ({"brand": "L'Oréal Paris", "name": "Telescopic maskara"}, "Telescopic eyeliner", "pogresno"),
    ({"brand": "Clarins", "name": "Hydra-Essentiel Bi-Phase Serum"}, "Hydra-Essentiel Silky Cream", "pogresno"),
    ({"brand": "Clarins", "name": "Multi-Active krema"}, "Multi-Active noćna krema", "pogresno"),
    ({"brand": "Clarins", "name": "Multi-Active krema"}, "Multi-Active Eye cream", "pogresno"),
    ({"brand": "Dior", "name": "Sauvage Eau de Parfum"}, "Sauvage Eau de Toilette", "pogresno"),
    ({"brand": "Dior", "name": "Rouge Dior 999"}, "Rouge Dior 720", "pogresno"),
    ({"brand": "Clarins", "name": "Hydra-Essentiel Bi-Phase Serum"}, "Hydra-Essentiel", "delimicno"),   # the line alone
    ({"brand": "Clarins", "name": "Hydra-Essentiel Bi-Phase Serum"}, "hydra essentiel bi phase serum 50ml", "tacno"),
    ({"brand": "Vichy", "name": "Minéral 89 serum"}, "Минерал 89 серум", "tacno"),                      # Cyrillic
    ({"brand": "Vichy", "name": "Minéral 89 serum"}, "Minéral 89 sérum booster", "tacno"),               # French
    ({"brand": "Dior", "name": "Rouge Dior 999"}, "Rouge Dior 999 Velvet", "tacno"),
    ({"brand": "Volvo", "name": "XC90"}, "campaign hero", "nepoznato"),
])
def test_match_levels(product, text, level):
    assert pm.judge(pm.Identity(product), text)["level"] == level


def test_unknown_is_never_confirmed_and_category_title_says_nothing():
    ident = pm.Identity({"brand": "Volvo", "name": "XC90"})
    j = pm.judge(ident, "hero jpg", "", "Volvo XC90 i XC60", product_page=False)
    assert j["level"] == "nepoznato"
    assert pm.judge(ident, "hero jpg", "", "Volvo XC90", product_page=True)["level"] == "delimicno"


# ------------------------------------------------------------------ the search on simulated sites
def test_volvo_xc90_ninth_on_a_category_page(web):
    """The XC90 photos are 9th-12th on the brand's model page, with generic file names inside product cards; the
    other models' photos never take a slot."""
    u = web
    cards = "".join(f"<li class='model-card'><img src='/m/{i:02d}.jpg' alt='Volvo {m}'><h3>Volvo {m}</h3></li>"
                    for i, m in enumerate(["XC40", "XC40", "XC60", "XC60", "EX30", "EX30", "EX90", "EX90"], 1))
    cards += "".join(f"<li class='model-card'><img src='/m/image_{i:02d}.jpg'><h3>Volvo XC90</h3><p>Plug-in hibrid</p></li>"
                     for i in range(9, 13))
    SITES["volvocars.test"]["/rs/modeli/"] = html_(f"<html><head><title>Modeli</title></head><body><ul>{cards}</ul></body></html>".encode())
    p = run(u, {"brand": "Volvo", "name": "XC90", "url": u("volvocars.test", "/rs/modeli/"), "link_ok": True})
    got = names(p["candidates"])
    assert got and all(n.startswith("image_") for n in got), got
    assert all(c["match"] == "tacno" and c["page_kind"] == "stranica kategorije" for c in p["candidates"])
    wrong = [r for r in p["rejected"] if r.get("stage") == "rangiranje" and "drugi model" in r["reason"]]
    assert len(wrong) == 8
    assert not any(f"/m/{i:02d}.jpg" in s for s in SEEN for i in range(1, 9))   # never downloaded
    assert p["counts"]["addresses"] == 12 and p["counts"]["downloaded"] == len(got)


def test_mercedes_photo_on_an_external_co_uk_cdn(web):
    """The page is on the brand's site; the photo file is on images.netdirector.co.uk behind a lazy placeholder.
    A news source on another .co.uk site must not block it; the page stays the provenance."""
    u = web
    db.exec("insert into sources(name, url) values ('Grazia', 'https://feeds.graziadaily.co.uk/rss') on conflict do nothing")
    SITES["images.netdirector.co.uk"] = {"/mb/glc-220d-4matic.jpg": (200, "image/jpeg", jpg(7, 1920, 1080))}
    SITES["mercedes-benz.test"]["/rs/glc-cdn"] = html_(
        f"""<html><head><title>GLC 220 d 4MATIC</title></head><body>
        <img src="/img/grey_1.gif" data-src="{u('images.netdirector.co.uk', '/mb/glc-220d-4matic.jpg')}" alt="">
        <img src="/img/grey_2.gif"></body></html>""".encode())
    p = run(u, {"brand": "Mercedes-Benz", "name": "GLC 220 d 4MATIC", "url": u("mercedes-benz.test", "/rs/glc-cdn"), "link_ok": True})
    c = p["candidates"][0]
    assert c["image_host"] == "images.netdirector.co.uk" and c["source_host"] == "mercedes-benz.test"
    assert c["page_url"] == u("mercedes-benz.test", "/rs/glc-cdn") and c["found_via"] == "data atribut"
    assert any("privremena slika" in r["reason"] for r in p["rejected"])
    lic = images.license_for({"source_kind": "brend", "page_url": c["page_url"], "image_host": c["image_host"], "found_via": c["found_via"]})
    assert "netdirector.co.uk" in lic and c["page_url"] in lic and "Tuđa fotografija" in lic


def test_clarins_serum_not_the_creams_and_a_larger_version(web):
    """A collection page: three products of one line with numeric file names; only the serum's card is taken, and
    its 400 px address (Salesforce Commerce sw/sh) gives the same photo at 1600 px."""
    u = web
    small = io.BytesIO()
    Image.open(io.BytesIO(jpg(21, 1600, 1600))).resize((400, 400)).save(small, "JPEG", quality=90)
    SITES["clarins.test"] = {
        "/hydra-essentiel/": html_(b"""<html><head><title>Hydra-Essentiel</title></head><body><div class="product-grid">
          <div class="product-tile" data-pid="80025863"><img src="/dw/image/80025863_original_original_1.jpg?sw=400&sh=400">
            <a href="/p/silky-cream-80025863.html">Hydra-Essentiel Silky Cream</a></div>
          <div class="product-tile" data-pid="80018814"><img src="/dw/image/80018814_original_original_1.jpg?sw=400&sh=400">
            <a href="/p/bi-phase-serum-80018814.html">Hydra-Essentiel Bi-Phase Serum</a></div>
          <div class="product-tile" data-pid="80031111"><img src="/dw/image/80031111_original_original_1.jpg?sw=400&sh=400">
            <a href="/p/rich-cream-80031111.html">Hydra-Essentiel Rich Cream SPF 15</a></div>
          </div></body></html>"""),
        "/dw/image/80018814_original_original_1.jpg?sw=400&sh=400": (200, "image/jpeg", small.getvalue()),
        "/dw/image/80018814_original_original_1.jpg?sw=1600&sh=1600": (200, "image/jpeg", jpg(21, 1600, 1600)),
    }
    p = run(u, {"brand": "Clarins", "name": "Hydra-Essentiel Bi-Phase Serum", "url": u("clarins.test", "/hydra-essentiel/"), "link_ok": True})
    assert names(p["candidates"]) == ["80018814_original_original_1.jpg?sw=1600&sh=1600"]
    c = p["candidates"][0]
    assert (c["width"], c["height"]) == (1600, 1600) and "veća verzija" in c["larger_found"] and c["smaller_url"].endswith("sw=400&sh=400")
    creams = [r for r in p["rejected"] if "druga vrsta proizvoda" in r["reason"]]
    assert len(creams) == 2
    # 1600×1600 fills the article and Instagram 4:5 only after cropping; never enlarged for 9:16
    assert c["formats"]["inline"]["ok"] and c["formats"]["ig_carousel"]["ok"] and not c["formats"]["story"]["ok"]


def test_vichy_lazy_placeholder_is_not_a_photo(web):
    u = web
    SITES["vichy.test"] = {
        "/mineral-89/": html_(b"""<html><head><title>Mineral 89</title></head><body>
          <img src="/assets/lazyload-product.png" width="740" height="710">
          <img src="/assets/lazyload-product.png" data-src="/m/mineral-89-booster.jpg" alt="Mineral 89 serum">
          </body></html>"""),
        "/m/mineral-89-booster.jpg": (200, "image/jpeg", jpg(31, 1170, 1400)),
    }
    p = run(u, {"brand": "Vichy", "name": "Minéral 89 serum", "url": u("vichy.test", "/mineral-89/"), "link_ok": True})
    assert names(p["candidates"]) == ["mineral-89-booster.jpg"]
    assert any("privremena slika" in r["reason"] and r["image_url"].endswith("lazyload-product.png") for r in p["rejected"])
    assert not any("lazyload-product.png" in s for s in SEEN)


def test_small_and_large_version_of_the_same_photo_keep_the_large_one(web):
    u = web
    SITES["zara.test"].update({
        "/rs/kaput-z": html_(b"""<html><head><title>Zara kaput Z</title></head><body>
          <img src="/m/kaput-z-900.jpg" alt="Zara kaput Z"><img src="/m/kaput-z-1800.jpg" alt="Zara kaput Z"></body></html>"""),
        "/m/kaput-z-900.jpg": (200, "image/jpeg", jpg(41, 900, 1200)),
        "/m/kaput-z-1800.jpg": (200, "image/jpeg", jpg(41, 1800, 2400)),
    })
    p = run(u, {"brand": "Zara", "name": "kaput Z", "url": u("zara.test", "/rs/kaput-z"), "link_ok": True})
    assert names(p["candidates"]) == ["kaput-z-1800.jpg"]
    assert any(r.get("stage") == "duplikat" and r["image_url"].endswith("kaput-z-900.jpg") for r in p["rejected"])


def test_bottle_on_transparent_background_and_two_shades_are_kept(web):
    """A packshot on a transparent background is a product photo; two identical bottles in different shades are two
    variants, never duplicates."""
    u = web
    SITES["dior.test"] = {
        "/rouge-dior-999/": html_(b"""<html><head><title>Rouge Dior 999</title></head><body>
          <img src="/m/rouge-dior-999-logo-packshot.png" alt="Rouge Dior 999">
          <img src="/m/rouge-dior-999-b.png" alt="Rouge Dior 999"></body></html>"""),
        "/m/rouge-dior-999-logo-packshot.png": (200, "image/png", bottle((200, 20, 30))),
        "/m/rouge-dior-999-b.png": (200, "image/png", bottle((230, 150, 170))),
    }
    p = run(u, {"brand": "Dior", "name": "Rouge Dior 999", "url": u("dior.test", "/rouge-dior-999/"), "link_ok": True})
    assert sorted(names(p["candidates"])) == ["rouge-dior-999-b.png", "rouge-dior-999-logo-packshot.png"]
    assert not [r for r in p["rejected"] if r.get("stage") in ("duplikat", "provera slike")]


def test_promo_campaign_photo_is_kept_and_a_large_logo_is_not(web):
    u = web
    SITES["volvocars.test"].update({
        "/rs/xc90-kampanja": html_(b"""<html><head><title>XC90 kampanja</title></head><body>
          <img src="/m/promo-xc90-kampanja-zima.jpg" alt="Volvo XC90 zimska promo kampanja">
          <img src="/m/volvo-logo.png" alt="Volvo logo"></body></html>"""),
        "/m/promo-xc90-kampanja-zima.jpg": (200, "image/jpeg", jpg(51, 2000, 1125)),
        "/m/volvo-logo.png": (200, "image/png", logo()),
    })
    p = run(u, {"brand": "Volvo", "name": "XC90", "url": u("volvocars.test", "/rs/xc90-kampanja"), "link_ok": True})
    assert names(p["candidates"]) == ["promo-xc90-kampanja-zima.jpg"]
    assert any("samostalni logo" in r["reason"] and r["image_url"].endswith("volvo-logo.png") for r in p["rejected"])
    assert p["candidates"][0]["formats"]["featured"]["ok"]


def test_weak_photos_never_take_every_slot(web):
    """Six photos the text says nothing about, then the product's own photo last on the page: at most two weak ones
    are downloaded and the named one always is."""
    u = web
    imgs = "".join(f"<img src='/m/hero-{i}.jpg'>" for i in range(6)) + "<img src='/m/s25-ultra-crna.jpg' alt='Galaxy S25 Ultra'>"
    SITES["samsung.test"]["/rs/zima/"] = html_(f"<html><head><title>Zimska ponuda</title></head><body>{imgs}</body></html>".encode())
    p = run(u, {"brand": "Samsung", "name": "Galaxy S25 Ultra", "url": u("samsung.test", "/rs/zima/"), "link_ok": True})
    assert names(p["candidates"])[0] == "s25-ultra-crna.jpg"
    weak = [c for c in p["candidates"] if c["match"] == "nepoznato"]
    assert len(weak) <= 2 and p["counts"]["downloaded"] <= 3


def test_category_page_follows_the_link_to_the_product(web):
    u = web
    SITES["audi.test"].update({
        "/rs/suv/": html_(b"""<html><head><title>SUV modeli</title></head><body>
          <a href="/rs/suv/q5/">Audi Q5</a><a href="/rs/suv/q7/">Audi Q7</a><img src="/m/suv-hero.jpg"></body></html>"""),
        "/rs/suv/q7/": html_(b"<html><head><title>Audi Q7</title><meta property='og:image' content='/m/q7-front.jpg'></head></html>"),
    })
    p = run(u, {"brand": "Audi", "name": "Q7", "url": u("audi.test", "/rs/suv/"), "link_ok": True})
    assert "q7-front.jpg" in names(p["candidates"])
    roles = [g["role"] for g in p["pages"]]
    assert any("stranica proizvoda sa stranice" in r for r in roles)
    assert not any("/rs/suv/q5/" in s for s in SEEN)


def test_a_refusing_beauty_site_is_reported_once(web):
    u = web
    SITES["lancome.test"] = {"/serum": (403, "text/html", b"Forbidden")}
    p = run(u, {"brand": "Lancôme", "name": "Advanced Génifique serum", "url": u("lancome.test", "/serum"), "link_ok": True})
    assert not p["candidates"] and "403" in p["pages"][0]["result"]
    assert sum(1 for s in SEEN if s == "lancome.test/serum") == 1


# ------------------------------------------------------------------ larger versions, never of a signed address
def test_larger_variant_rules():
    lv = photo_checks.larger_variant
    assert lv("https://c.test/i/80018814.jpg?sw=400&sh=400") == "https://c.test/i/80018814.jpg?sw=1600&sh=1600"
    assert lv("https://s7.test/is/image/x?wid=500&hei=250") == "https://s7.test/is/image/x?wid=1600&hei=800"
    assert lv("https://shop.test/files/kaput_400x.jpg") == "https://shop.test/files/kaput_1600x.jpg"
    assert lv("https://res.test/demo/image/upload/w_400,h_300,c_fill/a.jpg") == "https://res.test/demo/image/upload/w_1600,h_1200,c_fill/a.jpg"
    assert lv("https://c.test/i/a.jpg?sw=400&sig=abc123") is None                 # signed: never touched
    assert lv("https://b.s3.test/a.jpg?w=400&X-Amz-Signature=ff&X-Amz-Expires=60") is None
    assert lv("https://res.test/demo/image/upload/s--AbCdEf12--/w_400/a.jpg") is None
    assert lv("https://c.test/i/a.jpg?sw=2000") is None and lv("https://c.test/plain.jpg") is None


def test_formats_are_never_reached_by_enlarging():
    f = photo_checks.suitability(1200, 1200)
    assert f["inline"]["ok"] and f["collage"]["ok"] and not f["featured"]["ok"] and not f["ig_carousel"]["ok"] and not f["story"]["ok"]
    f = photo_checks.suitability(2160, 3840)
    assert all(x["ok"] for x in f.values())
