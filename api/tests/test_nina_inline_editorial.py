"""Owner 2026-12-28 (Nina V10): photos in the text are editorial, never a catalogue look by default; a packshot is
stylized only when editing is allowed; Nina checks quality herself; „Samo fotografije u tekstu“ leaves the cover, the
text and the social posts alone; official Instagram posts and Reels go to a library with their rights. Mock data only:
no paid AI call, no network."""
import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFilter
from psycopg.types.json import Jsonb

from photo_fixtures import scene_jpeg
from app import db
from app.agents import handlers as h, mock
from app.main import app
from app.services import brand_media, images, inline_art, photo_review, product_sources, publishing, revision, storage

MASCARAS = [{"brand": "Lumina", "name": "Volume Noir maskara", "url": "https://lumina.example.com/volume-noir"},
            {"brand": "Lumina", "name": "Curl Lift maskara", "url": "https://lumina.example.com/curl-lift"}]
PERFUMES = [{"brand": "Aurelle", "name": "Ambre Nuit parfem", "url": "https://aurelle.example.com/ambre-nuit"}]
BODY_M = ("Uvod.\n\n### Volume Noir maskara\n\nGusta i crna.\n\n### Curl Lift maskara\n\nPodiže trepavice.\n\n### Kraj\n\nKraj.")
BODY_P = "Uvod.\n\n### Ambre Nuit parfem\n\nTopao miris.\n\n### Kraj\n\nKraj."


def packshot(w=1200, h_=1200, bg=(255, 255, 255), color=(40, 20, 30)) -> bytes:
    """A catalogue photo: one product alone on a plain white background, not touching the frame."""
    im = Image.new("RGB", (w, h_), bg)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([w * 0.42, h_ * 0.22, w * 0.58, h_ * 0.82], 24, fill=color)
    d.rectangle([w * 0.46, h_ * 0.12, w * 0.54, h_ * 0.22], fill=(20, 20, 20))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=92)
    return b.getvalue()


@pytest.fixture(autouse=True)
def no_daily_limits():
    old = db.all("select id, daily_task_limit from agents")
    start = db.val("select now()")
    db.exec("update agents set daily_task_limit = 0")
    yield
    for r in old:
        db.exec("update agents set daily_task_limit = %s where id = %s", [r["daily_task_limit"], r["id"]])
    db.exec("update agent_runs set created_at = created_at - interval '2 days' where created_at >= %s", [start])
    # V12: a processed photo is reused by every later text of the same product; each test starts with an empty library
    db.exec("update photo_edits set state = 'odbaceno' where created_at >= %s", [start])


def _owner():
    return db.one("select id, role::text role, name from app_users where role = 'owner' limit 1")


@pytest.fixture
def api(owner):
    from app.security import make_token
    c = TestClient(app)
    c.headers["Authorization"] = f"Bearer {make_token(owner)}"
    return c


def _article(products, body, headline, state="awaiting_approval"):
    cat = db.val("select id from categories where slug = 'lepota'")
    a = db.one("insert into articles(kind, title, category_id, state) values ('article', %s, %s, 'writing') returning id", [headline, cat])
    aid = str(a["id"])
    db.exec("""insert into article_versions(article_id, version_no, author_kind, headline, body_md, slug, seo_title, meta_description, sources, extra)
               values (%s, 0, 'agent', %s, %s, %s, 'SEO', 'Meta', '[]', %s)""",
            [aid, headline, body, "t-" + aid[:8], Jsonb({"products": products})])
    for st in {"awaiting_approval": ("qc_review", "awaiting_approval"), "writing": ()}[state]:
        db.exec("update articles set state = %s where id = %s", [st, aid])
    return aid


def _asset(aid, alt, data, *, fmt="web_inline", origin="source_image", page="https://lumina.example.com/volume-noir", placement=""):
    path, hsh = storage.save(f"assets/{aid}/{abs(hash((alt, fmt)))}.jpg", data)
    w, h_ = Image.open(io.BytesIO(data)).size
    return str(db.val("""insert into visual_assets(article_id, format, width, height, storage_path, mime, origin, alt_text, content_hash,
                         is_primary, third_party, placement, source_page_url, credit, license)
                         values (%s,%s,%s,%s,%s,'image/jpeg',%s,%s,%s,%s,%s,%s,%s,'Foto: Lumina','Tuđa fotografija') returning id""",
                      [aid, fmt, w, h_, path, origin, alt, hsh, fmt == "web_featured", origin in ("source_image", "stock_photo"), placement,
                       page if origin == "source_image" else None]))


