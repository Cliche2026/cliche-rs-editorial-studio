"""Owner 2026-12-25: Nina keeps the good photos on a revision, shows the relevant ones she is not sure about instead of
throwing them away, and may use the free libraries for horoscopes too."""
import io

import pytest
from photo_fixtures import scene_jpeg
from fastapi.testclient import TestClient
from PIL import Image
from psycopg.types.json import Jsonb

from app import db
from app.agents import handlers as h
from app.agents import mock
from app.main import app
from app.services import images, photo_review, product_sources, publishing, storage

BODY = "Uvod.\n\n### Krem Alfa\n\nTekst o kremu Alfa.\n\n### Serum Beta\n\nTekst o serumu Beta.\n\n### Kraj\n\nKraj."
PRODUCTS = [{"brand": "Brendić", "name": "Krem Alfa", "url": "https://brendic.example.com/alfa"},
            {"brand": "Brendić", "name": "Serum Beta", "url": "https://brendic.example.com/beta"}]


def _jpg(w=1800, h_=1200, color=(200, 180, 150)):
    return scene_jpeg(w, h_, color)   # a photograph, not a flat packshot background (Nina V10)


@pytest.fixture(autouse=True)
def no_daily_limits():
    old = db.all("select id, daily_task_limit from agents")
    start = db.val("select now()")
    db.exec("update agents set daily_task_limit = 0")
    yield
    for r in old:
        db.exec("update agents set daily_task_limit = %s where id = %s", [r["daily_task_limit"], r["id"]])
    db.exec("update agent_runs set created_at = created_at - interval '2 days' where created_at >= %s", [start])


@pytest.fixture
def api(owner):
    from app.security import make_token
    c = TestClient(app)
    c.headers["Authorization"] = f"Bearer {make_token(owner)}"
    return c


def _owner():
    return db.one("select id, role::text role, name from app_users where role = 'owner' limit 1")


def _article(products=PRODUCTS, body=BODY, state="awaiting_approval", headline="Zimska nega", kind="article", extra=None):
    cat = db.val("select id from categories where slug = 'lepota'")
    a = db.one("insert into articles(kind, title, category_id, state) values (%s, %s, %s, 'writing') returning id", [kind, headline, cat])
    aid = str(a["id"])
    db.exec("""insert into article_versions(article_id, version_no, author_kind, headline, body_md, slug, seo_title, meta_description, sources, extra)
               values (%s, 0, 'agent', %s, %s, %s, 'SEO', 'Meta', '[]', %s)""",
            [aid, headline, body, "nega-" + aid[:8], Jsonb(extra if extra is not None else {"products": products})])
    for st in {"awaiting_approval": ("qc_review", "awaiting_approval"), "writing": ()}[state]:
        db.exec("update articles set state = %s where id = %s", [st, aid])
    return aid


def _photo(aid, alt, *, origin="source_image", fmt="web_inline", placement="", report=None, color=(9, 9, 9), page="https://brendic.example.com/x"):
    path, hsh = storage.save(f"assets/{aid}/{abs(hash((alt, fmt, color)))}.jpg", _jpg(color=color))
    return str(db.val("""insert into visual_assets(article_id, format, width, height, storage_path, mime, origin, alt_text, content_hash, is_primary,
                         third_party, placement, source_page_url, render_report)
                         values (%s,%s,1800,1200,%s,'image/jpeg',%s,%s,%s,%s,%s,%s,%s,%s) returning id""",
                      [aid, fmt, path, origin, alt, hsh, fmt == "web_featured", origin in ("source_image", "stock_photo"), placement,
                       page if origin in ("source_image", "stock_photo") else None, Jsonb(report or {})]))


def _av(aid):
    a = db.one("select * from articles where id = %s", [aid])
    return a, db.one("select * from article_versions where id = %s", [a["current_version_id"]])


def _active(aid):
    return {str(r["id"]) for r in db.all("select id from visual_assets where article_id = %s and active and social_post_id is null", [aid])}


def _text(aid, **changes):
    a, v = _av(aid)
    x = {**v, **changes}
    db.exec("""insert into article_versions(article_id, version_no, author_kind, headline, body_md, slug, seo_title, meta_description, sources, extra)
               values (%s, %s, 'agent', %s, %s, %s, 'SEO', 'Meta', '[]', %s)""",
            [aid, v["version_no"] + 1, x["headline"], x["body_md"], v["slug"], Jsonb(x["extra"])])


# ------------------------------------------------------------------ what stays
def test_a_new_headline_alone_keeps_every_photo():
    aid = _article()
    _photo(aid, "Naslovna", fmt="web_featured", origin="owner_upload")
    _photo(aid, "Brendić Krem Alfa"), _photo(aid, "Brendić Serum Beta", color=(8, 8, 8))
    _text(aid, headline="Potpuno drugi naslov")
    assert photo_review.needs_work(*_av(aid)) is False


