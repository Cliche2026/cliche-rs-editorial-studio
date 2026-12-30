"""Owner 2026-12-29 (Nina V12): PR 64 was installed and the test on the mascara (aeb1d610…) and perfume (6414ec0c…)
articles failed. Regression tests for the concrete failures, all SIMULATED: the OpenAI answers come from the mock
provider or stand-ins, the brand sites from a local web server; no production credit, no network.

Mascaras (Clinique, MAC, Sensai, Estée Lauder in production): a mascara and its separate wand, a photo she took from
Nina's suggestions that was wrongly exempt from processing, AI illustrations counted as product photos.
Perfumes (Massimo Dutti, Tom Ford, Zara): the direct link and the official photos must win over weak pages; no
product = nothing generated, nothing paid."""
import io
import json

import httpx
import pytest
from PIL import Image, ImageDraw

from photo_fixtures import scene_jpeg
from app import db
from app.agents import handlers as h, providers
from app.services import (brand_media, cover_art, editorial_edit, inline_art, page_images, photo_edits, photo_review,
                          product_sources as ps, revision, storage, visual_qc)

from tests.test_nina_inline_editorial import (BODY_M, BODY_P, MASCARAS, PERFUMES, _article, _asset, _cand, _edit_all,  # noqa: F401
                                              _found, _inline, _owner, no_daily_limits, packshot)
from tests.test_product_sources import SITES, html_, web  # noqa: F401  (fixture)


def mascara_with_wand(w=1600, h_=1600) -> bytes:
    """The mascara case: the tube and its wand side by side on white, two separate pieces of one product."""
    im = Image.new("RGB", (w, h_), (255, 255, 255))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([w * 0.31, h_ * 0.19, w * 0.40, h_ * 0.81], 30, fill=(22, 22, 26))
    d.rectangle([w * 0.325, h_ * 0.44, w * 0.385, h_ * 0.48], fill=(200, 30, 60))      # the label
    d.rectangle([w * 0.56, h_ * 0.19, w * 0.58, h_ * 0.69], fill=(40, 40, 40))          # the wand's stem
    d.ellipse([w * 0.54, h_ * 0.65, w * 0.60, h_ * 0.81], fill=(10, 10, 10))            # the brush
    b = io.BytesIO()
    im.save(b, "JPEG", quality=95)
    return b.getvalue()


def _mock_editor(img, mask, prompt, size):
    return providers.MockProvider().edit_image(img, prompt, mask_png=mask, size=size)


# ================================================================================================ 4. multi-part products
def test_a_mascara_and_its_separate_wand_are_kept_together():
    p = cover_art.prepare(mascara_with_wand(), "Clinique High Impact maskara")
    assert p.cut is not None, p.cut_refused
    r = editorial_edit.edit(mascara_with_wand(), "Clinique High Impact maskara", editor=_mock_editor, art_key="lepota", key="t")
    assert r["ok"], r.get("why")
    comp = r["composition"]
    assert comp["parts"][0]["pieces"] == 2 and comp["checks"]["all_parts_kept"]
    assert comp["checks"]["product_pixels_unchanged"] and comp["composited_original_pixels"] and comp["mask"]
    assert comp["family"] == "beauty" and inline_art.look(r["data"])["look"] == "editorial"


def test_a_separate_mark_beside_a_product_that_has_no_parts_still_stops_the_cut():
    """Only a product made of pieces is cut whole; beside a bottle a separate piece may be a watermark: no cut."""
    p = cover_art.prepare(mascara_with_wand(), "Lumina serum")
    assert p.cut is None and "odvojen element" in p.cut_refused