def _found(monkeypatch, cands, identity="tacan", rights=None):
    monkeypatch.setattr(h, "_research_enabled", lambda: True)
    monkeypatch.setattr(images, "gather_candidates", lambda *a, **k: ([], []))

    class S:
        def __init__(self, x): self.x = x
        def finish(self): return [dict(c) for c in self.x], [], []
    monkeypatch.setattr(product_sources, "search_many", lambda prods, *a, **k: [S(cands.get(p.get("name"), [])) for p in prods])
    monkeypatch.setattr(h.brand_store, "record", lambda *a, **k: {"saved": True})
    if rights is not None:
        monkeypatch.setattr(h.cover, "source_rights", lambda *a, **k: rights)
    orig = mock.GENERATORS["designer"]
    seen = {}

    def gen(ctx):
        out = orig(ctx)
        for p in out.get("picks", []) if ctx.get("pick") else []:
            p["identity"] = identity
        return out
    monkeypatch.setitem(mock.GENERATORS, "designer", gen)
    real = h.run_agent

    def spy(key, **kw):
        if kw.get("schema_override") is h.PICK_SCHEMA:
            seen["task"], seen["external"] = kw["task"], kw.get("external")
        return real(key, **kw)
    monkeypatch.setattr(h, "run_agent", spy)
    return seen


def _cand(n, name, data, page="https://lumina.example.com/volume-noir"):
    return {"kind": "image", "image_url": f"https://lumina.example.com/{n}.jpg", "page_url": page, "host": "lumina.example.com",
            "publisher": "Lumina", "alt": name, "page_title": name, "data": data, "w": 1200, "h": 1200, "preview": images.thumbnail(data)}


def _edit_all(aid, ids=None):
    """Owner 2026-12-29 (V12): she starts Nina's processing after seeing the estimate (mock provider: no credit)."""
    return h.run_photo_edits(aid, ids, confirm_eur=h.estimate_photo_edits(aid, ids)["total_eur"])


def _inline(aid):
    return db.all("""select * from visual_assets where article_id = %s and active and social_post_id is null and format = 'web_inline'
                     order by sort""", [aid])


def _real(aid):
    """Photos of a source in the text (not Cliché's own AI illustrations)."""
    return [x for x in _inline(aid) if x["origin"] in ("source_image", "stock_photo")]


def _ai_illustrations(aid):
    return [x for x in _inline(aid) if x["caption"] == inline_art.AI_CAPTION]


# ------------------------------------------------------------------------------------------------ looking at photos
def test_a_white_packshot_is_a_catalogue_look_and_a_scene_is_editorial():
    assert inline_art.look(packshot())["look"] == "katalog" and inline_art.look(packshot())["white"]
    assert inline_art.look(packshot())["cuttable"]
    assert inline_art.look(scene_jpeg(1600, 1067))["look"] == "editorial"


def test_nina_checks_quality_herself_before_the_owner_sees_a_photo():
    assert inline_art.quality(scene_jpeg(1600, 1067)) == (True, [])
    ok, why = inline_art.quality(scene_jpeg(600, 400))
    assert not ok and "premala" in why[0]
    ok, why = inline_art.quality(scene_jpeg(2400, 600))
    assert not ok and any("baner" in x for x in why)
    blurred = io.BytesIO()
    Image.open(io.BytesIO(scene_jpeg(1600, 1067))).filter(ImageFilter.GaussianBlur(12)).save(blurred, "JPEG")
    ok, why = inline_art.quality(blurred.getvalue())
    assert not ok and any("mutna" in x for x in why)
    flat = io.BytesIO()
    Image.new("RGB", (1600, 1000), (240, 230, 220)).save(flat, "JPEG")
    assert not inline_art.quality(flat.getvalue())[0], "prazna jednobojna slika nije fotografija"
    ok, why = inline_art.quality(packshot())
    assert not ok and any("kataloški" in x for x in why)


def test_art_direction_follows_the_category():
    assert inline_art.category_key("Lepota", "5 maskara za zimske večeri") == "beauty"
    assert inline_art.category_key("Lepota", "Parfemi za zimu: topli mirisi") == "parfem"
    assert inline_art.category_key("Moda", "Kaputi sezone") == "moda"
    assert inline_art.category_key("Auto", "Idealan porodični SUV") == "auto"
    assert inline_art.category_key("Beograd", "Gde na doručak vikendom") == "gastro"
    assert inline_art.category_key("Lifestyle", "Jutarnji ritual") == "lifestyle"
    assert "senke i refleksije" in inline_art.pick_rules("parfem") and "teksture" in inline_art.pick_rules("beauty")
    ai = inline_art.ai_prompt("A quiet vanity table", "beauty")
    assert "No real or named product" in ai and "natural window light" in ai


def test_the_old_neutral_background_rule_is_gone_from_the_designers_instruction(monkeypatch):
    aid = _article(MASCARAS[:1], BODY_M, "5 maskara za zimske večeri")
    seen = _found(monkeypatch, {"Volume Noir maskara": [_cand("a", "Volume Noir", packshot())]})
    h.design(aid, move_state=False)
    rule = seen["task"]["uputstvo"]
    assert "neutralnoj pozadini dobra je u tekstu" not in rule and "čist kadar proizvoda tu je dobar izbor" not in rule
    assert "NIJE dobar izbor ni za tekst" in rule and "mozaik" in rule and "teksture" in rule
    assert seen["external"][0]["izgled"] == "katalog"


