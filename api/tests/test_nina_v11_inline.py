"""Owner 2026-12-29 (mascara test article): photos in the text stayed on white backgrounds. An unchanged catalogue
photo is never a finished editorial revision; she can send a photo's direct link; Nina checks the visuals herself and
keeps solved and unsolved places apart. Mock data only: no paid AI call, no network."""
import pytest
from psycopg.types.json import Jsonb

from photo_fixtures import scene_jpeg
from app import db
from app.agents import handlers as h, mock
from app.services import brand_media, images, inline_art, photo_review, revision, storage, visual_qc

from tests.test_nina_inline_editorial import (BODY_M, MASCARAS, POSTS, _account, _article, _asset, _found, _inline,  # noqa: F401
                                              _meta_live, _owner, _person, api, no_daily_limits, packshot)

IMG = "https://lumina.example.com/media/volume-noir-maskara.jpg"
PAGE = "https://lumina.example.com/volume-noir"


def _link(monkeypatch, data, title="Lumina Volume Noir maskara", refuse=None):
    def dl(url):
        if refuse:
            raise images.ImageRejected(refuse)
        assert url == IMG
        return images.normalize(data)
    monkeypatch.setattr(images, "download_image", dl)
    monkeypatch.setattr(images, "_get", lambda url, *a, **k: (
        f"<html><head><title>{title}</title></head><body><img src='{IMG}' alt='{title}'></body></html>".encode(), "text/html", url))


# ------------------------------------------------------------------------------------------------ photo from a link
def test_a_photo_from_her_link_is_placed_in_the_products_section_with_its_source(monkeypatch):
    aid = _article(MASCARAS, BODY_M, "5 maskara za zimske večeri")
    _link(monkeypatch, scene_jpeg(1600, 1067, (110, 50, 60)))
    r = h.place_from_url(aid, IMG, page_url=PAGE, product="Lumina Volume Noir maskara")
    assert r["ok"] and r["placement"] == "Volume Noir maskara" and r["identity"] == "tacno"
    x = _inline(aid)[0]
    assert x["source_url"] == IMG and x["source_page_url"] == PAGE and x["third_party"]
    assert x["render_report"]["from"] == "direktan link vlasnice"
    qc = db.val("select meta->'visual_qc' from articles where id = %s", [aid])
    assert any(a["place"] == x["alt_text"] for a in qc["approval"]), "prava tuđe fotografije potvrđuje vlasnica"
    assert db.val("select count(*) from audit_logs where action = 'inline_photo.from_url' and entity_id = %s", [aid]) == 1


def test_a_catalogue_photo_from_her_link_is_stylized_not_placed_as_it_is(monkeypatch):
    aid = _article(MASCARAS, BODY_M, "5 maskara za zimske večeri")
    _link(monkeypatch, packshot())
    r = h.place_from_url(aid, IMG, page_url=PAGE, product="Lumina Volume Noir maskara")
    x = _inline(aid)[0]
    assert r["stylized"] and (x["composition"] or {}).get("kind") == "u_tekstu"
    assert inline_art.look(storage.read(x["storage_path"]))["look"] == "editorial"
    assert not photo_review.catalogue(x, "beauty")


def test_a_link_that_does_not_name_the_product_needs_her_confirmation(monkeypatch):
    aid = _article(MASCARAS, BODY_M, "5 maskara za zimske večeri")
    other = "https://lumina.example.com/media/IMG_2231.jpg"

    def dl(url):
        return images.normalize(scene_jpeg(1600, 1067))
    monkeypatch.setattr(images, "download_image", dl)
    monkeypatch.setattr(images, "_get", lambda url, *a, **k: (b"<html><head><title>Lumina</title></head></html>", "text/html", url))
    with pytest.raises(h.PhotoLinkError) as e:
        h.place_from_url(aid, other, page_url="https://lumina.example.com/", product="Lumina Volume Noir maskara")
    assert e.value.status == 409 and "potvrdi" in str(e.value)
    assert not _inline(aid)
    r = h.place_from_url(aid, other, page_url="https://lumina.example.com/", product="Lumina Volume Noir maskara",
                         confirm_identity=True)
    assert r["identity"] == "vlasnica"


