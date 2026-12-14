"""Owner's request 2026-12-14: Instagram images (logo at the top, category at the bottom; Reel cover with the title at
the bottom; Story with category, title, cliche.rs and "Link u bio") and the Lnk.Bio bio link page."""
import io

import httpx
from PIL import Image

from app import db
from app.adapters import linkbio
from app.agents import handlers as h
from app.services import renderer, storage


def _tpl(key: str) -> dict:
    return db.one("select * from design_templates where key = %s", [key])


def _photo(color=(120, 160, 200)) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (1200, 1500), color).save(b, "PNG")
    return b.getvalue()


def _bright_rows(png: bytes, y0: float, y1: float) -> int:
    """Rows in the band that contain light (logo/text) pixels on a darker photo."""
    im = Image.open(io.BytesIO(png)).convert("L")
    W, H = im.size
    rows = 0
    for y in range(int(y0 * H), int(y1 * H)):
        if max(im.getpixel((x, y)) for x in range(0, W, 3)) > 160:  # logo (beige) and text are lighter than the test photo
            rows += 1
    return rows


def test_instagram_templates_use_the_new_layout():
    for key in ("ig_post", "ig_carousel", "ig_story", "horoscope_ig", "horoscope_story", "ig_reel_cover", "sponsored_ig"):
        t = _tpl(key)
        assert t and t["layout"]["style"] == "ig", key
        assert t["engine"] == "internal" or t["canva_brand_template_id"], key
    assert _tpl("ig_reel_cover")["height"] == 1920
    assert _tpl("ig_story")["layout"]["bottom"] == "story"
    assert _tpl("fb_post")["layout"].get("style") is None  # Facebook keeps its own layout


def test_feed_image_has_logo_on_top_and_category_at_bottom_without_title():
    png = renderer.render(_tpl("ig_post"), {"category": "Moda", "title": "Naslov koji ne ide na sliku", "palette": "ivory"},
                          _photo((90, 110, 130)))
    im = Image.open(io.BytesIO(png))
    assert im.size == (1080, 1350)
    assert _bright_rows(png, 0.04, 0.12) > 10       # logo
    assert _bright_rows(png, 0.88, 0.96) > 10       # category
    assert _bright_rows(png, 0.30, 0.80) == 0       # nothing over the photo: no title on the feed image


def test_reel_cover_has_title_at_bottom_and_story_has_link_block():
    reel = renderer.render(_tpl("ig_reel_cover"), {"category": "Moda", "title": "Pet kaputa koje nosimo ove zime"}, _photo((60, 60, 70)))
    assert Image.open(io.BytesIO(reel)).size == (1080, 1920)
    assert _bright_rows(reel, 0.10, 0.20) > 10 and _bright_rows(reel, 0.70, 0.87) > 40 and _bright_rows(reel, 0.25, 0.60) == 0
    story = renderer.render(_tpl("ig_story"), {"category": "Moda", "title": "Pet kaputa", "body": "Pročitaj ceo tekst"},
                            _photo((60, 60, 70)))
    assert _bright_rows(story, 0.08, 0.14) > 10 and _bright_rows(story, 0.60, 0.85) > 60
    # without a photo (text frame) it still renders with the same elements
    report: dict = {}
    renderer.render(_tpl("ig_story"), {"category": "Moda", "title": "Pet kaputa"}, None, report)
    assert not report.get("overflow")


def test_carousel_and_horoscope_text_slides_fit():
    report: dict = {}
    renderer.render(_tpl("ig_carousel"), {"category": "Lepota", "title": "Korak 1", "body": "Kratak tekst slajda.",
                                          "page": 1, "total": 5}, None, report)
    renderer.render(_tpl("horoscope_ig"), {"kicker": "HOROSKOP", "title": "Ovan · Bik", "body": "OVAN: Dan za hrabre poteze."},
                    None, report)
    assert not report.get("overflow")


def _published_article(title="Zimski kaputi") -> str:
    a = db.one("insert into articles(kind, title, state) values ('article', %s, 'writing') returning id", [title])
    return str(a["id"])


def test_linkbio_test_mode_records_once_and_sends_nothing(monkeypatch):
    calls = []
    monkeypatch.setattr(httpx, "request", lambda *a, **k: calls.append(a) or (_ for _ in ()).throw(AssertionError("no call")))
    db.exec("update integrations set mode = 'test' where key = 'linkbio'")
    aid = _published_article()
    assert linkbio.article_published(aid, "[TEST] Zimski kaputi", "https://cliche.rs/kaputi/", "simulated") == {"mode": "simulated"}
    assert linkbio.article_published(aid, "Zimski kaputi", "https://cliche.rs/kaputi/", "simulated") == {"skipped": "already added"}
    row = db.one("select * from bio_links where article_id = %s", [aid])
    assert row["state"] == "added" and row["title"] == "Zimski kaputi" and not calls
    db.exec("update integrations set mode = 'disabled' where key = 'linkbio'")
    assert linkbio.article_published(_published_article(), "X", "https://cliche.rs/x/", "live") is None
    db.exec("update integrations set mode = 'test' where key = 'linkbio'")