# ------------------------------------------------------------------------------------------------ choosing and placing
def test_editorial_photos_come_before_catalogue_ones(monkeypatch):
    aid = _article(MASCARAS[:1], BODY_M, "5 maskara za zimske večeri")
    seen = _found(monkeypatch, {"Volume Noir maskara": [_cand("a", "Volume Noir", packshot()),
                                                        _cand("b", "Volume Noir kampanja", scene_jpeg(1600, 1067))]})
    h.design(aid, move_state=False)
    place = next(m for m in seen["task"]["mesta"] if m["slot"] == "1")
    assert place["kandidati"][:2] == ["p12", "p11"], "kampanjska fotografija se nudi prva"
    got = _inline(aid)
    assert len(got) == 1 and got[0]["source_url"] == "https://lumina.example.com/b.jpg" and got[0]["composition"] is None


def test_a_mascara_packshot_is_stylized_when_editing_is_allowed_and_checked_at_approval(monkeypatch):
    aid = _article(MASCARAS[:1], BODY_M, "5 maskara za zimske večeri")
    _found(monkeypatch, {"Volume Noir maskara": [_cand("a", "Volume Noir", packshot())]})
    h.design(aid, move_state=False)
    assert not _inline(aid), "V12: kataloška fotografija ne ulazi u tekst dok je Nina ne obradi"
    _edit_all(aid)
    got = _inline(aid)
    assert len(got) == 1
    x = got[0]
    assert (x["width"], x["height"]) == (1536, 1024) and x["third_party"] and x["source_url"] == "https://lumina.example.com/a.jpg"
    comp = x["composition"]
    assert comp["kind"] == "u_tekstu" and comp["method"] == "openai_images_edits" and comp["checks"]["product_pixels_unchanged"]
    assert "pikseli originala" in comp["processing_note"]
    assert inline_art.look(storage.read(x["storage_path"]))["look"] == "editorial", "stilizovana fotografija nema kataloški izgled"
    need = [n for n in publishing.photos_needing_rights(aid) if n["id"] == str(x["id"])]
    assert need and "stilizovana fotografija u tekstu" in need[0]["label"], "dozvolu za obradu potvrđuje vlasnica"



def test_a_packshot_that_cannot_be_cut_cleanly_is_not_placed_but_kept_as_a_suggestion(monkeypatch):
    aid = _article(MASCARAS[:1], BODY_M, "5 maskara za zimske večeri")
    im = Image.open(io.BytesIO(packshot())).crop((0, 300, 1200, 900))   # the product now touches the frame
    b = io.BytesIO()
    im.resize((1500, 750)).save(b, "JPEG")
    _found(monkeypatch, {"Volume Noir maskara": [_cand("a", "Volume Noir", b.getvalue())]})
    h.design(aid, move_state=False)
    assert not _real(aid), "kataloška fotografija se ne stavlja u tekst"
    assert not _ai_illustrations(aid), "V12: AI ilustracija nije zamena za proizvod"
    assert [c["image_url"] for c in photo_review.listed(aid)] == ["https://lumina.example.com/a.jpg"]
    assert not db.val("select count(*) from photo_edits where article_id = %s", [aid]), "bez maske nema obrade ni troška"
    note = db.val("select meta->>'visual_note' from articles where id = %s", [aid]) or ""
    assert "editorial obrada nije moguća" in note


def test_a_source_that_limits_editing_is_never_offered_for_the_text(monkeypatch):
    aid = _article(MASCARAS[:1], BODY_M, "5 maskara za zimske večeri")
    _found(monkeypatch, {"Volume Noir maskara": [_cand("a", "Volume Noir", packshot())]},
           rights={"state": "nepotvrdjeno", "label": "", "source_id": "1", "source_state": "potvrdjeno",
                   "source_label": "izvor ima zabeležena prava", "edit_restrictions": "bez izmena fotografija"})
    h.design(aid, move_state=False)
    assert not _real(aid)
    assert [c["rights_state"] for c in photo_review.listed(aid)] == ["zabranjeno"]


def test_a_perfume_packshot_gets_a_warm_studio_still_life(monkeypatch):
    aid = _article(PERFUMES, BODY_P, "Parfemi za zimu: topli mirisi")
    _found(monkeypatch, {"Ambre Nuit parfem": [_cand("a", "Ambre Nuit", packshot(color=(90, 40, 15)),
                                                     page="https://aurelle.example.com/ambre-nuit")]})
    h.design(aid, move_state=False)
    e = db.one("select * from photo_edits where article_id = %s", [aid])
    assert e["family"] == "parfem" and any(w in e["prompt"] for w in ("travertine", "walnut", "marble", "satin"))
    _edit_all(aid)
    x = _inline(aid)[0]
    assert x["composition"]["kind"] == "u_tekstu" and x["composition"]["family"] == "parfem"


def test_cliche_ai_visual_in_the_text_needs_no_third_party_permission():
    aid = _article([], "Uvod.\n\n### Jutro\n\nTekst.", "Lagan jutarnji ritual")
    h.design(aid, move_state=False)
    ai = [x for x in _inline(aid) if x["origin"] in ("ai_generated", "placeholder")]
    assert ai and not any(x["third_party"] for x in ai)
    assert not {str(x["id"]) for x in ai} & {n["id"] for n in publishing.photos_needing_rights(aid)}