# ================================================================================================ 1. Image Edits request
def test_the_edit_request_follows_the_openai_reference(monkeypatch):
    seen = {}

    def fake_post(url, json=None, timeout=None, headers=None):  # noqa: A002
        seen.update(url=url, body=json)
        img = io.BytesIO()
        Image.new("RGB", (1536, 1024), (90, 60, 40)).save(img, "JPEG")
        import base64
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(img.getvalue()).decode()}],
                                         "usage": {"input_tokens": 1200, "output_tokens": 4000,
                                                   "input_tokens_details": {"text_tokens": 200, "image_tokens": 1000}}})
    monkeypatch.setattr(providers.httpx, "post", fake_post)
    prov = providers.OpenAIProvider.__new__(providers.OpenAIProvider)
    prov.key, prov.base = "k", "https://api.openai.com/v1"
    usage = {}
    out = prov.edit_image(b"PNG", "Editorial", mask_png=b"MASK", size="1536x1024", usage=usage)
    assert seen["url"].endswith("/images/edits")
    b = seen["body"]
    assert b["model"] == "gpt-image-2.6-sunburst" and b["quality"] == "medium" and b["n"] == 1 and b["store"] is False
    assert b["images"][0]["image_url"].startswith("data:image/png;base64,") and b["mask"]["image_url"].startswith("data:image/png")
    assert out and usage["input_tokens_details"]["image_tokens"] == 1000


def test_costs_count_text_input_image_input_and_image_output_separately():
    cost, parts = photo_edits.cost_eur("gpt-image-2.6-sunburst", {
        "input_tokens": 1200, "output_tokens": 4000, "input_tokens_details": {"text_tokens": 200, "image_tokens": 1000}}, 0.5)
    assert parts == {"text_input_tokens": 200, "image_input_tokens": 1000, "image_output_tokens": 4000,
                     "usd": round((200 * 5 + 1000 * 8 + 4000 * 30) / 1_000_000, 6)}
    assert 0 < cost < 0.5


def test_no_price_means_no_estimate_and_no_paid_call(monkeypatch):
    monkeypatch.setattr(photo_edits.budget, "price_for", lambda *a, **k: None)
    assert photo_edits.estimate_eur("gpt-image-2.6-sunburst", "medium") is None


# ================================================================================================ 1/5/7 the mascara flow
def _mascara_text(monkeypatch, data=None):
    aid = _article(MASCARAS[:1], BODY_M, "5 maskara za zimske večeri")
    _found(monkeypatch, {"Volume Noir maskara": [_cand("a", "Volume Noir maskara", data or mascara_with_wand())]})
    return aid


def test_nina_plans_the_processing_and_nothing_is_paid_before_her_ok(monkeypatch):
    calls = []
    monkeypatch.setattr(h, "_ai_edit", lambda *a, **k: calls.append(1))
    monkeypatch.setattr(h, "_ai_image", lambda *a, **k: pytest.fail("nema text-to-image zamene za proizvod"))
    aid = _mascara_text(monkeypatch)
    h.design(aid, move_state=False)
    assert not calls and not _inline(aid), "bez plaćenog poziva i bez kataloške fotografije u tekstu"
    e = db.one("select * from photo_edits where article_id = %s and target = 'u_tekstu'", [aid])
    assert e["state"] == "ceka" and e["page_url"] == "https://lumina.example.com/volume-noir" and e["identity"].startswith("Ninin izbor")
    assert e["model"] == "gpt-image-2.6-sunburst" and e["quality"] == "medium" and float(e["est_eur"]) > 0
    assert Image.open(io.BytesIO(storage.read(e["original_path"]))).size == (1600, 1600), "original je sačuvan"
    qc = db.val("select meta->'visual_qc' from articles where id = %s", [aid])
    assert any(u.get("kind") == "ceka_obradu" for u in qc["unresolved"]) and "sve rešeno" not in qc["summary"]
    with pytest.raises(h.EditRunError):
        h.run_photo_edits(aid, None)                                   # without her confirmation of the estimate
    with pytest.raises(h.EditRunError):
        h.run_photo_edits(aid, None, confirm_eur=0.001)                # less than the estimate
    assert not calls