def test_a_link_to_another_product_is_refused(monkeypatch):
    aid = _article(MASCARAS, BODY_M, "5 maskara za zimske večeri")
    _link(monkeypatch, scene_jpeg(1600, 1067), title="Lumina Curl Lift maskara")
    monkeypatch.setattr(h.product_match, "judge", lambda *a, **k: {"level": "pogresno", "reason": "stranica navodi Curl Lift"})
    with pytest.raises(h.PhotoLinkError) as e:
        h.place_from_url(aid, IMG, page_url=PAGE, product="Lumina Volume Noir maskara", confirm_identity=True)
    assert e.value.status == 409 and "drugi proizvod" in str(e.value) and not _inline(aid)


def test_a_refused_download_is_not_bypassed(monkeypatch):
    aid = _article(MASCARAS, BODY_M, "5 maskara za zimske večeri")
    _link(monkeypatch, b"", refuse="sajt je odbio zahtev (403)")
    with pytest.raises(h.PhotoLinkError) as e:
        h.place_from_url(aid, IMG, page_url=PAGE, product="Lumina Volume Noir maskara")
    assert "ne zaobilazi zaštitu" in str(e.value) and "Sa računara" in str(e.value)


def test_the_link_endpoint(api, monkeypatch):
    aid = _article(MASCARAS, BODY_M, "5 maskara za zimske večeri")
    _link(monkeypatch, scene_jpeg(1600, 1067, (100, 40, 50)))
    r = api.post(f"/api/articles/{aid}/inline-photos/from-url", json={"image_url": IMG, "page_url": PAGE,
                                                                       "product": "Lumina Volume Noir maskara"})
    assert r.status_code == 200, r.text
    r = api.post(f"/api/articles/{aid}/inline-photos/from-url", json={"image_url": "ftp://x", "product": ""})
    assert r.status_code == 400


# ------------------------------------------------------------------------------------------------ Nina's own check
def test_nina_finds_duplicates_and_low_resolution_and_keeps_the_lists_apart():
    aid = _article(MASCARAS, BODY_M, "5 maskara za zimske večeri")
    scene = scene_jpeg(1600, 1067, (120, 60, 70))
    _asset(aid, "Lumina Volume Noir maskara", scene, placement="Volume Noir maskara")
    _asset(aid, "Lumina Curl Lift maskara", scene, placement="Curl Lift maskara", page="https://lumina.example.com/curl-lift")
    _asset(aid, "Mala", scene_jpeg(500, 330, (30, 90, 40)), placement="Kraj")
    v = db.one("select v.* from article_versions v join articles a on a.current_version_id = v.id where a.id = %s", [aid])
    qc = visual_qc.check(aid, v, None, "beauty")
    why = {u["place"]: u["why"] for u in qc["unresolved"]}
    assert "duplikat" in why["Lumina Curl Lift maskara"]
    assert "Mala" in why
    assert [o["place"] for o in qc["ok"]] == ["Lumina Volume Noir maskara"]
    assert "NEREŠENO" in qc["summary"]


# ------------------------------------------------------------------------------------------------ the revision itself
def test_an_official_instagram_post_comes_before_a_catalogue_packshot(monkeypatch):
    _meta_live(monkeypatch)
    aid = _article(MASCARAS[:1], BODY_M, "5 maskara za zimske večeri")
    brand_media.discover_for_article(aid, MASCARAS[:1], call=lambda h_: _account("https://lumina.example.com", POSTS))
    from tests.test_nina_inline_editorial import _cand
    _found(monkeypatch, {"Volume Noir maskara": [_cand("a", "Volume Noir", packshot())]})
    h.design(aid, move_state=False)
    emb = db.all("select * from visual_assets where article_id = %s and active and format = 'web_embed'", [aid])
    assert len(emb) == 1 and emb[0]["placement"] == "Volume Noir maskara"
    assert not [x for x in _inline(aid) if x["placement"] == "Volume Noir maskara"]
    assert "imala prednost pred kataloškom" in (db.val("select meta->>'visual_note' from articles where id = %s", [aid]) or "")