# ------------------------------------------------------------------------------------------------ targeted revision
def _package(aid):
    cover = _asset(aid, "Naslovna", scene_jpeg(1800, 1200, (90, 40, 50)), fmt="web_featured", origin="ai_generated")
    cat = _asset(aid, "Lumina Volume Noir maskara", packshot(), placement="Volume Noir maskara")
    good = _asset(aid, "Lumina Curl Lift maskara", scene_jpeg(1600, 1067, (120, 60, 70)), placement="Curl Lift maskara",
                  page="https://lumina.example.com/curl-lift")
    post = db.one("""insert into social_posts(article_id, channel, caption, hashtags, state) values (%s, 'instagram_feed', 'Odobren copy', '{}',
                     'awaiting_approval') returning id""", [aid])
    return cover, cat, good, str(post["id"])


def test_only_the_photos_in_the_text_scope_keeps_cover_text_and_social(monkeypatch):
    aid = _article(MASCARAS, BODY_M, "5 maskara za zimske večeri")
    cover, cat, good, post = _package(aid)
    version = db.val("select current_version_id from articles where id = %s", [aid])
    est = revision.estimate(aid)
    assert "inline" in [x["scope"] for x in est["scopes"]]
    revision.request(aid, _owner(), "", "inline")
    assert db.val("select state::text from articles where id = %s", [aid]) == "visuals"
    found = photo_review.audit(*(lambda a: (a, db.one("select * from article_versions where id = %s", [a["current_version_id"]])))(
        db.one("select * from articles where id = %s", [aid])), asked=True, inline_only=True)
    assert found["cover_why"] == "", "naslovna se ne preispituje"
    assert [f["asset"]["id"] for f in found["flagged"] if f["catalogue"]] == [db.val("select id from visual_assets where id = %s", [cat])]
    _found(monkeypatch, {})   # nothing new found: the catalogue photo itself is stylized
    monkeypatch.setattr(h, "_ai_image", lambda *a, **k: pytest.fail("AI se ne poziva za ciljanu reviziju fotografija u tekstu"))
    h.design(aid)
    assert cat in {str(x["id"]) for x in _inline(aid)}, "ostaje dok je obrada ne zameni"
    _edit_all(aid)
    active = {str(r["id"]) for r in db.all("select id from visual_assets where article_id = %s and active and social_post_id is null", [aid])}
    assert cover in active and good in active and cat not in active
    new = [x for x in _inline(aid) if str(x["id"]) not in (good,)]
    assert len(new) == 1 and new[0]["composition"]["kind"] == "u_tekstu" and new[0]["placement"] == "Volume Noir maskara"
    assert db.val("select current_version_id from articles where id = %s", [aid]) == version, "tekst ostaje"
    assert db.val("select caption from social_posts where id = %s", [post]) == "Odobren copy"
    assert db.val("select state::text from articles where id = %s", [aid]) == "social_prep"
    from app.services import pipeline
    social_for = []
    monkeypatch.setattr(h, "_ai_image", lambda *a, **k: (None, None))   # other texts of the test database may be in production
    monkeypatch.setattr(h, "prepare_social", lambda aid_, **k: social_for.append(aid_) or {})
    monkeypatch.setattr(h, "design", lambda *a, **k: {})
    monkeypatch.setattr(h, "review", lambda *a, **k: {})
    db.exec("update articles set updated_at = now() - interval '10 years' where id = %s", [aid])   # first in the queue
    pipeline._advance(50, None)
    assert aid not in social_for, "objave za mreže se ne prave ponovo"
    assert db.val("select state::text from articles where id = %s", [aid]) == "awaiting_approval"
    assert "naslovna, tekst i objave" in (db.val("select meta->>'social_note' from articles where id = %s", [aid]) or "")
    assert db.val("select meta->'revision'->>'status' from articles where id = %s", [aid]) == "done"


_REFUSED = {"state": "nepotvrdjeno", "label": "", "source_id": "1", "source_state": "odbijeno",
            "source_label": "izvor je odbijen", "edit_restrictions": ""}


def test_a_catalogue_photo_that_cannot_be_processed_is_unresolved_and_gets_no_ai_illustration(monkeypatch):
    aid = _article(MASCARAS, BODY_M, "5 maskara za zimske večeri")
    cover, cat, good, _ = _package(aid)
    revision.request(aid, _owner(), "", "inline")
    _found(monkeypatch, {}, rights=_REFUSED)
    monkeypatch.setattr(h, "_ai_image", lambda *a, **k: pytest.fail("V12: nema AI ilustracije umesto proizvoda"))
    h.design(aid)
    assert not _ai_illustrations(aid) and not db.val("select count(*) from photo_edits where article_id = %s", [aid])
    note = db.val("select meta->>'visual_note' from articles where id = %s", [aid]) or ""
    assert "NEREŠENO" in note and "izvor je odbijen" in note
    qc = db.val("select meta->'visual_qc' from articles where id = %s", [aid])
    assert qc["unresolved"] and "sve rešeno" not in qc["summary"]


