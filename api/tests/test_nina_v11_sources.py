"""Owner 2026-12-29 (perfume test article): Nina must not give up after one source fails.

SIMULATED like test_product_sources: every brand site is a small local web server. The cases follow her report:
Massimo Dutti's official page could not be read (it is a very large page), Tom Ford's official page answers 403,
Zara has no usable photo, and that must not stop the other products."""
from app.services import images, photo_test, product_sources as ps

from tests.test_product_sources import SEEN, SITES, _article, _page, html_, web  # noqa: F401  (fixture)


def _big_page(title: str, img: str) -> bytes:
    """A real product page of a big fashion brand: the photos are named in the head, then megabytes of scripts."""
    head = f"<html><head><title>{title}</title><meta property='og:image' content='{img}'></head><body>".encode()
    return head + b"<script>" + b"x" * (images.MAX_PAGE_BYTES + 200_000) + b"</script></body></html>"


def test_a_very_large_official_page_is_read_from_its_head(web):
    """Massimo Dutti 1985: the page is bigger than the read limit. It used to fail as 'datoteka je prevelika'; now the
    first part of the page is read and its og:image is the photo."""
    u = web
    SITES["massimodutti.test"] = {"/mt/1985-eau-de-parfum-l01550300": html_(_big_page("Massimo Dutti 1985 Eau de Parfum",
                                                                                      "/m/1985-edp.jpg"))}
    aid, v = _article(u, [{"brand": "Massimo Dutti", "name": "1985 Eau de Parfum",
                           "url": u("massimodutti.test", "/mt/1985-eau-de-parfum-l01550300"), "link_ok": True}],
                      body="Massimo Dutti 1985 Eau de Parfum miriše na drvo.")
    p = photo_test.run(aid)["products"][0]
    assert p["candidates"], p["pages"]
    assert p["candidates"][0]["image_url"].endswith("/m/1985-edp.jpg")
    assert any("velika stranica" in (x.get("note") or "") + x["result"] for x in p["pages"])


def test_a_403_page_is_respected_and_the_brands_sitemap_photos_are_used(web):
    """Tom Ford Noir Extreme: 403 on the official page. Nina does not try to get around it (no other country version
    of the same page, no second request), but the brand's own sitemap names the page's photos (image:loc)."""
    u = web
    page = u("tomford.test", "/us/noir-extreme-edp/T1AB.html")
    SITES["tomford.test"] = {
        "/us/noir-extreme-edp/T1AB.html": (403, "text/html", b"Access Denied"),
        "/robots.txt": (200, "text/plain", f"User-agent: *\nSitemap: {u('tomford.test', '/sm.xml')}\n".encode()),
        "/sm.xml": (200, "application/xml", (
            '<urlset xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">'
            f"<url><loc>{page}</loc><image:image><image:loc>{u('tomford.test', '/m/noir-extreme.jpg')}</image:loc>"
            "<image:title>Noir Extreme Eau de Parfum</image:title></image:image></url></urlset>").encode()),
    }
    aid, v = _article(u, [{"brand": "Tom Ford", "name": "Noir Extreme", "url": page, "link_ok": True}],
                      body="Tom Ford Noir Extreme je topao miris.")
    p = photo_test.run(aid)["products"][0]
    assert p["pages"][0]["ok"] is False and "403" in p["pages"][0]["result"]
    assert p["candidates"] and p["candidates"][0]["image_url"].endswith("/m/noir-extreme.jpg")
    assert p["candidates"][0]["source_role"].startswith("fotografije iz mape sajta brenda")
    assert SEEN.count("tomford.test/us/noir-extreme-edp/T1AB.html") == 1          # never asked twice
    assert not any(s.startswith("tomford.test/en/") or s.startswith("tomford.test/gb/") for s in SEEN)


def test_a_product_without_photos_does_not_stop_the_others(web):
    """Zara: no suitable photo anywhere. The other perfumes of the same text still get theirs."""
    u = web
    SITES["zara.test"] = {"/rs/sr/miris-p1.html": html_(b"<html><head><title>Zara</title></head><body>bez fotografija</body></html>")}
    SITES["massimodutti.test"] = {"/rs/1985": html_(_page("Massimo Dutti 1985", "/m/1985.jpg"))}
    aid, v = _article(u, [{"brand": "Zara", "name": "Vibrant Leather", "url": u("zara.test", "/rs/sr/miris-p1.html"), "link_ok": True},
                          {"brand": "Massimo Dutti", "name": "1985", "url": u("massimodutti.test", "/rs/1985"), "link_ok": True}],
                      body="Zara Vibrant Leather i Massimo Dutti 1985.")
    by = {p["product"]: p for p in photo_test.run(aid)["products"]}
    assert not by["Zara Vibrant Leather"]["candidates"]
    assert by["Massimo Dutti 1985"]["candidates"]