def test_an_older_person_photo_with_nothing_new_found_is_looked_at_and_not_cut(monkeypatch):
    """PR 62 nit: a campaign shot of a person placed before Nina marked people (no person flag saved) looks like a
    catalogue photo on its plain backdrop. With nothing new found, she still looks at it, and it stays as it is."""
    aid = _article(MASCARAS[:1], BODY_M, "5 maskara za zimske večeri")
    _asset(aid, "Naslovna", scene_jpeg(1800, 1200, (90, 40, 50)), fmt="web_featured", origin="ai_generated")
    old = _asset(aid, "Lumina Volume Noir maskara", _person(), placement="Volume Noir maskara")
    revision.request(aid, _owner(), "", "inline")
    _found(monkeypatch, {})
    orig = mock.GENERATORS["designer"]
    looked = []

    def gen(ctx):
        out = orig(ctx)
        if ctx.get("pick"):
            looked.extend(ctx["offered"])
            out["people"] = [i for i in ctx["offered"] if i.startswith(("e", "k"))]
        return out
    monkeypatch.setitem(mock.GENERATORS, "designer", gen)
    monkeypatch.setattr(h, "_ai_image", lambda *a, **k: pytest.fail("bez AI slike"))
    h.design(aid)
    assert looked, "Nina je pogledala staru fotografiju"
    x = next(r for r in _inline(aid) if str(r["id"]) == old)
    assert x["active"] and x["composition"] is None, "kadar osobe se ne seče"
    qc = db.val("select meta->'visual_qc' from articles where id = %s", [aid])
    assert not any(u["place"] == "Lumina Volume Noir maskara" for u in qc["unresolved"])


# ------------------------------------------------------------------------------------------------ Instagram status
def test_instagram_status_names_what_is_missing(monkeypatch):
    from app.adapters import base
    monkeypatch.setattr(base, "integration", lambda name: {"mode": "mock", "config": {}})
    monkeypatch.setattr(base, "secret", lambda name: "")
    r = brand_media.connection_status()
    assert not r["ok"] and len(r["steps"]) == 3
    assert any("Uživo" in s for s in r["steps"]) and any("ig_user_id" in s for s in r["steps"]) \
        and any("META_PAGE_TOKEN" in s for s in r["steps"])


class _R:
    def __init__(self, code, js):
        self.status_code, self._js, self.text = code, js, str(js)

    def json(self):
        return self._js


def test_instagram_status_with_an_expired_token_and_when_it_works(monkeypatch):
    from app.adapters import base
    monkeypatch.setattr(base, "integration", lambda name: {"mode": "live", "config": {"ig_user_id": "17841"}})
    monkeypatch.setattr(base, "secret", lambda name: "SECRET123")
    monkeypatch.setattr(brand_media, "_meta", lambda: ("v24.0", "17841", "SECRET123"))
    r = brand_media.connection_status(call=lambda: _R(400, {"error": {"code": 190, "message": "Session has expired"}}))
    assert not r["ok"] and "istekao" in r["steps"][0] and "SECRET123" not in str(r) and r["detail"] == "Session has expired"
    answers = iter([_R(200, {"username": "cliche.rs"}), _R(200, {"business_discovery": {"username": "cliche.rs"}})])
    r = brand_media.connection_status(call=lambda: next(answers))
    assert r["ok"] and r["account"] == "cliche.rs" and "library" in r


def test_instagram_handles_include_the_brands_beauty_account():
    hs = brand_media._handles("Tom Ford", "")
    assert "tomford" in hs and "tomfordbeauty" in hs and len(hs) <= brand_media.MAX_HANDLES