def test_without_any_option_the_catalogue_place_is_reported_unresolved(monkeypatch):
    aid = _article(MASCARAS, BODY_M, "5 maskara za zimske večeri")
    cover, cat, good, _ = _package(aid)
    revision.request(aid, _owner(), "", "inline")
    _found(monkeypatch, {}, rights=_REFUSED)
    monkeypatch.setattr(h, "_ai_ok", lambda level: False)
    h.design(aid)
    note = db.val("select meta->>'visual_note' from articles where id = %s", [aid]) or ""
    assert "NEREŠENO" in note and "ništa nerešeno" not in note
    qc = db.val("select meta->'visual_qc' from articles where id = %s", [aid])
    assert any("kataloški" in u["why"] for u in qc["unresolved"]), "neizmenjena kataloška fotografija nije uspešna revizija"


def test_a_horoscope_has_no_inline_only_revision():
    a = db.one("insert into articles(kind, title, state) values ('horoscope', 'H', 'writing') returning id")
    with pytest.raises(publishing.ApprovalError):
        revision.request(str(a["id"]), _owner(), "", "inline")


# ------------------------------------------------------------------------------------------------ Instagram library
def _meta_live(monkeypatch):
    monkeypatch.setattr(brand_media, "_meta", lambda: ("v24.0", "17841", "token"))


def _account(website, posts):
    return {"username": "lumina", "name": "Lumina", "website": website, "media": {"data": posts}}


POSTS = [{"id": "1", "caption": "Nova Lumina Volume Noir maskara za dramatične trepavice", "media_type": "VIDEO",
          "media_product_type": "REELS", "media_url": "https://cdn.example.com/reel.mp4",
          "permalink": "https://www.instagram.com/reel/AAA111/", "timestamp": "2026-12-20T10:00:00+0000"},
         {"id": "2", "caption": "Praznična atmosfera u našem butiku", "media_type": "IMAGE",
          "permalink": "https://www.instagram.com/p/BBB222/", "timestamp": "2026-12-19T10:00:00+0000"},
         {"id": "3", "caption": "Lumina Volume Noir maskara izbliza", "media_type": "IMAGE", "media_url": "https://cdn.example.com/p.jpg",
          "permalink": "https://www.instagram.com/p/CCC333/", "timestamp": "2026-12-18T10:00:00+0000"}]


def test_official_posts_of_the_exact_product_are_kept_once(monkeypatch):
    _meta_live(monkeypatch)
    calls = []

    def call(handle):
        calls.append(handle)
        return _account("https://www.lumina.example.com/", POSTS)
    aid = _article(MASCARAS[:1], BODY_M, "5 maskara za zimske večeri")
    r = brand_media.discover_for_article(aid, MASCARAS[:1], call=call)
    assert r["found"] == 2 and calls == ["lumina"]
    rows = brand_media.listed(article_id=aid)
    assert {x["permalink"] for x in rows} == {POSTS[0]["permalink"], POSTS[2]["permalink"]}, "objava bez proizvoda se ne čuva"
    reel = next(x for x in rows if x["media_kind"] == "reel")
    assert reel["official"] and reel["rights_status"] == "nepoznato" and reel["file_available"] and reel["storage_path"] is None
    assert reel["product"] == "Lumina Volume Noir maskara" and reel["account"] == "lumina" and reel["brand_name"] == "Lumina"
    # a second text about the same brand: no new search, no duplicate
    aid2 = _article(MASCARAS[:1], BODY_M, "Maskare za praznike")
    r2 = brand_media.discover_for_article(aid2, MASCARAS[:1], call=call)
    assert calls == ["lumina"] and r2["skipped"] == 1
    assert db.val("select count(*) from brand_media") == 2


def test_an_account_that_is_not_the_brands_own_is_not_used(monkeypatch):
    _meta_live(monkeypatch)
    aid = _article(MASCARAS[:1], BODY_M, "5 maskara za zimske večeri")
    r = brand_media.discover_for_article(aid, MASCARAS[:1], call=lambda h_: _account("https://fan-shop.example.org", POSTS))
    assert r["found"] == 0 and not brand_media.listed(article_id=aid)
    assert db.val("select official from brand_media_searches where account = 'lumina'") is False


def test_without_a_live_meta_connection_nothing_is_searched_or_simulated(monkeypatch):
    monkeypatch.setattr(brand_media, "_meta", lambda: (_ for _ in ()).throw(brand_media.NotConnected("Meta veza nije u režimu Uživo")))
    r = brand_media.discover_for_article(None, MASCARAS[:1])
    assert r["found"] == 0 and "Uživo" in r["notes"][0] and not db.val("select count(*) from brand_media_searches")