def test_a_missing_country_page_tries_the_brands_other_country_version_once(web):
    """A country page that is gone (404) is not the end: the same address in the brand's international version."""
    u = web
    SITES["massimodutti.test"] = {"/mt/1985-l01550300": (404, "text/html", b""),
                                  "/en/1985-l01550300": html_(_page("Massimo Dutti 1985", "/m/1985-en.jpg"))}
    aid, v = _article(u, [{"brand": "Massimo Dutti", "name": "1985", "url": u("massimodutti.test", "/mt/1985-l01550300"),
                           "link_ok": True}], body="Massimo Dutti 1985.")
    p = photo_test.run(aid)["products"][0]
    assert p["candidates"] and p["candidates"][0]["image_url"].endswith("/m/1985-en.jpg")
    assert SEEN.count("massimodutti.test/en/1985-l01550300") == 1


def test_country_variants_rules():
    assert ps.country_variants("https://www.zara.com/rs/sr/miris-p1.html") == [
        "https://www.zara.com/ie/en/miris-p1.html", "https://www.zara.com/gb/en/miris-p1.html"]
    assert ps.country_variants("https://www.massimodutti.com/mt/1985-l0155") == [
        "https://www.massimodutti.com/en/1985-l0155", "https://www.massimodutti.com/us/1985-l0155"]
    assert ps.country_variants("https://www.brand.com/proizvod/1985") == []


def test_a_trusted_shop_page_from_the_research_gives_the_exact_products_photo(web, monkeypatch):
    """The brand site fails; the text's own research found the product on one of the owner's trusted shops."""
    u = web
    monkeypatch.setattr(ps, "shop_hosts", lambda: {"parfimerija.test"})
    SITES["tomford.test"] = {"/rs/noir-extreme": (403, "text/html", b"Access Denied")}
    SITES["parfimerija.test"] = {"/tom-ford-noir-extreme-edp": html_(_page("Tom Ford Noir Extreme EDP", "/m/tf-noir.jpg"))}
    shop = u("parfimerija.test", "/tom-ford-noir-extreme-edp")
    aid, v = _article(u, [{"brand": "Tom Ford", "name": "Noir Extreme", "url": u("tomford.test", "/rs/noir-extreme"), "link_ok": True}],
                      body="Tom Ford Noir Extreme je topao miris.",
                      sources=[{"url": shop, "title": "Tom Ford Noir Extreme"}])
    p = photo_test.run(aid)["products"][0]
    assert p["candidates"] and p["candidates"][0]["page_url"] == shop
    assert any("pouzdana prodavnica" in x["role"] for x in p["pages"])


# ------------------------------------------------------------------------------------------------ review of 85d65cd
import pytest  # noqa: E402


@pytest.mark.parametrize("second", [(403, "text/html", b"Access Denied"),
                                    (200, "text/html", b"<html><title>Just a moment...</title><body>captcha cf-challenge</body></html>")])
def test_a_refused_country_version_ends_the_country_search(web, second):
    """Point 1: after 404 only ONE international version is tried; if it refuses, no other country is opened."""
    u = web
    SITES["massimodutti.test"] = {"/mt/1985-l01": (404, "text/html", b""), "/en/1985-l01": second,
                                  "/us/1985-l01": html_(_page("Massimo Dutti 1985", "/m/us.jpg"))}
    aid, v = _article(u, [{"brand": "Massimo Dutti", "name": "1985", "url": u("massimodutti.test", "/mt/1985-l01"), "link_ok": True}],
                      body="Massimo Dutti 1985.")
    p = photo_test.run(aid)["products"][0]
    assert not p["candidates"]
    assert not any(s.startswith("massimodutti.test/us/") for s in SEEN)


def test_a_503_counts_as_a_refusal(web):
    u = web
    SITES["massimodutti.test"] = {"/mt/1985-l01": (503, "text/html", b""),
                                  "/en/1985-l01": html_(_page("Massimo Dutti 1985", "/m/en.jpg"))}
    aid, v = _article(u, [{"brand": "Massimo Dutti", "name": "1985", "url": u("massimodutti.test", "/mt/1985-l01"), "link_ok": True}],
                      body="Massimo Dutti 1985.")
    photo_test.run(aid)
    assert not any(s.startswith("massimodutti.test/en/") for s in SEEN)


def test_sitemap_image_addresses_are_decoded(web):
    u = web
    page = u("tomford.test", "/us/noir/T1.html")
    SITES["tomford.test"] = {
        "/us/noir/T1.html": (403, "text/html", b""),
        "/robots.txt": (200, "text/plain", f"Sitemap: {u('tomford.test', '/sm.xml')}\n".encode()),
        "/sm.xml": (200, "application/xml", (f"<urlset><url><loc>{page}</loc><image:image><image:loc>"
                                             f"{u('tomford.test', '/m/noir-extreme.jpg')}?w=1600&amp;h=900</image:loc>"
                                             "<image:title>Noir Extreme</image:title></image:image></url></urlset>").encode())}
    aid, v = _article(u, [{"brand": "Tom Ford", "name": "Noir Extreme", "url": page, "link_ok": True}], body="Tom Ford Noir Extreme.")
    photo_test.run(aid)
    assert "tomford.test/m/noir-extreme.jpg?w=1600&h=900" in SEEN and not any("&amp;" in x for x in SEEN)