def test_a_product_that_left_the_text_takes_its_photo_with_it_and_the_rest_stays():
    aid = _article()
    cover = _photo(aid, "Naslovna", fmt="web_featured", origin="owner_upload")
    alfa, beta = _photo(aid, "Brendić Krem Alfa"), _photo(aid, "Brendić Serum Beta", color=(8, 8, 8))
    mine = _photo(aid, "Moj detalj", origin="owner_upload", color=(7, 7, 7))
    _text(aid, extra={"products": PRODUCTS[:1]})
    assert photo_review.needs_work(*_av(aid)) is True
    runs = db.val("select count(*) from agent_runs")
    h.design(aid, move_state=False)
    assert _active(aid) == {cover, alfa, mine} and beta not in _active(aid)
    assert db.val("select count(*) from agent_runs") == runs, "ništa novo za traženje: bez poziva agenta"
    note = _av(aid)[0]["meta"]["visual_note"]
    assert "zadržano 2" in note and "Serum Beta" in note
    assert photo_review.needs_work(*_av(aid)) is False


def test_an_added_product_is_looked_for_once():
    aid = _article(PRODUCTS[:1])
    _photo(aid, "Naslovna", fmt="web_featured", origin="owner_upload"), _photo(aid, "Brendić Krem Alfa")
    db.exec("update articles set design_spec = %s where id = %s", [Jsonb({"products_searched": ["Brendić Krem Alfa"]}), aid])
    assert photo_review.needs_work(*_av(aid)) is False
    _text(aid, extra={"products": PRODUCTS})
    assert photo_review.needs_work(*_av(aid)) is True
    h.design(aid, move_state=False)   # the search is off in test mode: nothing found, and it is not repeated every tick
    assert photo_review.needs_work(*_av(aid)) is False


# ------------------------------------------------------------------ suggestions
def _found(monkeypatch, cands, identity):
    monkeypatch.setattr(h, "_research_enabled", lambda: True)
    monkeypatch.setattr(images, "gather_candidates", lambda *a, **k: ([], []))

    class S:
        def __init__(self, x): self.x = x
        def finish(self): return [dict(c) for c in self.x], [], []
    monkeypatch.setattr(product_sources, "search_many", lambda prods, *a, **k: [S(cands.get(p.get("name"), [])) for p in prods])
    monkeypatch.setattr(h.brand_store, "record", lambda *a, **k: {"saved": True})
    orig = mock.GENERATORS["designer"]

    def gen(ctx):
        out = orig(ctx)
        for p in out.get("picks", []) if ctx.get("pick") else []:
            p["identity"] = identity
        return out
    monkeypatch.setitem(mock.GENERATORS, "designer", gen)


def _cand(n, name, **kw):
    return {"kind": "image", "image_url": f"https://brendic.example.com/{n}.jpg", "page_url": f"https://brendic.example.com/{name}", "host": "brendic.example.com",
            "publisher": "Brendić", "alt": name, "page_title": name, "data": _jpg(), "w": 1800, "h": 1200, "preview": images.thumbnail(_jpg()), **kw}


def test_uncertain_photos_are_kept_as_suggestions_not_thrown_away(api, monkeypatch):
    aid = _article(PRODUCTS[:1])
    _found(monkeypatch, {"Krem Alfa": [_cand("a", "Alfa"), _cand("b", "Alfa2"),
                                       _cand("c", "Pogresan", match={"level": "pogresno", "reason": "druga linija"})]}, "nesigurno")
    h.design(aid, move_state=False)
    assert not db.val("select 1 from visual_assets where article_id = %s and format = 'web_inline' and origin = 'source_image'", [aid])
    got = photo_review.listed(aid)
    assert {x["image_url"][-5:] for x in got} == {"a.jpg", "b.jpg"}, "dokazano pogrešan proizvod se ne nudi"
    a = next(x for x in got if x["identity"] == "nesigurno")
    assert a["rights_state"] == "nije_utvrdjeno" and a["placement"] == "Krem Alfa" and "Brendić Krem Alfa" in a["product"]
    assert a["page_url"].startswith("https://brendic") and storage.resolve(a["preview_path"])
    shown = api.get(f"/api/articles/{aid}").json()["photo_candidates"]
    assert shown[0]["preview_url"] and shown[0]["preview_path"] is None