def test_a_video_is_saved_only_after_her_permission(api, monkeypatch):
    _meta_live(monkeypatch)
    call = lambda h_: _account("https://lumina.example.com", POSTS)  # noqa: E731
    aid = _article(MASCARAS[:1], BODY_M, "5 maskara za zimske večeri")
    brand_media.discover_for_article(aid, MASCARAS[:1], call=call)
    reel = next(x for x in brand_media.listed(article_id=aid) if x["media_kind"] == "reel")
    monkeypatch.setattr(brand_media, "discover_account", call)
    monkeypatch.setattr(brand_media, "_fetch", lambda url: b"\x00\x00\x00\x18ftypmp42fake-video")
    r = api.post(f"/api/media-library/{reel['id']}/rights", json={"status": "dozvoljeno"})
    assert r.status_code == 400 and "odakle je dozvola" in r.json()["detail"]
    r = api.post(f"/api/media-library/{reel['id']}/rights", json={"status": "dozvoljeno", "note": "mejl brenda 27.12."})
    assert r.status_code == 200 and r.json()["item"]["video_url"] and r.json()["item"]["rights_status"] == "dozvoljeno"
    path = db.val("select storage_path from brand_media where id = %s", [reel["id"]])
    assert storage.read(path).startswith(b"\x00\x00\x00\x18ftyp")
    shown = api.get(f"/api/articles/{aid}").json()["instagram_media"]
    assert shown and all("storage_path" not in x for x in shown)
    r = api.post(f"/api/media-library/{reel['id']}/rights", json={"status": "odbijeno", "note": "brend povukao"})
    assert r.status_code == 200 and not r.json()["item"]["video_url"] and not storage.resolve(path)


def test_a_reel_without_a_file_from_instagram_stays_a_link(monkeypatch):
    _meta_live(monkeypatch)
    posts = [{**POSTS[0], "media_url": None}]
    call = lambda h_: _account("https://lumina.example.com", posts)  # noqa: E731
    brand_media.discover_for_article(None, MASCARAS[:1], call=call)
    row = db.one("select * from brand_media")
    assert row["file_available"] is False
    out = brand_media.set_rights(str(row["id"]), "dozvoljeno", "ugovor sa brendom", _owner(), call=call,
                                 fetch=lambda u: pytest.fail("nema adrese datoteke"))
    assert out["storage_path"] is None and "ostaje link" in out["save_error"]


def test_an_empty_product_place_gets_the_official_post_embedded(monkeypatch):
    _meta_live(monkeypatch)
    aid = _article(MASCARAS[:1], BODY_M, "5 maskara za zimske večeri")
    brand_media.discover_for_article(aid, MASCARAS[:1], call=lambda h_: _account("https://lumina.example.com", POSTS))
    _found(monkeypatch, {})
    monkeypatch.setattr(brand_media, "discover_account", lambda h_: pytest.fail("nalog je već pretražen"))
    h.design(aid, move_state=False)
    emb = db.all("select * from visual_assets where article_id = %s and active and format = 'web_embed'", [aid])
    assert len(emb) == 1 and emb[0]["source_url"] in (POSTS[0]["permalink"], POSTS[2]["permalink"])
    assert emb[0]["origin"] == "instagram_embed" and emb[0]["placement"] == "Volume Noir maskara"


# ------------------------------------------------------------------------------------------------ review of 2e3d239
@pytest.mark.parametrize("cat,title,want", [
    ("Lepota", "5 seruma za suvu kožu", "beauty"), ("Lepota", "Suva koža zimi: šta pomaže", "beauty"),
    ("Lepota", "Automatski ajlajner koji traje", "beauty"), ("Kultura", "Autor koji osvaja scenu", "lifestyle"),
    ("Lifestyle", "Autentični ukusi Beograda", "lifestyle"), ("Putovanja", "Autobusom kroz Srbiju", "putovanja"),
    ("Lifestyle", "Suveniri iz Pariza", "lifestyle"), ("Hrana", "Kafa čiji miris budi", "gastro"),
    ("Lepota", "5 mirisa za zimske večeri", "parfem"), ("Lepota", "5 parfema za zimu", "parfem"),
    ("Lifestyle", "Novi SUV za porodicu", "auto"), ("Auto", "5 porodičnih automobila", "auto"),
    ("Moda", "Stil koji prkosi zimi", "moda")])
def test_whole_words_decide_the_art_direction_and_lepota_wins(cat, title, want):
    assert inline_art.category_key(cat, title) == want


def _person(bg=(225, 225, 228)) -> bytes:
    im = Image.new("RGB", (1200, 1500), bg)
    d = ImageDraw.Draw(im)
    d.ellipse([530, 130, 670, 300], fill=(205, 160, 135))
    d.polygon([(450, 320), (750, 320), (820, 800), (700, 1350), (500, 1350), (380, 800)], fill=(60, 70, 110))
    for k in range(20):
        d.line([(450 + k * 15, 330), (400 + k * 20, 1300)], fill=(80, 95, 140), width=3)
    b = io.BytesIO()
    im.save(b, "JPEG", quality=93)
    return b.getvalue()