def test_her_ok_runs_one_edit_per_photo_and_keeps_everything(monkeypatch):
    aid = _mascara_text(monkeypatch)
    h.design(aid, move_state=False)
    ids = [str(x["id"]) for x in db.all("select id from photo_edits where article_id = %s and target = 'u_tekstu'", [aid])]
    r = _edit_all(aid, ids)
    assert len(r["done"]) == 1 and not r["failed"]
    e = db.one("select * from photo_edits where article_id = %s and target = 'u_tekstu'", [aid])
    assert e["state"] == "obradjeno" and e["result_path"] and e["prompt"] and e["qc"]["checks"]["all_parts_kept"]
    assert e["usage"] is not None and e["cost_eur"] is not None
    x = _inline(aid)[0]
    assert x["composition"]["method"] == "openai_images_edits" and x["composition"]["edit_id"] == str(e["id"])
    assert storage.read(x["composition"]["source_path"]), "original ostaje uz fotografiju"
    assert x["third_party"] and x["source_page_url"] == "https://lumina.example.com/volume-noir"
    qc = db.val("select meta->'visual_qc' from articles where id = %s", [aid])
    assert any(o.get("kind") == "obrada" for o in qc["ok"]) and qc["approval"], "prava i obradu potvrđuje vlasnica"
    # the same photo is never paid again: a second run has nothing to do, a new text of the product reuses it for free
    with pytest.raises(h.EditRunError):
        h.run_photo_edits(aid, ids, confirm_eur=1)
    monkeypatch.setattr(h, "_ai_edit", lambda *a, **k: pytest.fail("ista fotografija se ne obrađuje ponovo"))
    aid2 = _mascara_text(monkeypatch)
    h.design(aid2, move_state=False)
    y = _inline(aid2)
    assert y and y[0]["composition"].get("reused_edit") == str(e["id"])


def test_a_failed_check_is_not_shown_and_not_retried(monkeypatch):
    def white(img, mask, prompt, size, **k):       # a "processing" that leaves a plain backdrop: Nina's check refuses it
        k["out"].update(called=True, cost=0.07, usage={})
        b = io.BytesIO()
        Image.new("RGB", (1536, 1024), (255, 255, 255)).save(b, "JPEG")
        return b.getvalue()
    monkeypatch.setattr(h, "_ai_edit", white)
    aid = _mascara_text(monkeypatch)
    h.design(aid, move_state=False)
    r = _edit_all(aid)
    assert not r["done"] and r["failed"][0]["paid"] and "kataloška" in r["failed"][0]["why"]
    assert not _inline(aid), "neuspela obrada se ne prikazuje kao gotova"
    e = db.one("select * from photo_edits where article_id = %s and target = 'u_tekstu'", [aid])
    assert e["state"] == "neuspelo" and float(e["cost_eur"]) == 0.07
    qc = db.val("select meta->'visual_qc' from articles where id = %s", [aid])
    assert any(u.get("kind") == "neuspela_obrada" for u in qc["unresolved"])
    monkeypatch.setattr(h, "_ai_edit", lambda *a, **k: pytest.fail("bez automatskog ponavljanja"))
    h.design(aid, move_state=False)
    assert h.run_photo_edits(aid, None, confirm_eur=1)["done"] == []


def test_the_article_maximum_stops_a_run(monkeypatch):
    aid = _mascara_text(monkeypatch)
    h.design(aid, move_state=False)
    db.set_setting("photo_edit", {"article_max_eur": 0.01}, None)
    try:
        with pytest.raises(h.EditRunError) as e:
            _edit_all(aid)
        assert "maksimum" in str(e.value)
    finally:
        db.set_setting("photo_edit", {}, None)


def test_auto_mode_stays_within_the_article_maximum(monkeypatch):
    aid = _article(MASCARAS, BODY_M, "5 maskara za zimske večeri")
    _found(monkeypatch, {"Volume Noir maskara": [_cand("a", "Volume Noir maskara", mascara_with_wand())],
                         "Curl Lift maskara": [_cand("b", "Curl Lift maskara", packshot(color=(120, 20, 40)),
                                                     page="https://lumina.example.com/curl-lift")]})
    one = photo_edits.estimate_eur("gpt-image-2.6-sunburst", "medium")
    db.set_setting("photo_edit", {"auto": True, "article_max_eur": one * 1.5}, None)
    try:
        h.design(aid, move_state=False)
    finally:
        db.set_setting("photo_edit", {}, None)
    states = sorted(r["state"] for r in db.all("select state from photo_edits where article_id = %s and target = 'u_tekstu'", [aid]))
    assert states == ["ceka", "obradjeno"], "samo onoliko obrada koliko maksimum po članku dozvoljava"