def test_she_takes_a_suggestion_and_the_permission_is_still_asked_at_approval(api, monkeypatch):
    aid = _article(PRODUCTS[:1])
    _photo(aid, "Naslovna", fmt="web_featured", origin="owner_upload")
    _found(monkeypatch, {"Krem Alfa": [_cand("a", "Alfa")]}, "slican")
    h.design(aid, move_state=False)
    cid = photo_review.listed(aid)[0]["id"]
    monkeypatch.setattr(images, "download_image", lambda url: (_jpg(), 1800, 1200))
    url = f"/api/articles/{aid}/photo-candidates/{cid}/use"
    r = api.post(url, json={})
    assert r.status_code == 409 and "potvrdi" in r.json()["detail"], "identitet mora da proveri ona"
    r = api.post(url, json={"identity_checked": True})
    assert r.status_code == 200 and r.json()["needs_permission"] is True
    new = db.one("select * from visual_assets where id = %s", [r.json()["asset_id"]])
    assert new["third_party"] and new["placement"] == "Krem Alfa" and new["origin"] == "source_image"
    assert [x["id"] for x in publishing.photos_needing_rights(aid)] == [str(new["id"])]
    with pytest.raises(publishing.ApprovalError, match="dozvola nije potvrđena"):
        publishing.approve_article(aid, _owner())
    assert api.post(url, json={"identity_checked": True}).status_code == 404, "drugi klik ne dodaje istu fotografiju"
    _text(aid, headline="Novi naslov")
    assert photo_review.needs_work(*_av(aid)) is False
    h.design(aid, move_state=False)
    assert str(new["id"]) in _active(aid), "njen izbor ostaje"


def test_a_forbidden_source_is_shown_but_cannot_be_used(api, monkeypatch):
    aid = _article(PRODUCTS[:1])
    _found(monkeypatch, {"Krem Alfa": [_cand("a", "Alfa")]}, "tacan")
    monkeypatch.setattr(h.cover, "source_rights", lambda *a, **k: {"state": "nepotvrdjeno", "label": "", "source_id": "1", "source_state": "odbijeno",
                                                                   "source_label": "izvor je odbijen", "edit_restrictions": ""})
    h.design(aid, move_state=False)
    c = photo_review.listed(aid)[0]
    assert c["rights_state"] == "zabranjeno" and c["preview_path"] is None
    r = api.post(f"/api/articles/{aid}/photo-candidates/{c['id']}/use", json={"identity_checked": True})
    assert r.status_code == 409 and "ne sme" in r.json()["detail"]


def test_a_dismissed_suggestion_does_not_come_back_and_a_small_one_never_becomes_the_cover(api, monkeypatch):
    aid = _article(PRODUCTS[:1])
    _found(monkeypatch, {"Krem Alfa": [_cand("a", "Alfa"), _cand("b", "Alfa2")]}, "nesigurno")
    h.design(aid, move_state=False)
    one, two = photo_review.listed(aid)
    assert api.post(f"/api/articles/{aid}/photo-candidates/{one['id']}/dismiss").status_code == 200
    h.design(aid, trigger="manual", move_state=False)
    left = photo_review.listed(aid)
    assert one["image_url"] not in {x["image_url"] for x in left} and two["image_url"] in {x["image_url"] for x in left}
    monkeypatch.setattr(images, "download_image", lambda url: (_jpg(1200, 800), 1200, 800))
    r = api.post(f"/api/articles/{aid}/photo-candidates/{left[0]['id']}/use", json={"place": "naslovna", "identity_checked": True})
    assert r.status_code == 400 and "premala" in r.json()["detail"] and photo_review.listed(aid)


def test_an_address_with_a_secret_is_never_stored(monkeypatch):
    aid = _article(PRODUCTS[:1])
    c = _cand("a", "Alfa")
    c["image_url"] += "?token=tajna123456"
    _found(monkeypatch, {"Krem Alfa": [c]}, "nesigurno")
    h.design(aid, move_state=False)
    x = photo_review.listed(aid)[0]
    assert "tajna" not in x["image_url"] and x["full_path"] and x["downloadable"]


def test_a_photo_approved_in_another_article_is_offered_first(monkeypatch):
    old = _article(PRODUCTS[:1])
    _photo(old, "Brendić Krem Alfa", color=(50, 60, 70))
    db.exec("alter table articles disable trigger articles_state_guard_t")
    db.exec("update articles set state = 'published' where id = %s", [old])
    db.exec("alter table articles enable trigger articles_state_guard_t")
    aid = _article(PRODUCTS[:1])
    _found(monkeypatch, {"Krem Alfa": []}, "tacan")
    h.design(aid, move_state=False)
    assert _active(aid) and publishing.photos_needing_rights(aid), "dozvola se za novi tekst potvrđuje ponovo"
    db.exec("update visual_assets set active = false where article_id = %s", [old])   # the tests after this one start clean