def test_a_person_or_campaign_studio_shot_is_never_cut_or_refused():
    d = _person()
    assert inline_art.look(d)["look"] == "katalog"   # a plain backdrop...
    r = inline_art.prepare_inline(d, {"person": True}, "Kaput", theme="Moda kaputi", key="x", art="moda")
    assert r["ok"] and r["data"] == d and r["composition"] is None, "Nina je videla osobu: kadar ostaje kakav jeste"
    r = inline_art.prepare_inline(d, {"page_title": "Nova kampanja Lumina"}, "Volume Noir", theme="maskare", key="x", art="beauty")
    assert r["ok"] and r["composition"] is None, "kampanjski kadar nije katalog"


def test_an_object_alone_is_a_packshot_also_in_fashion_and_model_proves_no_person(monkeypatch):
    assert inline_art.prepare_inline(packshot(), {}, "City torba", key="x", art="moda", edits=True)["pending"]
    assert inline_art.prepare_inline(packshot(), {"page_title": "Lumina sat, model 2026"}, "Lumina sat",
                                     art="lifestyle", edits=True)["pending"], "reč model nije dokaz osobe"
    prods = [{"brand": "Lumina", "name": "City torba", "url": "https://lumina.example.com/city"}]
    aid = _article(prods, "Uvod.\n\n### City torba\n\nLepa.\n\n### Kraj\n\nKraj.", "5 torbi za zimu")
    db.exec("update articles set category_id = (select id from categories where slug = 'moda') where id = %s", [aid])
    _found(monkeypatch, {"City torba": [_cand("a", "City torba", packshot())]})
    h.design(aid, move_state=False)
    assert db.one("select family from photo_edits where article_id = %s", [aid])["family"] == "fashion"
    _edit_all(aid)
    placed = _inline(aid)
    assert placed and all((x["composition"] or {}).get("kind") == "u_tekstu" for x in placed), "torba na beloj se obrađuje"


def test_nina_marks_a_person_in_the_pick_and_the_shot_stays_as_it_is(monkeypatch):
    aid = _article(MASCARAS[:1], BODY_M, "5 maskara za zimske večeri")
    _found(monkeypatch, {"Volume Noir maskara": [_cand("a", "Volume Noir", _person())]})
    orig = mock.GENERATORS["designer"]

    def gen(ctx):
        out = orig(ctx)
        for p in out.get("picks", []) if ctx.get("pick") else []:
            p["person"] = True
        return out
    monkeypatch.setitem(mock.GENERATORS, "designer", gen)
    h.design(aid, move_state=False)
    x = _inline(aid)[0]
    assert x["composition"] is None and (x["render_report"] or {}).get("person")
    assert not photo_review.catalogue(x, "beauty"), "revizija ne označava kadar osobe kao katalog"


def test_inline_revision_handles_every_catalogue_photo(monkeypatch):
    # a second photo of a product that already has a good one
    aid = _article(MASCARAS[:1], BODY_M, "5 maskara za zimske večeri")
    _asset(aid, "Naslovna", scene_jpeg(1800, 1200, (90, 40, 50)), fmt="web_featured", origin="ai_generated")
    _asset(aid, "Lumina Volume Noir maskara", scene_jpeg(1600, 1067, (120, 60, 70)), placement="Volume Noir maskara")
    _asset(aid, "Lumina Volume Noir maskara detalj", packshot(color=(90, 10, 10)), placement="Kraj")
    revision.request(aid, _owner(), "", "inline")
    _found(monkeypatch, {})
    h.design(aid)
    _edit_all(aid)
    now = {x["alt_text"]: x for x in _inline(aid)}
    assert now["Lumina Volume Noir maskara"]["composition"] is None
    assert (now["Lumina Volume Noir maskara detalj"]["composition"] or {}).get("kind") == "u_tekstu"
    assert not any(photo_review.catalogue(x) for x in now.values())


def test_inline_revision_handles_a_catalogue_photo_outside_the_plan(monkeypatch):
    aid = _article([], "Uvod.\n\n### Jutro\n\nTekst.\n\n### Vece\n\nTekst.", "Lagan jutarnji ritual")
    _asset(aid, "Naslovna", scene_jpeg(1800, 1200, (90, 40, 50)), fmt="web_featured", origin="ai_generated")
    _asset(aid, "Lampa", packshot(), placement="Jutro")
    _asset(aid, "Scena", scene_jpeg(1600, 1067), placement="Vece")
    revision.request(aid, _owner(), "", "inline")
    _found(monkeypatch, {})
    monkeypatch.setattr(h, "_ai_image", lambda *a, **k: pytest.fail("bez AI slike"))
    h.design(aid)
    _edit_all(aid)
    assert not any(photo_review.catalogue(x) for x in _inline(aid))
    assert "Lampa" in db.val("select meta->>'visual_note' from articles where id = %s", [aid])


def test_when_the_chosen_photo_fails_the_next_one_from_the_same_page_is_used(monkeypatch):
    aid = _article(MASCARAS[:1], BODY_M, "5 maskara za zimske večeri")
    good = _cand("b", "velika", scene_jpeg(1600, 1067))
    good["match"] = {"level": "tacno", "reason": "opis navodi Volume Noir"}
    _found(monkeypatch, {"Volume Noir maskara": [_cand("a", "mala", scene_jpeg(820, 540)), good]})
    h.design(aid, move_state=False)
    assert [x["source_url"] for x in _real(aid)] == ["https://lumina.example.com/b.jpg"]
    assert "je stavljena sledeća iz izvora" in db.val("select meta->>'visual_note' from articles where id = %s", [aid])


