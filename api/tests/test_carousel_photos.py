"""Owner 2026-12-14: an Instagram carousel is photos (logo at the top, category at the bottom), never text cards;
hashtags must not show as '##'."""
import io

from PIL import Image

from app import db
from app.agents import handlers as h
from app.services import renderer, storage


def _jpg(color) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (1200, 1500), color).save(b, "JPEG")
    return b.getvalue()


def _article(slug: str) -> str:
    cat = db.val("select id from categories where slug = 'moda'")
    a = db.one("insert into articles(kind, title, category_id, state) values ('article', 'Kaputi', %s, 'social_prep') returning id", [cat])
    v = db.one("""insert into article_versions(article_id, version_no, author_kind, headline, body_md, slug, seo_title, meta_description)
                  values (%s, 0, 'agent', 'Pet kaputa za zimu', 'Tekst.', %s, 'SEO', 'Meta') returning id""", [a["id"], slug])
    db.exec("update articles set current_version_id = %s where id = %s", [v["id"], a["id"]])
    return str(a["id"])


def _inline(aid: str, n: int, color, *, origin: str, third_party: bool) -> None:
    path, hsh = storage.save(f"assets/{aid}/inline-{n}.jpg", _jpg(color))
    db.exec("""insert into visual_assets(article_id, format, width, height, storage_path, mime, origin, content_hash, sort, third_party)
               values (%s, 'web_inline', 1200, 1500, %s, 'image/jpeg', %s, %s, %s, %s)""", [aid, path, origin, hsh, n, third_party])


def _spy(monkeypatch) -> list:
    seen = []
    real = renderer.render
    monkeypatch.setattr(renderer, "render", lambda tpl, content, photo=None, report=None:
                        seen.append((tpl["key"], content, photo)) or real(tpl, content, photo, report))
    return seen


def test_carousel_is_photos_with_logo_and_category_never_text_cards(monkeypatch):
    aid = _article("kaputi-karusel")
    storage.save(f"assets/{aid}/photo.png", _jpg((90, 110, 140)))
    _inline(aid, 1, (140, 90, 90), origin="ai_generated", third_party=False)
    _inline(aid, 2, (90, 140, 90), origin="stock_photo", third_party=True)
    _inline(aid, 3, (60, 60, 60), origin="source_image", third_party=True)   # a brand's photo: site only
    seen = _spy(monkeypatch)
    h.prepare_social(aid)
    assert not [k for k, _, _ in seen if k == "ig_carousel"]          # no text slides any more
    sp = db.one("select * from social_posts where article_id = %s and channel = 'instagram_carousel'", [aid])
    assert sp and len(sp["asset_ids"]) == 3                            # featured + AI + free library, not the brand photo
    feed_renders = [(c, p) for k, c, p in seen if k == "ig_post"]
    assert len(feed_renders) == 4                                      # 1 feed post + 3 carousel slides
    assert all(p is not None and c["category"] == "Moda" and not c.get("body") for c, p in feed_renders)
    assert sp["caption"]
    assert [s["photo"] for s in sp["slides"]] == [1, 2, 3]


def test_no_carousel_without_two_own_photos(monkeypatch):
    aid = _article("kaputi-bez-karusela")
    storage.save(f"assets/{aid}/photo.png", _jpg((90, 110, 140)))
    _inline(aid, 1, (60, 60, 60), origin="source_image", third_party=True)
    _spy(monkeypatch)
    h.prepare_social(aid)
    assert not db.one("select 1 from social_posts where article_id = %s and channel = 'instagram_carousel'", [aid])
    assert db.one("select 1 from social_posts where article_id = %s and channel = 'instagram_feed'", [aid])


def test_tiktok_slides_use_photos_when_there_are_some(monkeypatch):
    aid = _article("kaputi-tiktok")
    storage.save(f"assets/{aid}/photo.png", _jpg((90, 110, 140)))
    _inline(aid, 1, (140, 90, 90), origin="ai_generated", third_party=False)
    seen = _spy(monkeypatch)
    h.prepare_social(aid)
    tt = [p for k, _, p in seen if k == "tiktok_photo"]
    assert tt[0] is not None and tt[1] is not None


def test_hashtags_are_stored_without_hash():
    assert h.clean_hashtags(["#beograd", "##moda", "lepota", "#Beograd", " ", "a #b", "stil."]) == ["beograd", "moda", "lepota", "a", "b", "stil"]


def test_social_posts_never_store_a_hash(monkeypatch):
    aid = _article("kaputi-hashtag")
    real = h.run_agent

    def fake(*a, **k):
        res = real(*a, **k)
        if a and a[0] == "social_media":
            res.output["instagram_feed"]["hashtags"] = ["#cliche", "#beograd"]
        return res
    monkeypatch.setattr(h, "run_agent", fake)
    h.prepare_social(aid)
    tags = db.val("select hashtags from social_posts where article_id = %s and channel = 'instagram_feed'", [aid])
    assert tags == ["cliche", "beograd"]