# ================================================================================================ 1. her choice vs her upload
def _asset_with(aid, alt, data, *, placement="", caption="", origin="source_image", report=None):
    path, hsh = storage.save(f"assets/{aid}/{abs(hash((alt, placement)))}.jpg", data)
    w, h_ = Image.open(io.BytesIO(data)).size
    return str(db.val("""insert into visual_assets(article_id, format, width, height, storage_path, mime, origin, alt_text, caption,
                         content_hash, is_primary, third_party, placement, source_page_url, credit, license, render_report)
                         values (%s,'web_inline',%s,%s,%s,'image/jpeg',%s,%s,%s,%s,false,%s,%s,%s,'Foto: Lumina','Tuđa fotografija',%s)
                         returning id""",
                      [aid, w, h_, path, origin, alt, caption, hsh, origin == "source_image", placement,
                       "https://lumina.example.com/volume-noir" if origin == "source_image" else None, db.Jsonb(report or {})]))


def _chosen(aid, data, alt="Lumina Volume Noir maskara"):
    return _asset_with(aid, alt, data, placement="Volume Noir maskara",
                       report={"input": {"from": "predlog", "candidate": "c1", "identity_checked": False}})


def test_a_photo_she_took_from_ninas_suggestions_is_processed_not_exempt(monkeypatch):
    aid = _article(MASCARAS[:1], BODY_M, "5 maskara za zimske večeri")
    _asset(aid, "Naslovna", scene_jpeg(1800, 1200, (90, 40, 50)), fmt="web_featured", origin="source_image")
    old = _chosen(aid, mascara_with_wand())
    a = db.one("select * from visual_assets where id = %s", [old])
    assert not photo_review.by_owner(a) and photo_review.chosen_by_owner(a)
    revision.request(aid, _owner(), "", "inline")
    _found(monkeypatch, {"Volume Noir maskara": [_cand("z", "Druga Volume Noir", scene_jpeg(1600, 1067))]})
    h.design(aid)
    assert old in {str(x["id"]) for x in _inline(aid)}, "njen izbor se ne menja drugim izvorom"
    e = db.one("select * from photo_edits where article_id = %s", [aid])
    assert e and e["replaces_asset_id"] and str(e["replaces_asset_id"]) == old and "predloga" in e["identity"]
    _edit_all(aid)
    now = _inline(aid)
    assert old not in {str(x["id"]) for x in now}
    x = now[0]
    assert x["render_report"]["input"]["from"] == "predlog", "ostaje njen izbor iz predloga"
    assert x["composition"]["method"] == "openai_images_edits" and storage.read(x["composition"]["source_path"])


def test_a_photo_she_uploaded_herself_is_never_processed(monkeypatch):
    aid = _article(MASCARAS[:1], BODY_M, "5 maskara za zimske večeri")
    _asset(aid, "Naslovna", scene_jpeg(1800, 1200, (90, 40, 50)), fmt="web_featured", origin="source_image")
    mine = _asset(aid, "Lumina Volume Noir maskara", mascara_with_wand(), origin="owner_upload", placement="Volume Noir maskara")
    revision.request(aid, _owner(), "", "inline")
    _found(monkeypatch, {})
    h.design(aid)
    assert mine in {str(x["id"]) for x in _inline(aid)}
    assert not db.val("select count(*) from photo_edits where article_id = %s", [aid])


