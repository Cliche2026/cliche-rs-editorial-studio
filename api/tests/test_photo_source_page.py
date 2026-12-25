"""Owner 2026-12-25, check before release: someone else's photo needs a real public source page. Addresses with no
site, spaces, a broken form, local names or private IPs are refused (they were saved before, one crashed with 500)."""
import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.services.photo_checks import source_page_error

from test_inline_photos import _article, _img, _owner  # noqa: F401  (fixture module)
from test_inline_photos import _cleanup  # noqa: F401

c = TestClient(app, raise_server_exceptions=False)
BAD = ["https://", "http://", "https:///putanja", "http://[bad", "https://exa mple.rs/x", "javascript:alert(1)",
       "ftp://x.rs/a", "https://localhost/a", "https://127.0.0.1/a", "https://10.0.0.5/a", "https://[::1]/a",
       "https://intranet/a", "https://server.local/a", "https://ana:tajna@primer.rs/a", "https://primer.rs:99999/a",
       # control of PR 44: host form, control characters
       "https://primer..rs", "https://.rs", "https://<b>.rs", "https://primer.rs,https://b.rs", "https://primer.123",
       "https://127.1", "https://0177.0.0.1", "https://primer.rs\x00/a", "https://-primer.rs/a"]
GOOD = ["https://www.vichy.rs/proizvod", "http://primer.rs", "HTTPS://Primer.RS/a?b=1", "  https://ae.clarins.com/x  ", "https://čokolada.rs/a", "https://my-shop.co.rs/a"]


@pytest.mark.parametrize("page", BAD)
def test_bad_pages_refused(page):
    assert source_page_error(page)


@pytest.mark.parametrize("page", GOOD)
def test_good_pages_pass(page):
    assert source_page_error(page) == ""


def test_ready_cover_wants_https_only():
    assert source_page_error("http://primer.rs/a", https_only=True)
    assert source_page_error("https://primer.rs/a", https_only=True) == ""


@pytest.mark.parametrize("page", ["https://", "http://[bad", "https://localhost/a", "https://exa mple.rs/x"])
def test_inline_photo_refuses_bad_source(page):
    hdr, _ = _owner()
    aid = _article()
    r = c.post(f"/api/articles/{aid}/inline-photos", headers=hdr, data={"ownership": "third_party", "source_page": page},
               files={"file": ("f.jpg", _img(), "image/jpeg")})
    assert r.status_code == 400, r.text
    assert "izvor" in r.json()["detail"]
    assert not db.one("select 1 from visual_assets where article_id = %s and third_party", [aid])


@pytest.mark.parametrize("page", ["https://", "http://[bad", "https://127.0.0.1/a"])
def test_cover_upload_refuses_bad_source(page):
    hdr, _ = _owner()
    aid = _article()
    r = c.post(f"/api/articles/{aid}/assets", headers=hdr, params={"ownership": "third_party", "source_page": page},
               files={"file": ("f.jpg", _img(1800, 1000), "image/jpeg")})
    assert r.status_code == 400, r.text
    assert not db.one("select 1 from visual_assets where article_id = %s and third_party", [aid])


def test_inline_photo_good_source_still_saved():
    hdr, _ = _owner()
    aid = _article()
    r = c.post(f"/api/articles/{aid}/inline-photos", headers=hdr,
               data={"ownership": "third_party", "source_page": "https://www.vichy.rs/proizvod"},
               files={"file": ("f.jpg", _img(), "image/jpeg")})
    assert r.status_code == 200, r.text
    row = db.one("select source_page_url from visual_assets where article_id = %s and third_party and active", [aid])
    assert row["source_page_url"] == "https://www.vichy.rs/proizvod"


@pytest.mark.parametrize("page", ["https://localhost/x", "https://exa mple.rs/x", "https://10.1.1.1/x"])
def test_ready_cover_refuses_bad_part_page(page):
    from app.agents import handlers as h
    _, u = _owner()
    aid = _article()
    with pytest.raises(ValueError, match="red 1"):
        h.ready_cover(aid, _img(1600, 900), [{"brand": "Vichy", "product": "Serum", "page_url": page}],
                      "pozadina uklonjena", user_id=u["id"])


def test_nul_in_source_is_400_not_500():
    hdr, _ = _owner()
    aid = _article()
    r = c.post(f"/api/articles/{aid}/inline-photos", headers=hdr,
               data={"ownership": "third_party", "source_page": "https://primer.rs\x00/a"},
               files={"file": ("f.jpg", _img(), "image/jpeg")})
    assert r.status_code == 400, r.text


@pytest.mark.parametrize("page", ["https://", "https://primer.rs\x00/a", "https://www.vichy.rs/p"])
def test_own_photo_keeps_no_source(page):
    hdr, _ = _owner()
    aid = _article()
    r = c.post(f"/api/articles/{aid}/inline-photos", headers=hdr, data={"ownership": "own", "source_page": page},
               files={"file": ("f.jpg", _img(), "image/jpeg")})
    assert r.status_code == 200, r.text
    row = db.one("select source_page_url from visual_assets where article_id = %s and active and origin = 'owner_upload'", [aid])
    assert row and row["source_page_url"] is None
    r = c.post(f"/api/articles/{aid}/assets", headers=hdr, params={"ownership": "own", "source_page": page},
               files={"file": ("f.jpg", _img(1800, 1000), "image/jpeg")})
    assert r.status_code == 200, r.text
    row = db.one("select source_page_url from visual_assets where article_id = %s and active and format = 'web_featured'", [aid])
    assert row and row["source_page_url"] is None