class _R:
    def __init__(self, code, j):
        self.status_code, self._j, self.text = code, j, str(j)

    def json(self):
        return self._j


def test_linkbio_live_adds_link_on_top_and_failure_never_breaks(monkeypatch, owner):
    sent = []
    monkeypatch.setattr(linkbio, "secret", lambda n: "x")
    monkeypatch.setattr(httpx, "post", lambda url, **k: _R(200, {"access_token": "tok", "expires_in": 3600}))

    def req(method, url, **k):
        sent.append((method, url, k.get("data")))
        return _R(200, {"status": True, "errors": [], "data": {"id": 77, "url": "https://lnk.bio/cliche"}})
    monkeypatch.setattr(httpx, "request", req)
    db.exec("""update integrations set mode = 'live', live_authorized_at = now(), config = config || '{"keep_last": 0}'
               where key = 'linkbio'""")
    linkbio._token.clear()
    try:
        aid = _published_article("Beogradski brunch")
        out = linkbio.article_published(aid, "Beogradski brunch", "https://cliche.rs/brunch/", "live", "https://cliche.rs/img.jpg")
        assert out == {"mode": "live", "id": 77}
        assert sent[0][0] == "POST" and sent[0][1].endswith("/lnk/add")
        assert sent[0][2]["title"] == "Beogradski brunch" and sent[0][2]["link"] == "https://cliche.rs/brunch/"
        assert db.val("select external_id from bio_links where article_id = %s and mode = 'live'", [aid]) == "77"

        # Lnk.Bio down: the row is marked failed, the owner is told, nothing raises; retry sends it later
        monkeypatch.setattr(httpx, "request", lambda *a, **k: _R(503, {"status": False}))
        aid2 = _published_article("Druga")
        assert "error" in linkbio.article_published(aid2, "Druga", "https://cliche.rs/druga/", "live")
        assert db.val("select state from bio_links where article_id = %s", [aid2]) == "failed"
        monkeypatch.setattr(httpx, "request", req)
        assert linkbio.retry_failed()[0]["ok"]
        assert db.val("select state from bio_links where article_id = %s", [aid2]) == "added"
    finally:
        db.exec("update integrations set mode = 'test', live_authorized_at = null where key = 'linkbio'")
        linkbio._token.clear()


def test_social_package_gets_reel_cover_and_category(monkeypatch):
    cat = db.val("select id from categories where slug = 'moda'")
    a = db.one("insert into articles(kind, title, category_id, state) values ('article', 'Kaputi', %s, 'social_prep') returning id", [cat])
    v = db.one("""insert into article_versions(article_id, version_no, author_kind, headline, body_md, slug, seo_title, meta_description)
                  values (%s, 0, 'agent', 'Pet kaputa za zimu', 'Tekst.', 'kaputi-reel', 'SEO', 'Meta') returning id""", [a["id"]])
    db.exec("update articles set current_version_id = %s where id = %s", [v["id"], a["id"]])
    seen = []
    real = renderer.render
    monkeypatch.setattr(renderer, "render", lambda tpl, content, photo=None, report=None: seen.append((tpl["key"], content)) or real(tpl, content, photo, report))
    h.prepare_social(str(a["id"]))
    meta = db.val("select meta from articles where id = %s", [a["id"]])
    assert meta["reel_cover"]["path"] and storage.read(meta["reel_cover"]["path"])
    feed = [c for k, c in seen if k == "ig_post"][0]
    assert feed["category"] == "Moda"
    assert {k for k, _ in seen} >= {"ig_post", "ig_story", "ig_reel_cover"}
    assert all(c["category"] == "Moda" for k, c in seen if k in ("ig_story", "ig_reel_cover"))


def test_owner_canva_templates_used_for_ig_and_never_without_photo(monkeypatch):
    # owner 2026-12-14 (template review): the Studio draws the new look; his Canva templates keep their IDs and are
    # used again when a format is switched back to Canva
    assert _tpl("ig_post")["canva_brand_template_id"] == "EAHdvff-zAQ" and _tpl("ig_post")["engine"] == "internal"
    assert _tpl("ig_story")["canva_brand_template_id"] == "EAHdvegfEIY"
    assert _tpl("ig_reel_cover")["canva_brand_template_id"] == "EAHdvc0SNUY"
    db.exec("update design_templates set engine = 'canva' where key = 'ig_post'")
    calls = []
    monkeypatch.setattr(h, "is_live", lambda k: True)
    monkeypatch.setattr(h.canva_ad, "autofill_and_export", lambda tid, fields, title, photo, w, h_, agent: calls.append((tid, fields)) or b"png")
    _, data, origin = h._render_png("ig_post", {"category": "Moda", "title": "T"}, _photo())
    assert origin == "canva" and calls[-1] == ("EAHdvff-zAQ", {"TITLE": "T", "KICKER": "MODA", "BODY": ""})
    n = len(calls)
    _, data, origin = h._render_png("ig_post", {"category": "Moda", "title": "T"}, None)  # sample photo must never ship
    assert origin == "template_render" and len(calls) == n
    db.exec("update design_templates set engine = 'internal' where key = 'ig_post'")
