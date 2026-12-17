"""Owner 2026-12-16: the Designer could not take a single photo from brand sites (Volvo, Audi, BMW, Mercedes, Lexus).
Brand pages are now read like a browser (curl_cffi, Chrome handshake), lazy-loaded and JavaScript galleries are read, and
the owner sees why a product photo is missing."""
import http.server
import io
import threading

import pytest
from PIL import Image

from app.agents import handlers as h
from app.services import images, products, rss, webget


def _jpeg(w=1400, h=900) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (w, h), (120, 130, 140)).save(b, "JPEG")
    return b.getvalue()


PAGES = {
    "/": (200, "text/html", b"<html><head><meta property='og:image' content='/auto.jpg'></head></html>"),
    "/stari": (301, "text/html", b""),
    "/auto.jpg": (200, "image/jpeg", _jpeg()),
    "/zabranjeno": (403, "text/html", b"Access Denied"),
}


class _Handler(http.server.BaseHTTPRequestHandler):
    seen_ua: list[str] = []

    def do_GET(self):  # noqa: N802
        _Handler.seen_ua.append(self.headers.get("User-Agent", ""))
        status, ctype, body = PAGES.get(self.path, (404, "text/html", b""))
        self.send_response(status)
        if status == 301:
            self.send_header("Location", "/")
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture
def server(monkeypatch):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    # the test server is local; production refuses private addresses, here every name is pinned to it
    monkeypatch.setattr(webget, "check_public_url", lambda url: "127.0.0.1")
    yield f"http://brend.test:{srv.server_address[1]}"
    srv.shutdown()


def test_brand_page_and_photo_are_read_like_a_browser(server):
    _Handler.seen_ua.clear()
    cands = images.page_candidates(server + "/stari", brand=True)   # redirect followed, name pinned to the checked IP
    assert [c["image_url"] for c in cands] == [server + "/auto.jpg"]
    data, w, h_ = images.download_image(cands[0]["image_url"])
    assert (w, h_) == (1400, 900) and data[:2] == b"\xff\xd8"
    if webget.curl_requests is not None:
        assert all("Chrome" in ua for ua in _Handler.seen_ua), _Handler.seen_ua


def test_refusal_is_explained(server):
    with pytest.raises(images.ImageRejected, match="403.*odbija"):
        images.download_image(server + "/zabranjeno")
    assert products.check(server + "/zabranjeno") == (None, "403")
    assert products.check(server + "/nema") == (False, "404")
    assert products.check(server + "/") == (True, "200")


def test_httpx_is_used_when_curl_fails(server, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("curl nije uspeo")
    monkeypatch.setattr(webget, "_curl_once", broken)
    page = webget.get(server + "/", "text/html", 100_000)
    assert page.status == 200 and b"og:image" in page.body


def test_too_large_body_is_refused(server, monkeypatch):
    with pytest.raises(images.ImageRejected, match="prevelika"):
        images._get(server + "/auto.jpg", "image/*", 1000)


def test_lazy_photos_without_width_and_javascript_galleries(monkeypatch):
    lazy = b"""<html><body><img src="data:image/gif;base64,R0lGOD" data-src="/xc90-front.jpg" alt="XC90">
    <img src="/ikonica.svg"><img src="/mala.jpg" width="200"></body></html>"""
    js = b"""<html><head></head><body><div id="app"></div><script id="__NEXT_DATA__" type="application/json">
    {"gallery":[{"src":"https:\\/\\/cdn.auto.example.com\\/media\\/xc90-side.jpg?w=2400"},
    {"src":"https://cdn.auto.example.com/media/logo-volvo.png"}]}</script></body></html>"""
    pages = {"https://auto.example.com/xc90": lazy, "https://auto.example.com/x3": js}
    monkeypatch.setattr(images, "_get", lambda url, accept, limit: (pages[url], "text/html", url))
    urls = [c["image_url"] for c in images.page_candidates("https://auto.example.com/xc90", brand=True)]
    assert urls == ["https://auto.example.com/xc90-front.jpg"]
    urls = [c["image_url"] for c in images.page_candidates("https://auto.example.com/x3", brand=True)]
    assert urls == ["https://cdn.auto.example.com/media/xc90-side.jpg?w=2400"]


def test_ipv4_is_preferred(monkeypatch):
    infos = [(rss.socket.AF_INET6, 1, 6, "", ("2a02:26f0::1", 443, 0, 0)), (rss.socket.AF_INET, 1, 6, "", ("23.1.2.3", 443))]
    monkeypatch.setattr(rss.socket, "getaddrinfo", lambda *a, **k: infos)
    assert rss.check_public_url("https://www.volvocars.com/rs/") == "23.1.2.3"


def test_owner_sees_why_a_product_photo_is_missing(monkeypatch):
    def refused(url, accept, limit, timeout=None, **k):
        raise images.ImageRejected("www.bmw.rs je vratio 403 (sajt odbija automatsko preuzimanje)")
    monkeypatch.setattr(images, "_get", refused)
    slots = [{"slot": "1", "source": "product", "page": "https://www.bmw.rs/x3", "want": "BMW X3",
              "product": {"brand": "BMW", "name": "X3", "url": "https://www.bmw.rs/x3", "link_ok": True}}]
    by_id, per_slot = h._collect(slots, {}, {"extra": {}, "sources": []}, True, problems := [])
    assert per_slot == {"1": []} and "403" in slots[0]["why"] and problems