@pytest.mark.parametrize("level", ["nepoznato", "delimicno", None])
def test_a_photo_not_proven_to_be_the_product_never_stands_in(monkeypatch, level):
    aid = _article(MASCARAS[:1], BODY_M, "5 maskara za zimske večeri")
    other = _cand("b", "Drugi proizvod: Glow ruž", scene_jpeg(1600, 1067))
    if level:
        other["match"] = {"level": level, "reason": "x"}
    _found(monkeypatch, {"Volume Noir maskara": [_cand("a", "mala", scene_jpeg(820, 540)), other]})
    h.design(aid, move_state=False)
    assert not _real(aid), "nepotvrđena fotografija ne ulazi"
    assert "premala" in db.val("select meta->>'visual_note' from articles where id = %s", [aid])


def test_only_the_token_error_stops_the_instagram_search():
    assert brand_media._auth_error("Instagram 400 (code 190): Error validating access token: Session has expired")
    assert not brand_media._auth_error("Instagram 400 (code 100): Unsupported get request. Object with ID 'x' does not exist, "
                                       "cannot be loaded due to missing permissions, or does not support this operation")
    assert not brand_media._auth_error("Instagram 400 (code 4): (#4) Application request limit reached")


def test_a_stylized_photo_is_offered_to_a_new_text_from_its_original(monkeypatch):
    aid = _article(MASCARAS[:1], BODY_M, "5 maskara za zimske večeri")
    _found(monkeypatch, {"Volume Noir maskara": [_cand("a", "Volume Noir", packshot())]})
    h.design(aid, move_state=False)
    _edit_all(aid)
    st = _inline(aid)[0]
    assert (st["composition"] or {}).get("kind") == "u_tekstu"
    db.exec("alter table articles disable trigger articles_state_guard_t")
    db.exec("update articles set state = 'published' where id = %s", [aid])
    db.exec("alter table articles enable trigger articles_state_guard_t")
    got = photo_review.library(MASCARAS[0], str(_article(MASCARAS[:1], BODY_M, "Maskare za praznike")))
    db.exec("update visual_assets set active = false where article_id = %s", [aid])   # the tests after this one start clean
    assert got and got[0]["data"] == storage.read(st["composition"]["source_path"])


def test_instagram_second_product_new_text_and_expired_token(monkeypatch):
    _meta_live(monkeypatch)
    calls = []
    posts = POSTS + [{"id": "9", "caption": "Lumina Curl Lift maskara podiže trepavice", "media_type": "IMAGE",
                      "permalink": "https://www.instagram.com/p/DDD/", "timestamp": "2026-12-18T10:00:00+0000"}]

    def call(x):
        calls.append(x)
        return _account("https://lumina.example.com", posts)
    a1, a2, a3 = (_article(p, BODY_M, t) for p, t in ((MASCARAS[:1], "A"), (MASCARAS[1:], "B"), (MASCARAS[:1], "C")))
    brand_media.discover_for_article(a1, MASCARAS[:1], call=call)
    assert brand_media.discover_for_article(a2, MASCARAS[1:], call=call)["found"] == 1, "drugi proizvod istog brenda"
    assert len(brand_media.for_product(MASCARAS[1])) == 1 and len(brand_media.listed(article_id=a2)) == 1
    brand_media.discover_for_article(a3, MASCARAS[:1], call=call)
    assert len(brand_media.listed(article_id=a3)) == 2, "novi tekst o istom proizvodu dobija vezu"
    assert calls == ["lumina"], "nalog se ne pretražuje ponovo"
    db.exec("delete from brand_media")
    db.exec("delete from brand_media_searches")

    def bad(x):
        raise RuntimeError("Instagram 400: Error validating access token: Session has expired")
    r = brand_media.discover_for_article(a1, MASCARAS[:1], call=bad)
    assert r["found"] == 0 and "token" in r["notes"][0] and not db.val("select count(*) from brand_media_searches")
    assert brand_media.discover_for_article(a1, MASCARAS[:1], call=call)["found"] == 2, "posle obnove tokena radi odmah"


def test_a_permission_withdrawn_during_the_download_leaves_no_file(monkeypatch):
    _meta_live(monkeypatch)
    call = lambda x: _account("https://lumina.example.com", POSTS)  # noqa: E731
    brand_media.discover_for_article(None, MASCARAS[:1], call=call)
    i = str(db.val("select id from brand_media where media_kind = 'reel'"))

    def fetch(u):
        brand_media.set_rights(i, "odbijeno", "brend povukao", _owner())
        return b"x" * 20
    r = brand_media.set_rights(i, "dozvoljeno", "mejl brenda", _owner(), call=call, fetch=fetch)
    assert r["rights_status"] == "odbijeno" and r["storage_path"] is None
    assert not storage.resolve(f"media-library/{i}.mp4")