# ================================================================================================ 2. Nina's check
def test_an_ai_illustration_never_counts_as_the_products_photo():
    aid = _article(PERFUMES, BODY_P, "Parfemi za zimu: topli mirisi")
    _asset(aid, "Naslovna", scene_jpeg(1800, 1200, (90, 40, 50)), fmt="web_featured", origin="source_image")
    _asset_with(aid, "Topla atmosfera", scene_jpeg(1536, 1024, (140, 80, 40)), origin="ai_generated",
                placement="Ambre Nuit parfem", caption=inline_art.AI_CAPTION)
    v = db.one("select v.* from article_versions v join articles a on a.current_version_id = v.id where a.id = %s", [aid])
    qc = visual_qc.check(aid, v, None, "beauty")
    assert [o["kind"] for o in qc["ok"] if o["place"] != "naslovna"] == ["atmosfera"]
    miss = [u for u in qc["unresolved"] if u.get("kind") == "nema_fotografije"]
    assert miss and miss[0]["product"] == "Aurelle Ambre Nuit parfem" and "AI ilustracija" in miss[0]["why"]
    assert "sve rešeno" not in qc["summary"] and qc["all_solved"] is False


def test_a_product_without_any_photo_is_skipped_unpaid(monkeypatch):
    """Zara: nothing suitable found. No AI, no processing, no cost; the next product goes on."""
    monkeypatch.setattr(h, "_ai_image", lambda *a, **k: pytest.fail("nema AI za proizvod"))
    monkeypatch.setattr(h, "_ai_edit", lambda *a, **k: pytest.fail("nema obrade bez originala"))
    aid = _article(PERFUMES, BODY_P, "Parfemi za zimu: topli mirisi")
    _found(monkeypatch, {})
    h.design(aid, move_state=False)
    assert not _inline(aid) and not db.val("select count(*) from photo_edits where article_id = %s", [aid])
    qc = db.val("select meta->'visual_qc' from articles where id = %s", [aid])
    assert any(u.get("kind") == "nema_fotografije" for u in qc["unresolved"])


def test_an_editorial_original_is_not_processed(monkeypatch):
    monkeypatch.setattr(h, "_ai_edit", lambda *a, **k: pytest.fail("kvalitetan editorial se ne obrađuje"))
    aid = _mascara_text(monkeypatch, data=scene_jpeg(1600, 1067, (110, 50, 60)))
    h.design(aid, move_state=False)
    x = _inline(aid)
    assert x and x[0]["composition"] is None and not db.val("select count(*) from photo_edits where article_id = %s", [aid])
    qc = db.val("select meta->'visual_qc' from articles where id = %s", [aid])
    assert [o["kind"] for o in qc["ok"] if o["place"] != "naslovna"] == ["proizvod"]


def test_the_scene_varies_per_product_and_follows_the_category():
    a = editorial_edit.prompt("Tom Ford Ombré Leather", fam="parfem", seed=1)[1]
    b = editorial_edit.prompt("Massimo Dutti 1985", fam="parfem", seed=2)[1]
    assert a != b
    assert editorial_edit.family("", "Tom Ford Ombré Leather parfem", "") == "parfem"
    assert editorial_edit.family("", "MAC Stack maskara", "") == "beauty"
    full, _ = editorial_edit.prompt("MAC Stack maskara", fam="beauty", scene="on rose quartz", seed=0)
    assert "on rose quartz" in full and "No added text" in full and "no collage" in full


# ================================================================================================ 3. sources (perfumes)
def test_the_direct_link_and_the_official_page_come_before_weak_pages():
    v = {"headline": "Parfemi za zimu", "body_md": "", "sources": [], "extra": {}}
    s = ps.ProductSearch({"brand": "Tom Ford", "name": "Ombre Leather", "url": "https://tomford.test/ombre-leather.html"}, v,
                         set(), lambda *a, **k: None)
    s.queue = [("https://blog.test/zima", "stranica kategorije", True),
               ("https://tomford.test/", "naslovna sajta brenda", True),
               ("https://tomford.test/ombre-leather.html", "Miličin link za proizvod", True)]
    assert s.priority(*s.queue[2][:2]) == 0 and s.priority(*s.queue[0][:2]) == 3
    assert s._pick() == 2, "direktan link se otvara prvi"