# ------------------------------------------------------------------ the existing photo against a new one
def test_on_a_photo_revision_nina_may_keep_the_photo_that_is_there(monkeypatch):
    from app.services import revision
    aid = _article(PRODUCTS[:1])
    cover, alfa = _photo(aid, "Naslovna", fmt="web_featured", origin="owner_upload"), _photo(aid, "Brendić Krem Alfa")
    revision.request(aid, _owner(), "", "photos")
    _found(monkeypatch, {"Krem Alfa": [_cand("a", "Alfa")]}, "tacan")   # the mock picks the first: the existing one
    h.design(aid)
    assert _active(aid) == {cover, alfa}
    assert [x["image_url"] for x in photo_review.listed(aid)] == ["https://brendic.example.com/a.jpg"]


# ------------------------------------------------------------------ free libraries for the horoscope
def _stock(monkeypatch):
    monkeypatch.setattr(h, "_research_enabled", lambda: True)
    monkeypatch.setattr(h, "_stock", lambda: ("pixabay", "kljuc"))
    asked = []

    def search(provider, q, key):
        asked.append(q)
        return [{"kind": "image", "stock": "pixabay", "image_url": f"https://pixabay.com/get/{q.replace(' ', '-')}_1280.jpg", "preview_url": "https://pixabay.com/p.jpg",
                 "page_url": f"https://pixabay.com/photos/{q.replace(' ', '-')}-1/", "host": "pixabay.com", "publisher": "ana / Pixabay", "alt": q,
                 "width": 4000, "brand_page": False}]
    monkeypatch.setattr(images, "stock_search", search)
    monkeypatch.setattr(images, "fetch_preview", lambda url: images.thumbnail(_jpg()))
    monkeypatch.setattr(images, "download_image", lambda url: (_jpg(), 1800, 1200))
    return asked


def test_a_weekly_horoscope_uses_a_fitting_free_photo_before_ai(monkeypatch):
    extra = {"period": "weekly", "signs": {}, "visual_style": "ljudi",
             "visuals": [{"slot": "cover", "image_prompt": "p", "stock_query": "movie night popcorn", "caption": "Kokice", "alt_text": "Kokice"},
                         {"slot": "sign", "sign": "lav", "image_prompt": "p", "caption": "Lav bira", "alt_text": "Lav"}]}
    aid = _article(kind="horoscope", body="Uvod.\n\n## Lav\n\nTekst.", extra=extra)
    asked = _stock(monkeypatch)
    made = []
    monkeypatch.setattr(h, "_ai_image", lambda *a, **k: (made.append(a[0]), (_jpg(), "ai_generated"))[1])
    h.design(aid, move_state=False)
    assert asked == ["movie night popcorn"] and len(made) == 1, "AI pravi samo sliku bez upita za biblioteku"
    cover = db.one("select * from visual_assets where article_id = %s and active and is_primary", [aid])
    assert "Pixabay" in cover["credit"] and h.social_photo(aid), "licenca pokriva i mreže"


def test_a_monthly_horoscope_gets_a_free_cover_instead_of_none(monkeypatch):
    aid = _article(kind="horoscope", body="Uvod.", extra={"period": "monthly", "signs": {}})
    asked = _stock(monkeypatch)
    orig = mock.GENERATORS["designer"]
    monkeypatch.setitem(mock.GENERATORS, "designer", lambda ctx: orig(ctx) if ctx.get("pick") else
                        {**orig(ctx), "featured_photo": {"source": "stock", "stock_query": "winter morning window"}})
    h.design(aid, move_state=False)
    assert asked == ["winter morning window"]
    assert db.val("select origin from visual_assets where article_id = %s and active and is_primary", [aid])


def test_both_free_libraries_are_asked_when_both_are_on(monkeypatch):
    monkeypatch.setattr(h, "_stock", lambda: ("pixabay", "a"))
    monkeypatch.setattr(h, "is_live", lambda name: True)
    from app import config
    monkeypatch.setattr(type(config.get_settings()), "secret", lambda self, env: "k")
    assert [n for n, _ in h._stocks()] == ["pixabay", "pexels"]


def test_milicas_source_of_the_place_itself_is_used_and_news_sites_are_not():
    v = {"headline": "Tri stola: Langouste i drugi", "subtitle": "", "extra": {}, "body_md": "### Langouste\n\nTekst.",
         "sources": [{"url": "https://www.langouste.rs/galerija"}, {"url": "https://www.blic.rs/langouste"}, {"url": "https://nekiportal.rs/x"}]}
    assert h._own_pages(v) == ["https://www.langouste.rs/galerija"]