def test_weak_pages_never_use_the_whole_page_budget(web):
    u = web
    SITES["tomford.test"] = {"/rs/ombre-leather-edp.html": html_(
        f"<html><head><title>Tom Ford Ombre Leather</title><meta property='og:image' content='{u('tomford.test', '/m/ombre.jpg')}'>"
        "</head><body></body></html>".encode())}
    for i in range(4):
        SITES[f"blog{i}.test"] = {"/": html_(b"<html><head><title>Zima</title></head><body>ni\xc5\xa1ta</body></html>")}
    v = {"headline": "Parfemi za zimu", "body_md": "", "sources": [], "extra": {}}
    s = ps.ProductSearch({"brand": "Tom Ford", "name": "Ombre Leather"}, v, set(), lambda *a, **k: None)
    s.net = ps.BudgetView(ps.Budget(requests=40, max_bytes=20_000_000, seconds=60, per_request=10), None)
    for i in range(4):
        s._open(u(f"blog{i}.test", "/"), "stranica iz istraživanja")
    assert s.weak_opened == 2, "najviše dve stranice koje ne imenuju proizvod"
    assert any("ne imenuje proizvod" in (a.get("result") or "") for a in s.attempts)
    s.opened = ps.MAX_PAGES                      # the four are used up ...
    s._open(u("tomford.test", "/rs/ombre-leather-edp.html"), "drugi link iz teksta na sajtu brenda")
    assert s.opened == ps.MAX_PAGES + 1, "... a zvanična stranica proizvoda se ipak otvara"


def test_gallery_og_images_and_preloaded_photos_are_read():
    html = ("<html><head><meta property='og:image' content='https://cdn.brand.test/a.jpg'>"
            "<meta property='og:image' content='https://cdn.brand.test/b.jpg'>"
            "<meta property='product:image' content='https://cdn.brand.test/c.jpg'>"
            "<link rel='preload' as='image' imagesrcset='https://cdn.brand.test/d-640.jpg 640w, https://cdn.brand.test/d-2000.jpg 2000w'>"
            "</head><body></body></html>")
    got = [i["url"] for i in page_images.read(html, "https://brand.test/p")["images"]]
    for want in ("a.jpg", "b.jpg", "c.jpg", "d-2000.jpg"):
        assert any(x.endswith(want) for x in got), (want, got)


# ================================================================================================ 6. Instagram error #10
def test_meta_error_10_names_the_exact_permissions_and_steps(monkeypatch):
    from app.adapters import base

    class R:
        def __init__(self, code, js):
            self.status_code, self._js, self.text = code, js, json.dumps(js)

        def json(self):
            return self._js
    monkeypatch.setattr(base, "integration", lambda name: {"mode": "live", "config": {"ig_user_id": "17841"}})
    monkeypatch.setattr(base, "secret", lambda name: "SECRET123")
    monkeypatch.setattr(brand_media, "_meta", lambda: ("v24.0", "17841", "SECRET123"))
    answers = iter([R(200, {"username": "cliche.rs"}),
                    R(400, {"error": {"code": 10, "message": "(#10) Application does not have permission for this action"}})])
    r = brand_media.connection_status(call=lambda: next(answers))
    text = " ".join(r["steps"])
    assert not r["ok"] and "#10" in text
    for perm in ("instagram_basic", "instagram_manage_insights", "pages_read_engagement", "pages_show_list", "ads_read"):
        assert perm in text
    assert "Business Verification" in text and "App Review" in text and "SECRET123" not in str(r)


def test_error_10_in_the_library_search_pauses_no_brand_account(monkeypatch):
    def refuse(handle):
        raise RuntimeError("Instagram 400 (code 10): (#10) Application does not have permission for this action")
    monkeypatch.setattr(brand_media, "_brand_row", lambda name: None)
    before = db.val("select count(*) from brand_media_searches")
    out = brand_media.discover_for_article(None, [{"brand": "Sensai", "name": "Lash Volumiser 38°C"}], call=refuse)
    assert out["permission"] and "#10" in out["notes"][0]
    assert db.val("select count(*) from brand_media_searches") == before, "nijedan nalog brenda nije pauziran"
