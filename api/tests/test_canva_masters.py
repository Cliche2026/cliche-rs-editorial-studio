"""Owner 2026-12-24: Nina uses the owner's CLICHÉ masters in Canva (a new copy per post, the master untouched), the
portal cover is the clean photo alone, the owner's upload says whose the photo is, single visuals can be made again,
and Canva use is recorded and limited. Every Canva call is a mock: nothing leaves this machine, no paid AI call."""
import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from psycopg.types.json import Jsonb

from app import db
from app.agents import handlers as h
from app.main import app
from app.services import canva_masters, master_look, publishing, storage, video_check

c = TestClient(app)


def _img(w, h_, color=(90, 110, 130), fmt="JPEG") -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (w, h_), color).save(b, fmt)
    return b.getvalue()


def _busy(w=1080, h_=1350) -> bytes:
    """A bright, busy photo (stripes): white text would not read on it."""
    small = Image.new("RGB", (w // 12, h_ // 12), (245, 240, 230))
    px = small.load()
    for y in range(small.height):
        for x in range(small.width):
            if (x + y) % 2:
                px[x, y] = (30, 30, 30)
    im = small.resize((w, h_), Image.NEAREST)
    b = io.BytesIO()
    im.save(b, "JPEG")
    return b.getvalue()


def _owner():
    from app.security import hash_password
    u = db.one("""insert into app_users(email, name, password_hash, role) values ('owner-masters@test.rs', 'V', %s, 'owner')
                  on conflict (email) do update set name = 'V' returning *""", [hash_password("Lozinka-123")])
    r = c.post("/api/auth/login", json={"email": u["email"], "password": "Lozinka-123"})
    return {"Authorization": f"Bearer {r.json()['token']}"}


_made: list[str] = []


@pytest.fixture(autouse=True)
def _keep_daily_limits():
    """Mock agent runs made here must not use up today's limits of the tests that follow."""
    start = db.val("select now()")
    yield
    db.exec("update agent_runs set created_at = created_at - interval '1 day' where created_at >= %s", [start])


@pytest.fixture(autouse=True)
def _out_of_the_pipeline():
    """These articles must not be picked up by the pipeline or the newsroom meeting in later tests."""
    yield
    for aid in _made:
        db.exec("update articles set state = 'rejected' where id = %s and state in ('social_prep', 'awaiting_approval')", [aid])
    _made.clear()


def _article(state="social_prep", title="Zimski kaputi") -> str:
    cat = db.val("select id from categories where slug = 'moda'")
    a = db.one("insert into articles(kind, title, category_id, state) values ('article', %s, %s, %s) returning id",
               [title, cat, state])
    v = db.one("""insert into article_versions(article_id, version_no, author_kind, headline, intro, body_md, slug, seo_title,
                  meta_description) values (%s, 0, 'agent', %s, 'Uvod o kaputima.', 'Tekst.', %s, 'SEO', 'Meta') returning id""",
               [a["id"], title, "kaputi-" + str(a["id"])[:8]])
    db.exec("update articles set current_version_id = %s where id = %s", [v["id"], a["id"]])
    _made.append(str(a["id"]))
    return str(a["id"])


@pytest.fixture
def canva(monkeypatch):
    """Canva 'live', every master fill recorded; Telegram etc. stay as they are."""
    sent = []
    real = h.is_live
    monkeypatch.setattr(h, "is_live", lambda k: True if k == "canva" else real(k))

    def fill(design_id, texts, media, title, *, export="png", width=None, height=None, agent="", **k):
        sent.append({"design": design_id, "texts": texts, "media": media, "export": export})
        m = next(m for m in canva_masters.MASTERS.values() if m["design_id"] == design_id)
        return [_img(*m["size"], color=(200, 30, 30), fmt="PNG") for _ in range(m["pages"])], f"DCOPY{len(sent):06d}"
    monkeypatch.setattr(h.canva_ad, "fill_master", fill)
    db.exec("delete from cost_events where provider = 'canva'")
    yield sent
    db.exec("delete from cost_events where provider = 'canva'")
    db.exec("delete from settings where key in ('canva_limits', 'canva_masters')")


# ------------------------------------------------------------------ central configuration
def test_fields_follow_each_master_and_ids_change_only_in_settings():
    assert canva_masters.fields("ig_post", {"title": "Naslov", "category": "Moda", "body": "x"}) == {"TITLE": "Naslov", "KICKER": "MODA"}
    car = canva_masters.fields("ig_carousel", {"title": "A", "category": "Lepota", "body_title": "B", "body": "C", "title2": "D"})
    assert car == {"TITLE": "A", "KICKER": "LEPOTA", "BODY_TITLE": "B", "BODY": "C", "TITLE2": "D"}
    assert len(canva_masters.fields("ig_carousel", {"body": "reč " * 200})["BODY"]) <= 300
    assert canva_masters.master_for("horoscope_ig") is None          # horoscope cards stay on the Studio's text cards
    db.set_setting("canva_masters", {"ig_post": "DAHnewmast1", "ig_story": "nije-id", "web_featured": "DAHxxxxxxxx"})
    try:
        assert canva_masters.master_for("ig_post")["design_id"] == "DAHnewmast1"
        assert canva_masters.master_for("ig_story")["design_id"] == "DAHerPmFms8"   # invalid ID ignored
        assert canva_masters.master_for("web_featured") is None                      # no master for the portal cover
    finally:
        db.exec("delete from settings where key = 'canva_masters'")


def test_reels_and_tiktok_text_stays_outside_the_apps_controls():
    for key in ("reels_video", "tiktok_video", "ig_reel_cover", "tiktok_cover"):
        m = canva_masters.master_for(key)
        assert canva_masters.text_in_safe_zone(m), key
    bad = {**canva_masters.master_for("reels_video"), "text_zone": (0.80, 0.95)}
    assert not canva_masters.text_in_safe_zone(bad)


def test_gradient_only_where_the_text_would_not_read():
    calm, rep = master_look.prepare_photo(_img(1200, 1500, (40, 45, 50)), "ig_post")
    assert rep["scrim"] == 0 and Image.open(io.BytesIO(calm)).size == (1080, 1350)
    _, rep = master_look.prepare_photo(_busy(), "ig_post")
    assert rep["scrim"] > 0 and rep["after"]["mean"] < rep["mean"]
    top = Image.open(io.BytesIO(master_look.prepare_photo(_busy(), "ig_post")[0])).convert("L").crop((0, 0, 1080, 300))
    orig = Image.open(io.BytesIO(_busy())).convert("L").crop((0, 0, 1080, 300))
    assert abs(sum(top.getdata()) / 324000 - sum(orig.getdata()) / 324000) < 8   # the photo itself stays untouched above


def test_local_carousel_has_photo_burgundy_text_and_second_photo():
    pages = master_look.render_local("ig_carousel", {"TITLE": "A", "KICKER": "MODA", "BODY_TITLE": "B", "BODY": "C", "TITLE2": "D"},
                                     {"IMAGE": _img(1080, 1350, (20, 120, 20)), "IMAGE2": _img(1080, 1350, (20, 20, 160))})
    assert len(pages) == 3
    ims = [Image.open(io.BytesIO(p)).convert("RGB") for p in pages]
    assert all(im.size == (1080, 1350) for im in ims)
    assert ims[0].getpixel((20, 400))[1] > 100 and ims[2].getpixel((20, 400))[2] > 120
    assert ims[1].getpixel((20, 400)) == (0x4A, 0x29, 0x2D)                          # bordo #4A292D


# ------------------------------------------------------------------ portal cover and the owner's upload
def test_upload_gives_a_clean_full_bleed_cover_without_panel():
    hdr, aid = _owner(), _article("awaiting_approval")
    up = c.post(f"/api/articles/{aid}/assets", headers=hdr, files={"file": ("x.jpg", _img(2400, 1600, (30, 90, 160)), "image/jpeg")})
    assert up.status_code == 200, up.text
    a = db.one("select * from visual_assets where article_id = %s and active and format = 'web_featured'", [aid])
    im = Image.open(io.BytesIO(storage.read(a["storage_path"]))).convert("RGB")
    assert im.size == (1600, 900) and a["mime"] == "image/jpeg" and not a["third_party"]
    for x in (10, 800, 1590):        # the photo reaches every edge: no beige panel, no title card
        r, g, b = im.getpixel((x, 450))
        assert b > 140 and r < 60, (x, im.getpixel((x, 450)))
    assert storage.resolve(f"assets/{aid}/photo.png")       # her own photo may go on the social cards
    small = c.post(f"/api/articles/{aid}/assets", headers=hdr, files={"file": ("s.jpg", _img(1400, 900), "image/jpeg")})
    assert small.status_code == 400 and "premala" in small.json()["detail"]   # never upscaled
    assert db.val("select count(*) from visual_assets where article_id = %s and active and format = 'web_featured'", [aid]) == 1


def test_someone_elses_photo_needs_source_rights_and_never_reaches_social():
    hdr, aid = _owner(), _article("awaiting_approval")
    storage.save(f"assets/{aid}/photo.png", _img(1200, 1500, fmt="PNG"))   # an older own photo
    f = {"file": ("x.jpg", _img(1920, 1080), "image/jpeg")}
    assert c.post(f"/api/articles/{aid}/assets?ownership=third_party", headers=hdr, files=f).status_code == 400
    up = c.post(f"/api/articles/{aid}/assets?ownership=third_party&source_page=https://brend.test/press/1",
                headers=hdr, files={"file": ("x.jpg", _img(1920, 1080), "image/jpeg")})
    assert up.status_code == 200, up.text
    need = publishing.photos_needing_rights(aid)
    assert len(need) == 1 and need[0]["source_page_url"] == "https://brend.test/press/1" and "brend.test" in need[0]["label"]
    assert storage.resolve(f"assets/{aid}/photo.png") is None


def test_photo_uploaded_before_the_choice_is_not_reposted(canva):
    aid = _article()
    storage.save(f"assets/{aid}/photo.png", _img(1200, 1500, fmt="PNG"))
    db.exec("""insert into visual_assets(article_id, format, width, height, storage_path, origin, license, content_hash, is_primary)
               values (%s, 'web_featured', 1600, 900, 'assets/legacy.png', 'owner_upload', 'vlasnik', 'h', true)""", [aid])
    h.prepare_social(aid)
    assert not canva     # no photo -> nothing to Canva; the master layout is drawn by the Studio
    meta = db.val("select meta from articles where id = %s", [aid])
    assert "bez zabeleženog porekla" in meta["social_note"]


# ------------------------------------------------------------------ social package from the masters
def _with_photos(aid):
    h.save_social_photo(aid, _img(1200, 1500, (20, 120, 20), fmt="PNG"), "test")
    path, hsh = storage.save(f"assets/{aid}/inline-ai.jpg", _img(1536, 1024, (20, 20, 160)))
    db.exec("""insert into visual_assets(article_id, format, width, height, storage_path, mime, origin, license, content_hash, placement)
               values (%s, 'web_inline', 1536, 1024, %s, 'image/jpeg', 'ai_generated', 'AI', %s, 'Prvi deo')""", [aid, path, hsh])


def test_package_uses_a_new_master_copy_per_post_and_a_three_card_carousel(canva):
    aid = _article()
    _with_photos(aid)
    h.prepare_social(aid)
    designs = {x["design"] for x in canva}
    assert {"DAHerL2_MB0", "DAHerPmFms8", "DAHerYVsXJs", "DAHerL0t0N0"} <= designs
    car = next(x for x in canva if x["design"] == "DAHerL0t0N0")
    assert set(car["media"]) == {"IMAGE", "IMAGE2"} and car["texts"]["KICKER"] == "MODA"
    post = db.one("select * from social_posts where article_id = %s and channel = 'instagram_carousel' and state <> 'rejected'", [aid])
    assert len(post["asset_ids"]) == 3
    tt = db.one("select * from social_posts where article_id = %s and channel = 'tiktok' and state <> 'rejected'", [aid])
    assert db.val("select render_report->'input'->>'template' from visual_assets where id = %s", [tt["asset_ids"][0]]) == "tiktok_cover"
    n = db.val("select count(*) from cost_events where provider = 'canva' and kind = 'tool'")
    assert n == len(canva) and db.val("select sum(cost_eur) from cost_events where provider = 'canva'") == 0


def test_unchanged_content_reuses_the_visual_instead_of_calling_canva_again(canva):
    aid = _article()
    _with_photos(aid)
    h.prepare_social(aid)
    first = len(canva)
    photo = h.social_photo(aid)[0]
    a1 = h._render_asset(aid, "ig_post", {"category": "Moda", "title": "Isto"}, photo, "")
    a2 = h._render_asset(aid, "ig_post", {"category": "Moda", "title": "Isto"}, photo, "")
    assert len(canva) == first + 1 and a1["storage_path"] == a2["storage_path"] and a2["render_report"]["reused"]
    h._render_asset(aid, "ig_post", {"category": "Moda", "title": "Drugo"}, photo, "")
    assert len(canva) == first + 2


def test_one_visual_is_made_again_alone(canva):
    hdr, aid = _owner(), _article()
    _with_photos(aid)
    h.prepare_social(aid)
    feed = db.one("select * from social_posts where article_id = %s and channel = 'instagram_feed' and state <> 'rejected'", [aid])
    old_id = feed["asset_ids"][0]
    before = len(canva)
    r = c.post(f"/api/visual-assets/{old_id}/regenerate", headers=hdr, json={"title": "Novi naslov"})
    assert r.status_code == 200, r.text
    assert len(canva) == before + 1 and canva[-1]["texts"]["TITLE"] == "Novi naslov"   # one Canva call, no agent
    feed2 = db.one("select * from social_posts where id = %s", [feed["id"]])
    assert str(feed2["asset_ids"][0]) == r.json()["asset_id"] and feed2["version_no"] == feed["version_no"] + 1
    assert not db.val("select active from visual_assets where id = %s", [old_id])
    assert c.post(f"/api/visual-assets/{old_id}/regenerate", headers=hdr).status_code == 404   # already replaced


def test_daily_limit_switches_to_the_studios_own_drawing_and_tells_once(canva):
    db.set_setting("canva_limits", {"daily_autofills": 0})
    db.exec("delete from notifications where title = 'Dnevni limit za Canvu je dostignut'")
    photo = _img(1200, 1500, fmt="PNG")
    _, data, origin = h._render_png("ig_post", {"category": "Moda", "title": "T"}, photo)
    _, data, origin2 = h._render_png("ig_story", {"category": "Moda", "title": "T"}, photo)
    assert origin == origin2 == "template_render" and not canva
    assert db.val("select count(*) from notifications where title = 'Dnevni limit za Canvu je dostignut'") == 1
    db.exec("delete from notifications where title = 'Dnevni limit za Canvu je dostignut'")


def test_third_party_photo_never_goes_to_canva(canva):
    aid = _article()
    a = h._render_asset(aid, "ig_post", {"category": "Moda", "title": "T"}, _img(1200, 1500, fmt="PNG"), "",
                        photo_source={"page_url": "https://brend.test/p", "host": "brend.test"})
    assert not canva and a["origin"] == "template_render" and a["third_party"]


# ------------------------------------------------------------------ Reels / TikTok video from her clean clip
def test_clean_video_needs_live_canva_and_goes_into_the_vertical_master(canva, monkeypatch):
    hdr, aid = _owner(), _article("awaiting_approval")
    mp4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64
    real = h.is_live
    monkeypatch.setattr("app.adapters.base.is_live", lambda k: False if k == "canva" else real(k))
    r = c.post(f"/api/articles/{aid}/clean-video", headers=hdr, data={"target": "reels_video", "rights_confirmed": "true"},
               files={"file": ("clip.mp4", mp4, "video/mp4")})
    assert r.status_code == 409 and not canva            # nothing simulated without Canva
    monkeypatch.setattr("app.adapters.base.is_live", lambda k: True if k == "canva" else real(k))
    monkeypatch.setattr(h.canva_ad, "fill_master", lambda did, texts, media, title, **k:
                        canva.append({"design": did, "texts": texts, "media": media, "export": k.get("export")}) or ([b"MP4DATA"], "DVIDEO00001"))
    r = c.post(f"/api/articles/{aid}/clean-video", headers=hdr, data={"target": "tiktok_video", "rights_confirmed": "true"},
               files={"file": ("clip.mp4", mp4, "video/mp4")})
    assert r.status_code == 200, r.text
    sent = canva[-1]
    assert sent["design"] == "DAHerYVsXJs" and sent["export"] == "mp4" and sent["media"]["IMAGE"][1] == "video"
    assert sent["texts"] == {"TITLE": "Zimski kaputi", "KICKER": "MODA"}
    row = db.one("select * from visual_assets where id = %s", [r.json()["asset_id"]])
    assert row["mime"] == "video/mp4" and storage.read(row["storage_path"]) == b"MP4DATA"
    bad = c.post(f"/api/articles/{aid}/clean-video", headers=hdr, data={"target": "reels_video", "rights_confirmed": "true"},
                 files={"file": ("x.mp4", b"not a video", "video/mp4")})
    assert bad.status_code == 400


def test_no_credentials_in_template_answers():
    hdr = _owner()
    r = c.get("/api/templates", headers=hdr)
    assert r.status_code == 200
    body = r.text.lower()
    assert "secret" not in body and "token" not in body and "client_id" not in body
    ig = next(t for t in r.json() if t["key"] == "ig_post")
    assert ig["canva_master"]["design_id"] == "DAHerL2_MB0" and ig["engine"] == "internal"


# ------------------------------------------------------------------ control of PR 41 (findings 1–6)
def test_no_cover_photo_means_no_title_card_and_no_approval(monkeypatch):
    aid = _article("social_prep")
    monkeypatch.setattr(h, "resolve_provider", lambda p: ("openai", False))   # live-like: no test placeholder photo
    monkeypatch.setattr(h, "_ai_ok", lambda level: False)
    monkeypatch.setattr(h, "_research_enabled", lambda: False)
    monkeypatch.setattr(h, "_ai_image", lambda *a, **k: (None, None))
    with pytest.raises(ValueError):
        h._render_png("web_featured", {"title": "T"}, None)
    h.design(aid, move_state=False)
    assert db.val("""select count(*) from visual_assets where article_id = %s and active and social_post_id is null
                     and format = 'web_featured'""", [aid]) == 0
    a = db.one("select meta, design_spec from articles where id = %s", [aid])
    assert "nedostaje" in a["meta"]["visual_note"] and a["design_spec"]["cover_missing"] is True
    from app.services import pipeline
    assert pipeline._visual_ready(aid)          # not made again (and paid) on every tick
    db.exec("update articles set state = 'awaiting_approval' where id = %s", [aid])
    owner = db.one("select * from app_users where email = 'owner-masters@test.rs'") or db.one(
        "select * from app_users where role = 'owner' limit 1")
    with pytest.raises(publishing.ApprovalError, match="naslovnu"):
        publishing.approve_article(aid, owner)


def test_photo_without_recorded_origin_is_never_used_for_social(canva):
    aid = _article()
    storage.save(f"assets/{aid}/photo.png", _img(1200, 1500, fmt="PNG"))   # e.g. left from before, after "gotova naslovna"
    assert h.social_photo(aid) is None
    h.save_social_photo(aid, _img(1200, 1500, fmt="PNG"), "test")
    assert h.social_photo(aid)
    storage.save(f"assets/{aid}/photo.png", _img(1200, 1500, (1, 2, 3), fmt="PNG"))   # replaced behind the record
    assert h.social_photo(aid) is None
    h.prepare_social(aid)
    assert not canva


def test_weekly_horoscope_takes_only_an_own_photo():
    aid = _article()
    storage.save(f"assets/{aid}/photo.png", _img(1080, 1080, fmt="PNG"))
    v = {"headline": "H", "extra": {"visuals": [], "signs": {}}}
    slides, cards = h.horoscope_weekly_carousel(v, aid, "blush")
    assert cards[0][2] is None
    h.save_social_photo(aid, _img(1080, 1080, fmt="PNG"), "test")
    slides, cards = h.horoscope_weekly_carousel(v, aid, "blush")
    assert cards[0][2] is not None


def test_own_then_someone_elses_withdraws_posts_made_with_the_photo(canva):
    hdr, aid = _owner(), _article()
    up = c.post(f"/api/articles/{aid}/assets", headers=hdr, files={"file": ("x.jpg", _img(1920, 1080), "image/jpeg")})
    assert up.status_code == 200
    h.prepare_social(aid)
    with_photo = db.val("""select count(distinct sp.id) from social_posts sp join visual_assets va on va.id = any(sp.asset_ids)
                           where sp.article_id = %s and sp.state = 'awaiting_approval'
                           and va.render_report->'input'->'photos' <> '{}'::jsonb""", [aid])
    assert with_photo > 0
    up = c.post(f"/api/articles/{aid}/assets?ownership=third_party&source_page=https://brend.test/x", headers=hdr,
                files={"file": ("x.jpg", _img(1920, 1080), "image/jpeg")})
    assert up.status_code == 200 and up.json()["withdrawn_posts"] == with_photo
    left = db.val("""select count(distinct sp.id) from social_posts sp join visual_assets va on va.id = any(sp.asset_ids)
                     where sp.article_id = %s and sp.state <> 'rejected'
                     and va.render_report->'input'->'photos' <> '{}'::jsonb""", [aid])
    assert left == 0 and h.social_photo(aid) is None
    assert "povučeno" in db.val("select meta->>'social_note' from articles where id = %s", [aid])


def test_regenerate_keeps_its_own_photo_and_refuses_without_it(canva):
    hdr, aid = _owner(), _article()
    _with_photos(aid)
    h.prepare_social(aid)
    feed = db.one("select * from social_posts where article_id = %s and channel = 'instagram_feed' and state <> 'rejected'", [aid])
    a = db.one("select * from visual_assets where id = %s", [feed["asset_ids"][0]])
    src = a["render_report"]["input"]["photos"]["IMAGE"]
    assert "social-src-" in src                     # an unchanging copy, not photo.png
    h.save_social_photo(aid, _img(1200, 1500, (200, 0, 0), fmt="PNG"), "test")   # the cover photo changes later
    n = len(canva)
    assert c.post(f"/api/visual-assets/{a['id']}/regenerate", headers=hdr).status_code == 200
    import hashlib
    assert hashlib.sha256(storage.read(src)).hexdigest()[:24] in src and len(canva) == n + 1
    feed = db.one("select * from social_posts where id = %s", [feed["id"]])
    b = db.one("select * from visual_assets where id = %s", [feed["asset_ids"][0]])
    storage.resolve(src).unlink()
    r = c.post(f"/api/visual-assets/{b['id']}/regenerate", headers=hdr)
    assert r.status_code == 400 and "više nije sačuvana" in r.json()["detail"]
    assert db.val("select active from visual_assets where id = %s", [b["id"]])     # the old one stays


def test_second_click_and_a_post_published_meanwhile_change_nothing(canva, monkeypatch):
    hdr, aid = _owner(), _article()
    _with_photos(aid)
    h.prepare_social(aid)
    feed = db.one("select * from social_posts where article_id = %s and channel = 'instagram_feed' and state <> 'rejected'", [aid])
    old = str(feed["asset_ids"][0])
    assert h._claim(aid, f"regen:{old}")            # a first click still running
    r = c.post(f"/api/visual-assets/{old}/regenerate", headers=hdr)
    assert r.status_code == 409 and "već pravi" in r.json()["detail"]
    h._release(aid, f"regen:{old}")
    real = h._render_png

    def publish_meanwhile(*a, **k):
        out = real(*a, **k)
        db.exec("update social_posts set state = 'rejected' where id = %s", [feed["id"]])   # gone out of review meanwhile
        return out
    monkeypatch.setattr(h, "_render_png", publish_meanwhile)
    r = c.post(f"/api/visual-assets/{old}/regenerate", headers=hdr)
    assert r.status_code == 409 and "ništa nije izmenjeno" in r.json()["detail"]
    assert db.val("select active from visual_assets where id = %s", [old])
    assert str(db.val("select asset_ids[1] from social_posts where id = %s", [feed["id"]])) == old
    assert db.val("select count(*) from visual_assets where social_post_id = %s and active", [feed["id"]]) == 1


def test_failed_canva_calls_count_towards_the_limit(canva, monkeypatch):
    db.set_setting("canva_limits", {"daily_autofills": 1})
    calls = []

    def fail(*a, **k):
        calls.append(1)
        raise RuntimeError("export failed")
    monkeypatch.setattr(h.canva_ad, "fill_master", fail)
    photo = _img(1200, 1500, fmt="PNG")
    for _ in range(3):
        _, _, origin = h._render_png("ig_post", {"category": "Moda", "title": "T"}, photo)
        assert origin == "template_render"
    assert len(calls) == 1 and canva_masters.used_today() == 1
    db.exec("delete from notifications where title = 'Dnevni limit za Canvu je dostignut'")


def test_whole_package_again_makes_no_new_canva_calls(canva):
    aid = _article()
    _with_photos(aid)
    h.prepare_social(aid)
    n = len(canva)
    db.exec("update articles set state = 'visuals' where id = %s", [aid])
    db.exec("update articles set state = 'social_prep' where id = %s", [aid])
    h.prepare_social(aid)
    assert len(canva) == n and db.val("select meta->'reel_cover'->>'reused' from articles where id = %s", [aid]) == "true"


def test_video_route_runs_off_the_event_loop_and_refuses_a_second_upload(canva, monkeypatch):
    import inspect
    from app.routers import content
    assert not inspect.iscoroutinefunction(content.clean_video)   # FastAPI runs it in a worker thread
    hdr, aid = _owner(), _article("awaiting_approval")
    real = h.is_live
    monkeypatch.setattr("app.adapters.base.is_live", lambda k: True if k == "canva" else real(k))
    assert h._claim(aid, "video")
    mp4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64
    r = c.post(f"/api/articles/{aid}/clean-video", headers=hdr, data={"target": "reels_video", "rights_confirmed": "true"},
               files={"file": ("clip.mp4", mp4, "video/mp4")})
    assert r.status_code == 409 and not canva
    h._release(aid, "video")


# ------------------------------------------------------------------ control of PR 41, round 2
def test_unchanged_input_reuses_the_social_agents_result(canva):
    aid = _article()
    _with_photos(aid)
    runs = lambda: db.val("""select count(*) from agent_runs r join agents ag on ag.id = r.agent_id
                             where ag.key = 'social_media' and r.input::text like %s""", [f"%kaputi-{aid[:8]}%"])
    h.prepare_social(aid)
    n = runs()
    db.exec("update articles set state = 'visuals' where id = %s", [aid])
    db.exec("update articles set state = 'social_prep' where id = %s", [aid])
    h.prepare_social(aid)
    assert runs() == n                                     # same text: the earlier result, no new call
    v2 = db.one("""insert into article_versions(article_id, version_no, author_kind, headline, intro, body_md, slug, seo_title,
                   meta_description) values (%s, 0, 'human', 'Drugi naslov', 'Uvod o kaputima.', 'Tekst.', %s, 'SEO', 'Meta')
                   returning id""", [aid, "kaputi-" + aid[:8]])
    db.exec("update articles set current_version_id = %s where id = %s", [v2["id"], aid])
    db.exec("update articles set state = 'visuals' where id = %s", [aid])
    db.exec("update articles set state = 'social_prep' where id = %s", [aid])
    h.prepare_social(aid)
    assert runs() == n + 1                                 # changed text: a new one


def test_parallel_reservations_never_go_over_the_daily_limit(canva):
    import threading
    db.set_setting("canva_limits", {"daily_autofills": 3})
    got, lock = [], threading.Lock()

    def one():
        ok = canva_masters.reserve("ig_post", "DAHerL2_MB0")
        with lock:
            got.append(ok)
    ts = [threading.Thread(target=one) for _ in range(10)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert got.count(True) == 3 and canva_masters.used_today() == 3
    db.exec("delete from notifications where title = 'Dnevni limit za Canvu je dostignut'")


def _clip(color: str) -> bytes:
    import subprocess, tempfile, os
    with tempfile.TemporaryDirectory() as d:
        f = os.path.join(d, "c.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=c={color}:s=270x480:d=2", "-pix_fmt", "yuv420p",
                        "-y", f], check=True, timeout=60)
        return open(f, "rb").read()


def test_video_needs_rights_and_readable_text_and_is_not_saved_over_a_new_version(canva, monkeypatch):
    import shutil
    hdr, aid = _owner(), _article("awaiting_approval")
    real = h.is_live
    monkeypatch.setattr("app.adapters.base.is_live", lambda k: True if k == "canva" else real(k))
    calls = []
    monkeypatch.setattr(h.canva_ad, "fill_master", lambda did, texts, media, title, **k: calls.append(k) or ([b"MP4"], "DVIDEO00002"))
    mp4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64
    r = c.post(f"/api/articles/{aid}/clean-video", headers=hdr, data={"target": "reels_video"},
               files={"file": ("c.mp4", mp4, "video/mp4")})
    assert r.status_code == 400 and "pravo" in r.json()["detail"] and not calls
    assert video_check.available(), "ffmpeg/ffprobe moraju postojati (produkcijska slika ih instalira)"
    r = c.post(f"/api/articles/{aid}/clean-video", headers=hdr, data={"target": "reels_video", "rights_confirmed": "true"},
               files={"file": ("c.mp4", _clip("0x202020"), "video/mp4")})
    assert r.status_code == 200 and calls[-1]["required_texts"] == ("TITLE", "KICKER")
    look = r.json()["readability"]
    assert look["clip"]["checked"] and not look["clip"]["low"]           # the dark clip itself is fine
    assert look["export"]["checked"] is False and look["manual_review"]   # Canva's answer is no real video: manual review
    # a new version of the text while Canva works: nothing is saved, the claim is released
    def change_meanwhile(did, texts, media, title, **k):
        v2 = db.one("""insert into article_versions(article_id, version_no, author_kind, headline, body_md, slug, seo_title,
                       meta_description) values (%s, 0, 'human', 'Novi', 'T', %s, 'S', 'M') returning id""",
                    [aid, "novi-" + aid[:8]])
        db.exec("update articles set current_version_id = %s where id = %s", [v2["id"], aid])
        return [b"MP4"], "DVIDEO00003"
    monkeypatch.setattr(h.canva_ad, "fill_master", change_meanwhile)
    before = db.val("select count(*) from visual_assets where article_id = %s", [aid])
    r = c.post(f"/api/articles/{aid}/clean-video", headers=hdr, data={"target": "tiktok_video", "rights_confirmed": "true"},
               files={"file": ("c.mp4", mp4, "video/mp4")})
    assert r.status_code == 409 and db.val("select count(*) from visual_assets where article_id = %s", [aid]) == before
    assert h._claim(aid, "video")   # released after the failed write
    h._release(aid, "video")


def test_missing_master_text_field_or_wrong_pages_is_an_error(monkeypatch):
    from app.adapters import canva
    from app.adapters.base import DefiniteFailure
    calls = []

    def fake_req(method, path, **kw):
        calls.append(path)
        if path.endswith("/dataset"):
            return {"dataset": {"IMAGE": {"type": "image"}, "TITLE": {"type": "text"}}}
        return {"job": {"id": "j"}}
    monkeypatch.setattr(canva, "_req", fake_req)
    with pytest.raises(DefiniteFailure, match="KICKER"):
        canva.fill_master("DAHerL2_MB0", {"TITLE": "T"}, {}, "t", agent="designer", required_texts=("TITLE", "KICKER"))
    assert "/autofills" not in calls                       # nothing is made from a master that lacks a field
    pages = {"n": [b"a", b"a", b"b"]}

    def fake_poll(path, key="job", tries=30):
        return {"result": {"design": {"id": "DCOPY000009"}}} if "autofills" in path else {"urls": ["u"] * len(pages["n"])}
    it = {"i": 0}

    class R:
        def __init__(self):
            self.content = pages["n"][it["i"] % len(pages["n"])]
            it["i"] += 1
        def raise_for_status(self):
            pass
    monkeypatch.setattr(canva, "_poll", fake_poll)
    monkeypatch.setattr(canva.httpx, "get", lambda *a, **k: R())
    monkeypatch.setattr(canva, "_req", lambda m, p, **kw: {"dataset": {"TITLE": {"type": "text"}}} if p.endswith("/dataset")
                        else {"job": {"id": "j"}})
    with pytest.raises(DefiniteFailure, match="3 različitih"):
        canva.fill_master("DAHerL0t0N0", {"TITLE": "T"}, {}, "t", agent="designer", pages=3)
    pages["n"], it["i"] = [b"a", b"b", b"c"], 0
    files, _ = canva.fill_master("DAHerL0t0N0", {"TITLE": "T"}, {}, "t", agent="designer", pages=3)
    assert len(set(files)) == 3


def test_empty_carousel_text_never_goes_to_canva(canva):
    photo = _img(1080, 1350, fmt="PNG")
    tpl, pages, origin, rep = h._render_pages("ig_carousel", {"title": "A", "category": "Moda", "body": "B"},
                                               {"IMAGE": photo, "IMAGE2": photo})
    assert origin == "template_render" and not canva and "TITLE2" in rep["canva_skipped"]
    assert len(pages) == 3 and len({p for p in pages}) == 3


def test_text_reads_on_light_and_dark_photos_and_stays_inside_side_safe_zones():
    for key in ("ig_post", "ig_story", "ig_reel_cover", "tiktok_cover"):
        _, rep = master_look.prepare_photo(_img(1200, 1600, (250, 250, 245)), key)     # very light photo
        assert rep["scrim"] > 0 and rep["readable"] and rep["after"]["contrast"] >= master_look.MIN_CONTRAST, (key, rep)
        _, rep = master_look.prepare_photo(_img(1200, 1600, (25, 25, 30)), key)        # dark photo: untouched
        assert rep["scrim"] == 0 and rep["readable"]
    m = canva_masters.master_for("tiktok_cover")
    assert canva_masters.text_in_safe_zone(m)
    t = canva_masters.fields("tiktok_cover", {"title": "Pet porodičnih automobila za dugačak zimski put do planine", "category": "Auto"})
    n = canva_masters.title_chars(m)
    assert all(len(line) <= n for line in t["TITLE"].split("\n")) and t["TITLE"].count("\n") >= 2
    assert n * 0.52 * m["title_px"] <= (1 - 0.24) * 1080
    png = master_look.render_local("tiktok_cover", t, {"IMAGE": _img(1080, 1920, (20, 20, 20))})[0]
    im = Image.open(io.BytesIO(png)).convert("L")
    y0, y1 = 1350, 1655
    side = [im.getpixel((x, y)) for y in range(y0, y1, 4) for x in list(range(0, 130, 4)) + list(range(950, 1080, 4))]
    assert max(side) < 120          # no white title pixel under the apps' side buttons


def test_withdrawal_covers_older_posts_horoscope_cards_and_the_reel_cover(canva):
    hdr, aid = _owner(), _article()
    up = c.post(f"/api/articles/{aid}/assets", headers=hdr, files={"file": ("x.jpg", _img(1920, 1080), "image/jpeg")})
    assert up.status_code == 200
    h.prepare_social(aid)
    assert db.val("select meta->'reel_cover' from articles where id = %s", [aid])
    # a post made before PR 41: its visual has no record of what it was made from
    old = db.one("""insert into visual_assets(article_id, format, width, height, storage_path, origin, license, content_hash)
                    values (%s, 'ig_post', 1080, 1350, 'assets/stara.png', 'canva', 'Cliché', 'h') returning id""", [aid])
    sp = db.one("""insert into social_posts(article_id, channel, caption, asset_ids, state)
                   values (%s, 'facebook', 'Stara', %s::uuid[], 'awaiting_approval') returning id""", [aid, [old["id"]]])
    up = c.post(f"/api/articles/{aid}/assets?ownership=third_party&source_page=https://brend.test/y", headers=hdr,
                files={"file": ("x.jpg", _img(1920, 1080), "image/jpeg")})
    assert up.status_code == 200
    assert db.val("select state::text from social_posts where id = %s", [sp["id"]]) == "rejected"
    assert db.val("select meta->'reel_cover' from articles where id = %s", [aid]) is None
    # horoscope cards record their photo, so they are withdrawn too
    hid = _article()
    h.save_social_photo(hid, _img(1080, 1080, fmt="PNG"), "test")
    a = h._render_asset(hid, "horoscope_meme", {"title": "T", "kicker": "K"}, h.social_photo(hid)[0], "",
                        photo_path=h._src_path(hid, h.social_photo(hid)[0]))
    assert a["render_report"]["input"]["photos"]["IMAGE"].startswith(f"assets/{hid}/social-src-")


# ------------------------------------------------------------------ control of PR 41, round 3
def test_a_test_mode_result_is_never_reused_once_the_agent_runs_live(canva, monkeypatch):
    aid = _article()
    keys, real_run = [], h.run_agent

    def spy(*a, **k):
        keys.append(k["idempotency_key"])
        return real_run(*a, **k)
    monkeypatch.setattr(h, "run_agent", spy)
    h.prepare_social(aid)
    db.exec("update articles set state = 'visuals' where id = %s", [aid])
    db.exec("update articles set state = 'social_prep' where id = %s", [aid])
    monkeypatch.setattr(h, "resolve_provider", lambda p: ("openai", False))   # the same text, the agent now live
    monkeypatch.setattr(h, "run_agent", lambda *a, **k: keys.append(k["idempotency_key"]) or (_ for _ in ()).throw(RuntimeError("stop")))
    with pytest.raises(RuntimeError):
        h.prepare_social(aid)
    assert len(keys) == 2 and keys[0] != keys[1]


def test_many_parallel_reservations_do_not_starve_the_connection_pool(canva):
    import threading
    import time
    db.set_setting("canva_limits", {"daily_autofills": 3})
    got, errors, lock = [], [], threading.Lock()

    def one():
        try:
            ok = canva_masters.reserve("ig_post", "DAHerL2_MB0")
            with lock:
                got.append(ok)
        except Exception as e:  # noqa: BLE001
            with lock:
                errors.append(repr(e))
    t0 = time.monotonic()
    ts = [threading.Thread(target=one) for _ in range(40)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errors and got.count(True) == 3 and len(got) == 40
    assert time.monotonic() - t0 < 25          # no request waited out the pool's 30 s timeout
    db.exec("delete from notifications where title = 'Dnevni limit za Canvu je dostignut'")



# ------------------------------------------------------------------ owner 2026-12-25: video readability with ffmpeg
def _video(base: str, *, text: bool = True, flash_at: float | None = None, seconds: float = 4.0) -> bytes:
    """A small 9:16 test video: a background colour, optionally the master's white title and category and the
    champagne logo drawn where the master has them, optionally a white flash (a lighting change) from `flash_at`."""
    import os
    import subprocess
    import tempfile
    W, H = 270, 480
    els = canva_masters.MASTERS["reels_video"]["elements"]
    vf = []
    if flash_at is not None:
        vf.append(f"drawbox=x=0:y=0:w={W}:h={H}:color=white@1:t=fill:enable='gte(t,{flash_at})'")
    if text:
        for _el, ((y0, y1, x0, x1), color) in els.items():
            bw, bh = int(W * (x1 - x0) * 0.6), max(4, int(H * (y1 - y0) * 0.35))
            vf.append(f"drawbox=x={int(W * (x0 + x1) / 2 - bw / 2)}:y={int(H * (y0 + y1) / 2 - bh / 2)}:w={bw}:h={bh}"
                      f":color=0x{color.lstrip('#')}@1:t=fill")
    with tempfile.TemporaryDirectory() as d:
        f = os.path.join(d, "v.mp4")
        cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=c={base}:s={W}x{H}:d={seconds}:r=24"]
        if vf:
            cmd += ["-vf", ",".join(vf)]
        subprocess.run(cmd + ["-pix_fmt", "yuv420p", "-y", f], check=True, timeout=60)
        return open(f, "rb").read()


def test_ffmpeg_is_on_the_server_image():
    assert video_check.available(), "ffmpeg i ffprobe nisu instalirani"
    docker = open(__file__.rsplit("/api/", 1)[0] + "/Dockerfile").read()
    assert "apt-get install" in docker and "ffmpeg" in docker and "ffprobe -version" in docker


def test_clip_check_follows_title_category_and_logo_through_lighting_changes():
    m = canva_masters.MASTERS["reels_video"]
    dark = video_check.check_clip(_video("0x151515", text=False), m)
    assert dark["checked"] and not dark["low"] and not dark["manual_review"]
    assert set(dark["worst_contrast"]) == {"title", "category", "logo"}
    flash = video_check.check_clip(_video("0x151515", text=False, flash_at=2.5), m)   # the light changes half-way
    assert flash["checked"] and flash["manual_review"]
    assert set(flash["low"]) == {"title", "category", "logo"} and 0 < flash["low"]["title"] < flash["frames"]
    assert flash["seconds"] < video_check.BUDGET_S


def test_export_check_sees_whether_the_text_really_stands_out_in_canvas_mp4():
    m = canva_masters.MASTERS["reels_video"]
    good = video_check.check_export(_video("0x151515"), m, clip_duration=4.0)
    assert good["checked"] and not good["manual_review"], good
    gone = video_check.check_export(_video("0x151515", flash_at=2.0), m, clip_duration=4.0)   # washed out by light
    assert gone["manual_review"] and "title" in gone["low"]
    short = video_check.check_export(_video("0x151515", seconds=2.0), m, clip_duration=4.0)  # Canva cut the clip
    assert short["manual_review"] and short["duration_mismatch"] == 4.0
    assert "Obavezna ručna kontrola" in video_check.summary(good, gone)
    assert video_check.summary(good, good) is None


def test_processing_is_bounded_and_a_check_that_cannot_run_means_manual_review(monkeypatch):
    m = canva_masters.MASTERS["reels_video"]
    monkeypatch.setattr(video_check, "BUDGET_S", 0.5)
    slow = video_check.check_clip(_video("0x151515", seconds=4.0), m)
    assert slow["checked"] is False and slow["manual_review"] and "prekinuta" in slow["why"]
    monkeypatch.setattr(video_check, "BUDGET_S", 45)
    broken = video_check.check_export(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64, m)
    assert broken["checked"] is False and broken["manual_review"]
    monkeypatch.setattr(video_check.shutil, "which", lambda name: None)
    none = video_check.check_clip(b"x", m)
    assert none == {"checked": False, "kind": "snimak", "why": "na serveru nema ffmpeg/ffprobe", "manual_review": True}
    # one thread, lower priority, small frames
    seen, clip = [], _video("0x151515", seconds=2.0)
    monkeypatch.setattr(video_check.shutil, "which", lambda name: "/usr/bin/" + name)
    real = video_check.subprocess.run
    monkeypatch.setattr(video_check.subprocess, "run", lambda cmd, **k: seen.append(cmd) or real(cmd, **k))
    video_check.check_clip(clip, m)
    ff = [c for c in seen if "ffmpeg" in c]
    assert ff and all(c[:3] == ["nice", "-n", "10"] and "-threads" in c and "1" in c for c in ff)
    assert all(any("scale=270:480" in x for x in c) for c in ff)


def test_video_marked_for_manual_review_needs_her_confirmation_to_approve(canva, monkeypatch):
    hdr, aid = _owner(), _article("awaiting_approval")
    real = h.is_live
    monkeypatch.setattr("app.adapters.base.is_live", lambda k: True if k == "canva" else real(k))
    give = _video("0x151515", flash_at=2.0)          # Canva's export loses the text in the light
    monkeypatch.setattr(h.canva_ad, "fill_master", lambda *a, **k: ([give], "DVIDEO00009"))
    r = c.post(f"/api/articles/{aid}/clean-video", headers=hdr, data={"target": "reels_video", "rights_confirmed": "true"},
               files={"file": ("c.mp4", _video("0x151515", text=False), "video/mp4")})
    assert r.status_code == 200 and r.json()["readability"]["manual_review"]
    vid = r.json()["asset_id"]
    art = c.get(f"/api/articles/{aid}", headers=hdr).json()
    assert [x["id"] for x in art["video_review"]] == [vid] and "naslov" in art["video_review"][0]["label"]
    assert "Obavezna ručna kontrola" in art["article"]["meta"]["reels_video"]["readability_note"]
    owner = db.one("select * from app_users where email = 'owner-masters@test.rs'")
    h.save_social_photo(aid, _img(1920, 1080, fmt="PNG"), "test")
    from app.services import publishing as pub
    with pytest.raises(pub.ApprovalError, match="ručnu kontrolu"):
        pub.approve_article(aid, owner, confirm_video_ids=[])
    try:
        pub.approve_article(aid, owner, confirm_video_ids=[vid])
    except pub.ApprovalError as e:            # only other checks (e.g. the cover) may still stop it, never the video
        assert "ručnu kontrolu" not in str(e)
    # a good export needs no confirmation
    monkeypatch.setattr(h.canva_ad, "fill_master", lambda *a, **k: ([_video("0x151515")], "DVIDEO00010"))
    bid = _article("awaiting_approval")
    r = c.post(f"/api/articles/{bid}/clean-video", headers=hdr, data={"target": "tiktok_video", "rights_confirmed": "true"},
               files={"file": ("c.mp4", _video("0x151515", text=False), "video/mp4")})
    assert r.status_code == 200 and not r.json()["readability"]["manual_review"], r.json()
    assert c.get(f"/api/articles/{bid}", headers=hdr).json()["video_review"] == []


def _lettered_video(words: str, base=(21, 21, 21), seconds=2.0) -> bytes:
    """A 270x480 test video with real letters (the Studio's sans font) in the master's category zone."""
    import os
    import subprocess
    import tempfile
    from PIL import ImageDraw
    from app.services import renderer
    (y0, y1, x0, x1), _c = canva_masters.MASTERS["reels_video"]["elements"]["category"]
    im = Image.new("RGB", (270, 480), base)
    d = ImageDraw.Draw(im)
    f = renderer.font("sans", int(1080 * 0.026 / 4))     # the master's category size, at a quarter scale
    tw = d.textlength(words, font=f)
    d.text((135 - tw / 2, int(480 * (y0 + y1) / 2) - 4), words, font=f, fill=(255, 255, 255))
    with tempfile.TemporaryDirectory() as t:
        im.save(os.path.join(t, "f.png"))
        out = os.path.join(t, "v.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-loop", "1", "-i", os.path.join(t, "f.png"), "-t", str(seconds), "-r", "24",
                        "-pix_fmt", "yuv420p", "-y", out], check=True, timeout=60)
        return open(out, "rb").read()


def test_export_check_reads_short_categories_in_real_letters_and_still_catches_unreadable_ones():
    m = canva_masters.MASTERS["reels_video"]
    for word in ("AUTO", "MODA", "L E P O T A"):
        r = video_check.check_export(_lettered_video(word), m)
        assert r["checked"] and r["worst_contrast"]["category"] >= video_check.MIN_CONTRAST, (word, r["worst_contrast"])
    pale = video_check.check_export(_lettered_video("AUTO", base=(235, 235, 235)), m)   # white letters on a light frame
    assert "category" in pale["low"]


def test_refresh_legacy_social_uses_published_article_photos_only(canva):
    hdr, aid = _owner(), _article("published", title="Sto za dvoje: gde na prazničnu večeru u Beogradu")
    db.exec("update articles set design_spec = %s where id = %s", [Jsonb({"overlay_title": "Sto za dvoje"}), aid])
    photos = []
    for i, fmt in enumerate(("web_featured", "web_inline")):
        path, digest = storage.save(f"assets/{aid}/approved-{i}.jpg", _img(1200, 1500, (i*100, 80, 120)))
        photos.append(db.one("""insert into visual_assets(article_id, format, width, height, storage_path, mime, origin,
                              license, credit, content_hash, third_party, is_primary)
                              values (%s,%s,1200,1500,%s,'image/jpeg','licensed','Potvrđeno','Fotograf',%s,true,%s) returning id""",
                              [aid, fmt, path, digest, i == 0])["id"])
    def legacy(channel):
        sp = db.one("""insert into social_posts(article_id, channel, caption, hashtags, slides, state)
                        values (%s,%s,'Naš copy',array['ClicheRS'],%s,'awaiting_approval') returning id""",
                    [aid, channel, Jsonb([{"title": "Prvi", "text": "Drugi"}])])
        path, digest = storage.save(f"assets/{aid}/{channel}-old.png", _img(1080, 1350, fmt="PNG"))
        old = db.one("""insert into visual_assets(article_id, social_post_id, format, storage_path, origin, content_hash)
                        values (%s,%s,'ig_post',%s,'template_render',%s) returning id""",
                     [aid, sp["id"], path, digest])["id"]
        db.exec("update social_posts set asset_ids = %s::uuid[] where id = %s", [[old], sp["id"]])
        return sp["id"], old
    feed, old_feed = legacy("instagram_feed")
    car, old_car = legacy("instagram_carousel")
    story, old_story = legacy("instagram_story")
    facebook, old_fb = legacy("facebook")
    tiktok, old_tt = legacy("tiktok")
    v = db.val("select current_version_id from articles where id = %s", [aid])
    runs = db.val("select count(*) from agent_runs")
    before = db.one("select caption, hashtags, slides, link_url from social_posts where id = %s", [car])
    # owner 2026-12-25: a photo's place on the site is not a permission for the networks or for Canva
    refused = c.post(f"/api/social/{car}/refresh-visuals", headers=hdr, json={"replace_photos": True})
    assert refused.status_code == 400 and "dozvola za Instagram" in refused.json()["detail"] and not canva
    from app.services import social_photos
    items = social_photos.of_article(aid)
    for x in items:
        social_photos.allow(items, x["sha"], ["instagram", "facebook", "tiktok"], {"id": db.val("select id from app_users where role = 'owner' limit 1")},
                            evidence="Ugovor sa fotografom", edit_allowed=True, canva_allowed=True)
    res = c.post(f"/api/social/{car}/refresh-visuals", headers=hdr, json={"replace_photos": True})
    assert res.status_code == 200, res.text
    assert len(canva) == 1 and canva[0]["design"] == "DAHerL0t0N0"
    assert canva[0]["texts"]["TITLE"] == "Sto za dvoje: gde na prazničnu večeru u Beogradu"
    assert canva[0]["texts"]["BODY_TITLE"] == "Sto za dvoje: gde na prazničnu večeru u Beogradu"
    assert canva[0]["texts"]["BODY"] == "Uvod o kaputima."
    assert len(res.json()["asset_ids"]) == 3
    middle_report = db.val("select render_report from visual_assets where id = %s", [res.json()["asset_ids"][1]])
    assert middle_report["fit"][1]["heading"]["lines"] == []
    assert middle_report["fit"][1]["body"]["lines"] == ["Uvod o kaputima."]
    assert db.one("select caption, hashtags, slides, link_url from social_posts where id = %s", [car]) == before
    assert db.val("select state from social_posts where id = %s", [car]) == "awaiting_approval"
    assert db.val("select current_version_id from articles where id = %s", [aid]) == v
    assert db.val("select state from articles where id = %s", [aid]) == "published"
    assert db.val("select count(*) from agent_runs") == runs
    assert not db.val("select active from visual_assets where id = %s", [old_car])
    assert all(db.val("select active from visual_assets where id = %s", [i]) for i in [old_feed, old_story, *photos])
    for post_id, master in [(feed, "DAHerL2_MB0"), (story, "DAHerPmFms8"), (facebook, "DAHerL2_MB0")]:
        assert c.post(f"/api/social/{post_id}/refresh-visuals", headers=hdr, json={"replace_photos": True}).status_code == 200
        assert canva[-1]["design"] == master
        assert canva[-1]["texts"]["TITLE"] == "Sto za dvoje: gde na prazničnu večeru u Beogradu"
    before_tt = db.one("select caption, hashtags, slides, link_url from social_posts where id = %s", [tiktok])
    tt = c.post(f"/api/social/{tiktok}/refresh-visuals", headers=hdr, json={"replace_photos": True})
    assert tt.status_code == 200, tt.text
    assert len(tt.json()["asset_ids"]) == 3
    assert all(x["design"] == "DAHerYVsXJs" for x in canva[-2:])
    report1, report2, report3 = [db.val("select render_report from visual_assets where id = %s", [i]) for i in tt.json()["asset_ids"]]
    assert " ".join(report1["fit"][0]["title"]["lines"]) == "Sto za dvoje: gde na prazničnu večeru u Beogradu"
    assert report2["role"] == "excerpt"
    assert report2["fit"][0]["body"]["lines"] == ["Uvod o kaputima."]
    assert " ".join(report3["fit"][0]["title"]["lines"]) == master_look.TIKTOK_CTA
    assert report1["fit"][0]["category"] == report3["fit"][0]["category"]
    assert report2["input"]["rights"] == [] and report2["input"]["photos"] == {}
    assert report1["input"]["rights"] and report3["input"]["rights"]
    assert report1["fit"][0]["category"]["box"][1] == master_look.LAYOUTS["ig_story"][1][1]
    second_path = db.val("select storage_path from visual_assets where id = %s", [tt.json()["asset_ids"][1]])
    second_img = Image.open(io.BytesIO(storage.read(second_path))).convert("RGB")
    assert second_img.size == (1080, 1920)
    assert second_img.getpixel((0, 900)) == (74, 41, 45)
    assert any(min(p) > 230 for p in second_img.crop(tuple(report2["fit"][0]["body"]["box"])).getdata())
    # 3 photos -> 4 cards, with the same rights checks as previously.
    path, digest = storage.save(f"assets/{aid}/approved-extra.jpg", _img(1200, 1500, (33, 70, 90)))
    db.exec("""insert into visual_assets(article_id, format, width, height, storage_path, mime, origin,
               license, credit, content_hash, third_party)
               values (%s,'web_inline',1200,1500,%s,'image/jpeg','licensed','Potvrđeno','Fotograf',%s,true)""", [aid, path, digest])
    items = social_photos.of_article(aid)
    social_photos.allow(items, digest, ["tiktok"], {"id": db.val("select id from app_users where role = 'owner' limit 1")},
                        evidence="Ugovor sa fotografom", edit_allowed=True, canva_allowed=True)
    tt4 = c.post(f"/api/social/{tiktok}/refresh-visuals", headers=hdr, json={"replace_photos": True})
    assert tt4.status_code == 200, tt4.text
    reports = [db.val("select render_report from visual_assets where id = %s", [i]) for i in tt4.json()["asset_ids"]]
    assert [r["role"] for r in reports] == ["cover", "photo", "excerpt", "cta"]
    assert reports[1]["fit"][0]["title"]["lines"] == []
    assert " ".join(reports[3]["fit"][0]["title"]["lines"]) == master_look.TIKTOK_CTA
    assert db.one("select caption, hashtags, slides, link_url from social_posts where id = %s", [tiktok]) == before_tt
    assert db.val("select state from social_posts where id = %s", [tiktok]) == "awaiting_approval"
    assert not db.val("select active from visual_assets where id = %s", [old_tt])
    assert not db.val("select active from visual_assets where id = %s", [old_fb])

    # One TikTok visual is an explicit alternative. No other post or caption is changed.
    single = c.post(f"/api/social/{tiktok}/refresh-visuals", headers=hdr, json={"tiktok_mode": "single", "replace_photos": True})
    assert single.status_code == 200, single.text
    assert len(single.json()["asset_ids"]) == 1
    assert db.one("select caption, hashtags, slides, link_url from social_posts where id = %s", [tiktok]) == before_tt
    assert c.post(f"/api/social/{tiktok}/refresh-visuals", headers=hdr, json={"tiktok_mode": "bad"}).status_code == 400

    # Permission to edit on Facebook without Canva still permits the same master drawn inside Studio.
    owner_id = db.val("select id from app_users where role = 'owner' limit 1")
    for x in social_photos.of_article(aid):
        social_photos.allow(social_photos.of_article(aid), x["sha"], ["facebook"], {"id": owner_id},
                            evidence="Dozvoljena lokalna obrada", edit_allowed=True, canva_allowed=False)
    before_canva = len(canva)
    fb = c.post(f"/api/social/{facebook}/refresh-visuals", headers=hdr, json={"replace_photos": True})
    assert fb.status_code == 200, fb.text
    assert fb.json()["origin"] == "template_render" and len(canva) == before_canva
    fb_report = db.val("select render_report from visual_assets where id = %s", [fb.json()["asset_ids"][0]])
    assert fb_report["input"]["local"] and fb_report["input"]["rights"]


def test_refresh_keeps_legacy_assets_when_canva_cannot_render(canva, monkeypatch):
    hdr, aid = _owner(), _article("published")
    path, digest = storage.save(f"assets/{aid}/cover-approved.jpg", _img(1200, 1500))
    db.exec("""insert into visual_assets(article_id, format, storage_path, mime, origin, content_hash, is_primary)
               values (%s,'web_featured',%s,'image/jpeg','ai_generated',%s,true)""", [aid, path, digest])
    sp = db.one("""insert into social_posts(article_id, channel, caption, state)
                   values (%s,'instagram_feed','Original','awaiting_approval') returning id""", [aid])
    old = db.one("""insert into visual_assets(article_id, social_post_id, format, storage_path, origin, content_hash)
                   values (%s,%s,'ig_post',%s,'template_render',%s) returning id""", [aid, sp["id"], path, digest])
    db.exec("update social_posts set asset_ids = %s::uuid[] where id = %s", [[old["id"]], sp["id"]])
    db.set_setting("canva_limits", {"daily_autofills": 0})
    res = c.post(f"/api/social/{sp['id']}/refresh-visuals", headers=hdr, json={"replace_photos": True})
    assert res.status_code == 400
    assert db.val("select asset_ids[1] from social_posts where id = %s", [sp["id"]]) == old["id"]
    assert db.val("select active from visual_assets where id = %s", [old["id"]])
    assert not canva


def test_headline_is_never_shortened_for_social_visual():
    headline = "Pun naslov: " + "Ovo je tačan naslov članka, bez skraćivanja. " * 4
    assert canva_masters.fields("ig_post", {"title": headline, "category": "Moda"})["TITLE"] == headline
    assert " ".join(canva_masters.fields("tiktok_cover", {"title": headline, "category": "Moda"})["TITLE"].split()) == " ".join(headline.split())


def test_fitted_title_and_category_have_distinct_boxes_on_every_master():
    title = "Sto za dvoje: gde na prazničnu večeru u Beogradu — i kako da odaberete savršeno mesto za dvoje"
    for key in master_look.LAYOUTS:
        w, height = canva_masters.MASTERS[key]["size"]
        photo = _img(w, height, (35, 40, 45))
        texts = {"TITLE": title, "KICKER": "THE BELGRADE EDIT", "BODY_TITLE": "Iz teksta",
                 "BODY": "Prva rečenica iz odobrenog članka. Druga rečenica iz istog teksta.", "TITLE2": title}
        pages, report = master_look.render_fitted(key, texts, {"IMAGE": photo, "IMAGE2": photo})
        assert " ".join(report[0]["title"]["lines"]) == title
        assert " ".join(report[0]["category"]["lines"]) == "THE BELGRADE EDIT"
        assert report[0]["title"]["box"][3] < report[0]["category"]["box"][1]
        im = Image.open(io.BytesIO(pages[0])).convert("RGB")
        for field in ("title", "category"):
            box = report[0][field]["box"]
            assert any(min(p) > 230 for p in im.crop(tuple(box)).getdata())
        if key == "ig_carousel":
            assert " ".join(report[1]["body"]["lines"]) == texts["BODY"]
            assert report[1]["heading"]["lines"] == []


def test_carousel_excerpt_is_from_article_not_social_copy():
    intro = "Praznična večera ne mora da bude rezervisana za 31. decembar. Izaberite mesto za svoje veče."
    assert h._carousel_excerpt({"intro": intro, "subtitle": "Drugo"}) == intro
    assert h._carousel_excerpt({"intro": "", "subtitle": "Odobren podnaslov."}) == "Odobren podnaslov."


# A legacy TikTok card can have a recorded original but no rights list. Confirming the exact
# original must not require rendering again (or uploading a photo to Canva).
def _legacy_tiktok_cards(owner, snapshot=False):
    from app.services import social_photos
    aid = _article("published")
    post = db.one("""insert into social_posts(article_id, channel, caption, hashtags, slides, state)
                     values (%s,'tiktok','Naš originalni copy',array['cliche'],%s,'awaiting_approval') returning id""",
                  [aid, Jsonb([{"title": "Naslov", "text": "Tekst"}])])
    paths, ids = [], []
    for i, fmt in enumerate(("web_featured", "web_inline")):
        # Photo permissions are intentionally global per file hash; isolate bytes across test cases.
        path, digest = storage.save(f"assets/{aid}/original-{i}.jpg",
                                    _img(1200, 1500, (40 + i * 80, 60, 90)) + aid.encode("ascii"))
        db.exec("""insert into visual_assets(article_id, format, width, height, storage_path, mime, origin,
                     license, credit, content_hash, third_party, is_primary)
                     values (%s,%s,1200,1500,%s,'image/jpeg','licensed','Fotografija','Isti fotograf',%s,true,%s)""",
                [aid, fmt, path, digest, i == 0])
        visual, visual_hash = storage.save(f"assets/{aid}/existing-tiktok-{i}.png", _img(1080, 1920, (40, 30, 90 + i * 80), fmt="PNG"))
        source = h._src_path(aid, storage.read(path)) if snapshot else path
        report = {"input": {"template": "tiktok_cover", "content": {"title": "Naslov"}, "photos": {"IMAGE": source}, "local": False}}
        va = db.one("""insert into visual_assets(article_id, social_post_id, format, width, height, storage_path, mime,
                         origin, credit, content_hash, third_party, render_report)
                         values (%s,%s,'ig_story',1080,1920,%s,'image/png','canva','Isti fotograf',%s,true,%s) returning id""",
                    [aid, post["id"], visual, visual_hash, Jsonb(report)])
        paths.append(path)
        ids.append(va["id"])
    db.exec("update social_posts set asset_ids = %s::uuid[] where id = %s", [ids, post["id"]])
    return aid, post["id"], ids, social_photos.of_article(aid)


@pytest.mark.parametrize("snapshot", [False, True])
def test_legacy_tiktok_rights_restore_preserves_exact_existing_cards_and_copy(owner, canva, snapshot):
    from app.services import social_photos
    aid, pid, ids, originals = _legacy_tiktok_cards(owner, snapshot=snapshot)
    before = db.one("select caption, hashtags, slides, asset_ids, content_hash, version_no from social_posts where id = %s", [pid])
    visuals = db.all("select id, storage_path, content_hash, active from visual_assets where id = any(%s) order by id", [ids])
    pixels = [storage.read(v["storage_path"]) for v in visuals]
    # The same credit is not enough: each file needs its own permission for TikTok.
    social_photos.allow(originals, originals[0]["sha"], ["tiktok"], owner, evidence="Mejl fotografa", edit_allowed=True)
    with pytest.raises(publishing.ApprovalError, match="dozvola"):
        publishing.approve_social(str(pid), owner)
    assert db.val("select count(*) from visual_assets where id = any(%s) and render_report->'input'->'rights' is not null", [ids]) == 0
    social_photos.allow(originals, originals[1]["sha"], ["instagram"], owner, evidence="Mejl fotografa", edit_allowed=True)
    with pytest.raises(publishing.ApprovalError, match="dozvola"):
        publishing.approve_social(str(pid), owner)
    social_photos.allow(originals, originals[1]["sha"], ["tiktok"], owner, evidence="Mejl fotografa", edit_allowed=True)
    publishing.approve_social(str(pid), owner)
    assert db.one("select caption, hashtags, slides, asset_ids, content_hash, version_no from social_posts where id = %s", [pid]) == before
    assert db.all("select id, storage_path, content_hash, active from visual_assets where id = any(%s) order by id", [ids]) == visuals
    assert [storage.read(v["storage_path"]) for v in visuals] == pixels
    assert [db.val("select render_report->'input'->'rights' from visual_assets where id = %s", [i]) for i in ids] == [[x["sha"]] for x in originals]
    assert not canva
    assert db.val("select count(*) from publication_jobs where social_post_id = %s", [pid]) == 0
    # Withdrawal must still invalidate the approval; the recovered hashes are the normal permission records.
    grant = social_photos.permission(originals[0]["sha"], "tiktok")
    social_photos.revoke(str(grant["id"]), owner)
    assert db.val("select state::text from social_posts where id = %s", [pid]) == "rejected"


@pytest.mark.parametrize("missing", ["path", "source", "expired"])
def test_legacy_tiktok_rights_do_not_guess_or_extend_permission(owner, missing):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    from app.services import social_photos
    aid, pid, ids, originals = _legacy_tiktok_cards(owner)
    today = datetime.now(ZoneInfo("Europe/Belgrade"))
    for x in originals:
        social_photos.allow(originals, x["sha"], ["tiktok"], owner, evidence="Mejl fotografa", edit_allowed=True,
                            valid_until=today.date() if missing == "expired" else None)
    if missing == "path":
        db.exec("""update visual_assets set render_report = render_report #- '{input,photos,IMAGE}' where id = %s""", [ids[1]])
    elif missing == "source":
        storage.save(originals[1]["path"], _img(1200, 1500, (111, 123, 234)))  # different bytes, no permission for this file
    with pytest.raises(publishing.ApprovalError, match="dozvola"):
        publishing.approve_social(str(pid), owner, scheduled_for=today + timedelta(days=1) if missing == "expired" else None)
    assert db.val("select state::text from social_posts where id = %s", [pid]) == "awaiting_approval"
    assert db.val("select count(*) from publication_jobs where social_post_id = %s", [pid]) == 0


@pytest.mark.parametrize("problem", ["incorrect_name", "different_bytes", "inactive_source"])
def test_legacy_tiktok_snapshot_requires_exact_named_copy_and_active_original(owner, problem):
    from app.services import social_photos
    aid, pid, ids, originals = _legacy_tiktok_cards(owner, snapshot=True)
    for x in originals:
        social_photos.allow(originals, x["sha"], ["tiktok"], owner, evidence="Mejl fotografa", edit_allowed=True)
    path = db.val("select render_report->'input'->'photos'->>'IMAGE' from visual_assets where id = %s", [ids[1]])
    if problem == "incorrect_name":
        wrong, _ = storage.save(f"assets/{aid}/social-src-{'0' * 24}.png", storage.read(path))
        db.exec("""update visual_assets set render_report = jsonb_set(render_report, '{input,photos,IMAGE}',
                      to_jsonb(%s::text)) where id = %s""", [wrong, ids[1]])
    elif problem == "different_bytes":
        storage.save(path, storage.read(originals[0]["path"]))
    elif problem == "inactive_source":
        db.exec("update visual_assets set active = false where article_id = %s and storage_path = %s and social_post_id is null",
                [aid, originals[1]["path"]])
    with pytest.raises(publishing.ApprovalError, match="dozvola"):
        publishing.approve_social(str(pid), owner)
    assert db.val("select count(*) from publication_jobs where social_post_id = %s", [pid]) == 0

def test_tiktok_card_plan_keeps_text_penultimate_and_cta_last():
    v = {"intro": "Ovo je odlomak iz članka."}
    base = {"title": "Pun naslov", "category": "Moda"}
    for photos, roles in [([1], ["cover", "excerpt", "cta"]),
                           ([1, 2], ["cover", "excerpt", "cta"]),
                           ([1, 2, 3], ["cover", "photo", "excerpt", "cta"]),
                           ([1, 2, 3, 4], ["cover", "photo", "excerpt", "cta"])]:
        cards = h._tiktok_card_plan(photos, base, v)
        assert [cc["tt_role"] for cc, p in cards] == roles
        assert cards[-2][0]["excerpt"] == v["intro"] and cards[-2][1] is None
        assert cards[-1][1] == (photos[-1] if len(photos) > 1 else None)
    assert h._tiktok_card_plan([], base, v) == []


def test_legacy_horoscope_social_refresh_uses_current_photos_and_masters(canva, monkeypatch):
    hdr, aid = _owner(), _article("awaiting_approval", title="Nedeljni horoskop: garderoba za doček")
    db.exec("update articles set kind = 'horoscope', design_spec = %s where id = %s",
            [Jsonb({"overlay_title": "Stari naslov"}), aid])
    # The old test cover had a recorded own photo. Only the active real replacement is eligible.
    old = _img(1200, 1500, (1, 2, 3))
    h.save_social_photo(aid, old, "nina")
    path, digest = storage.save(f"assets/{aid}/old-placeholder.jpg", old)
    old_cover = db.val("""insert into visual_assets(article_id, format, storage_path, mime, origin, content_hash, is_primary)
                       values (%s,'web_featured',%s,'image/jpeg','template_render',%s,true) returning id""",
                       [aid, path, digest])
    from app.services import social_photos
    assert not social_photos.of_article(aid)
    db.exec("update visual_assets set active = false where id = %s", [old_cover])
    h.save_social_photo(aid, _img(1600, 900, (40, 120, 180)), "owner_upload")
    for i, fmt in enumerate(("web_featured", "web_inline", "web_inline")):
        path, sha = storage.save(f"assets/{aid}/photo-{i}.jpg", _img(1600, 900, (40 + i * 60, 120, 180)))
        db.exec("""insert into visual_assets(article_id, format, width, height, storage_path, mime, origin,
                   credit, content_hash, is_primary) values (%s,%s,1600,900,%s,'image/jpeg','ai_generated','Cliché',%s,%s)""",
                [aid, fmt, path, sha, i == 0])
    monkeypatch.setattr(h, "run_agent", lambda *a, **kw: pytest.fail("No AI call on refresh"))
    monkeypatch.setattr(h, "_ai_image", lambda *a, **kw: pytest.fail("No AI image on refresh"))
    original_version = db.val("select current_version_id from articles where id = %s", [aid])
    for channel, key, count in (("instagram_story", "ig_story", 1), ("instagram_carousel", "ig_carousel", 3),
                                ("facebook", "ig_post", 1), ("tiktok", "tiktok_cover", 4)):
        sp = db.one("""insert into social_posts(article_id, channel, caption, slides, state)
                        values (%s,%s,'Moj postojeći copy',%s,'awaiting_approval') returning id""",
                    [aid, channel, Jsonb([{"title": "Stara testna kartica"}] * 7)])
        res = c.post(f"/api/social/{sp['id']}/refresh-visuals", headers=hdr, json={"replace_photos": True})
        assert res.status_code == 200, res.text
        now = db.one("select * from social_posts where id = %s", [sp["id"]])
        assert now["caption"] == "Moj postojeći copy" and len(now["asset_ids"]) == count
        assets = db.all("""select v.* from unnest(%s::uuid[]) with ordinality u(id,n)
                           join visual_assets v on v.id = u.id order by u.n""", [now["asset_ids"]])
        assert all(v["render_report"]["input"]["template"] == key for v in assets)
        assert assets[0]["render_report"]["input"]["content"]["title"] == "Nedeljni horoskop: garderoba za doček"
        assert assets[0]["render_report"]["input"]["photos"]["IMAGE"]
        assert len(now["slides"]) == (0 if channel == "facebook" else count)
    assert db.val("select current_version_id from articles where id = %s", [aid]) == original_version
    assert canva


def test_refresh_preserves_saved_photo_and_uses_real_logo_without_canva(canva, monkeypatch):
    hdr, aid = _owner(), _article("published")
    from app.services import renderer
    assert renderer._logo_file() is not None
    for i in range(3):
        path, sha = storage.save(f"assets/{aid}/refresh-source-{i}.jpg", _img(1200, 1500, (20 + 60*i, 90, 120)))
        db.exec("""insert into visual_assets(article_id, format, width, height, storage_path, mime, origin,
                   credit, content_hash, is_primary) values (%s,%s,1200,1500,%s,'image/jpeg','ai_generated','Cliché',%s,%s)""",
                [aid, "web_featured" if i == 0 else "web_inline", path, sha, i == 0])
    sp = db.val("""insert into social_posts(article_id, channel, caption, state)
                   values (%s,'instagram_story','Ne menjaj copy','awaiting_approval') returning id""", [aid])
    from app.services import social_photos
    picked = social_photos.of_article(aid)[-1]
    first = c.post(f"/api/social/{sp}/refresh-visuals", headers=hdr,
                   json={"replace_photos": True, "photo_hash": picked["sha"]})
    assert first.status_code == 200, first.text
    old = first.json()["asset_ids"][0]
    before = db.val("select render_report from visual_assets where id = %s", [old])["input"]["photos"]
    assert before == {"IMAGE": picked["path"]}
    calls = len(canva)
    monkeypatch.setattr(h, "run_agent", lambda *a, **kw: pytest.fail("No AI refresh"))
    second = c.post(f"/api/social/{sp}/refresh-visuals", headers=hdr)
    assert second.status_code == 200, second.text
    assert second.json()["origin"] == "template_render" and len(canva) == calls
    new = second.json()["asset_ids"][0]
    assert db.val("select render_report from visual_assets where id = %s", [new])["input"]["photos"] == before
    assert db.val("select caption from social_posts where id = %s", [sp]) == "Ne menjaj copy"
    assert not db.val("select active from visual_assets where id = %s", [old])


def test_preserve_refresh_rejects_legacy_instead_of_silently_replacing_photo(canva):
    hdr, aid = _owner(), _article("published")
    sp = db.val("""insert into social_posts(article_id, channel, caption, state)
                   values (%s,'instagram_story','Moj copy','awaiting_approval') returning id""", [aid])
    res = c.post(f"/api/social/{sp}/refresh-visuals", headers=hdr)
    assert res.status_code == 400
    assert "postojećih vizuala" in res.json()["detail"]
    assert not canva


def test_restore_previous_complete_carousel_uses_archived_inputs(canva, monkeypatch):
    hdr, aid = _owner(), _article("published")
    for i in range(3):
        path, sha = storage.save(f"assets/{aid}/previous-source-{i}.jpg", _img(1200, 1500, (20 + 60*i, 90, 120)))
        db.exec("""insert into visual_assets(article_id, format, width, height, storage_path, mime, origin,
                   credit, content_hash, is_primary,sort) values (%s,%s,1200,1500,%s,'image/jpeg','ai_generated','Cliché',%s,%s,%s)""",
                [aid, "web_featured" if i == 0 else "web_inline", path, sha, i == 0, i])
    sp = db.val("""insert into social_posts(article_id, channel, caption, state)
                   values (%s,'instagram_carousel','Copy karusela','awaiting_approval') returning id""", [aid])
    first = c.post(f"/api/social/{sp}/refresh-visuals", headers=hdr, json={"replace_photos": True})
    assert first.status_code == 200, first.text
    ids = first.json()["asset_ids"]
    old = db.val("select render_report from visual_assets where id = %s", [ids[0]])["input"]["photos"]
    # The new article photo order deliberately chooses a different second photo.
    # Rows are immutable; replace the inline rows with identical stored bytes at new sort positions.
    for row in db.all("select * from visual_assets where article_id = %s and social_post_id is null and format = 'web_inline'", [aid]):
        db.exec("update visual_assets set active = false where id = %s", [row["id"]])
        db.exec("""insert into visual_assets(article_id, format, width, height, storage_path, mime, origin,
                   credit, content_hash, is_primary, sort) values (%s,'web_inline',1200,1500,%s,'image/jpeg','ai_generated','Cliché',%s,false,%s)""",
                [aid, row["storage_path"], row["content_hash"], 3 - row["sort"]])
    second = c.post(f"/api/social/{sp}/refresh-visuals", headers=hdr, json={"replace_photos": True})
    assert second.status_code == 200, second.text
    new = db.val("select render_report from visual_assets where id = %s", [second.json()["asset_ids"][0]])["input"]["photos"]
    assert old != new
    calls = len(canva)
    monkeypatch.setattr(h, "run_agent", lambda *a, **kw: pytest.fail("No AI restore"))
    restored = c.post(f"/api/social/{sp}/refresh-visuals", headers=hdr, json={"previous": True})
    assert restored.status_code == 200, restored.text
    assert restored.json()["origin"] == "template_render" and len(canva) == calls
    assert db.val("select render_report from visual_assets where id = %s", [restored.json()["asset_ids"][0]])["input"]["photos"] == old
    assert db.val("select caption from social_posts where id = %s", [sp]) == "Copy karusela"


def test_product_layout_keeps_entire_photo_clear_of_title_and_logo():
    raw = _img(1100, 1700, (200, 100, 30))
    for key in ("ig_post", "ig_story", "ig_carousel", "tiktok_cover", "ig_reel_cover"):
        texts = {"TITLE": "Tri muška mirisa za različite ukuse i budžete", "KICKER": "MAN'S WORLD",
                 "BODY": "Odlomak iz članka.", "TITLE2": "Mirisi za poklon"}
        pages, reports = master_look.render_fitted(key, texts, {"IMAGE": raw, "IMAGE2": raw}, product_safe=True)
        for png, report in zip(pages, reports):
            assert Image.open(io.BytesIO(png)).size == canva_masters.MASTERS[key]["size"]
            if report.get("photo_box"):
                x0, y0, x1, y1 = report["photo_box"]
                assert y0 >= int(Image.open(io.BytesIO(png)).height * .16)
                assert y1 < report["title"]["box"][1]
                assert y1 < report["category"]["box"][1]
                assert abs((x1 - x0) / (y1 - y0) - 1100 / 1700) < .005


def test_selected_carousel_and_reel_photo_are_local_without_changing_rights(canva, monkeypatch):
    hdr, aid = _owner(), _article("awaiting_approval", title="Parfem na poklon")
    from app.services import social_photos, renderer
    assert renderer._logo_file()
    for i in range(3):
        path, sha = storage.save(f"assets/{aid}/perfume-{i}.jpg", _img(1200, 1500, (40+i*50, 90, 120)))
        db.exec("""insert into visual_assets(article_id, format, width, height, storage_path, mime, origin,
                   credit, content_hash, is_primary) values (%s,%s,1200,1500,%s,'image/jpeg','ai_generated','Cliché',%s,%s)""",
                [aid, "web_featured" if i == 0 else "web_inline", path, sha, i == 0])
    monkeypatch.setattr(h, "_is_product_text", lambda v: True)
    monkeypatch.setattr(h, "run_agent", lambda *a, **kw: pytest.fail("No AI refresh"))
    chosen = social_photos.of_article(aid)[-1]
    for channel, count in (("instagram_carousel", 3), ("tiktok", 4)):
        sid = db.val("insert into social_posts(article_id, channel, caption, state) values (%s,%s,'Moj copy','awaiting_approval') returning id", [aid, channel])
        res = c.post(f"/api/social/{sid}/refresh-visuals", headers=hdr,
                     json={"replace_photos": True, "photo_hash": chosen["sha"], "local_only": True})
        assert res.status_code == 200, res.text
        assert len(res.json()["asset_ids"]) == count
        assert res.json()["origin"] == "template_render"
        report = db.val("select render_report from visual_assets where id = %s", [res.json()["asset_ids"][0]])
        assert report["input"]["photos"]["IMAGE"] == chosen["path"]
        assert report["product_safe"] and report["fit"][0]["photo_box"][3] < report["fit"][0]["title"]["box"][1]
        assert db.val("select caption from social_posts where id = %s", [sid]) == "Moj copy"
        bad = c.post(f"/api/social/{sid}/refresh-visuals", headers=hdr, json={"replace_photos": True, "photo_hash": "not-authorized"})
        assert bad.status_code == 400
    previous_version = db.val("select current_version_id from articles where id = %s", [aid])
    reel = c.post(f"/api/articles/{aid}/reel-cover", headers=hdr, json={"photo_hash": chosen["sha"]})
    assert reel.status_code == 200, reel.text
    assert db.val("select meta->'reel_cover'->>'photo_hash' from articles where id = %s", [aid]) == chosen["sha"]
    assert db.val("select current_version_id from articles where id = %s", [aid]) == previous_version
    assert not canva


def test_pexels_import_fixed_cdn_and_source_for_cover_and_inline(monkeypatch):
    from app.routers import content
    from app.services import social_photos, images
    hdr, aid = _owner(), _article("awaiting_approval")
    calls = []
    def download(url):
        calls.append(url)
        return _img(2000, 3000), 2000, 3000
    monkeypatch.setattr(images, "download_image", download)
    page = "https://www.pexels.com/photo/woman-at-table-6627401/"
    res = c.post(f"/api/articles/{aid}/assets", headers=hdr, params={"ownership":"third_party", "credit":"KoolShooters"},
                 data={"pexels": page})
    assert res.status_code == 200, res.text
    cover = db.one("select * from visual_assets where article_id = %s and format = 'web_featured' and active", [aid])
    assert cover["origin"] == "stock_photo" and cover["source_page_url"] == page
    assert cover["width"] == 1600 and cover["height"] == 900
    assert social_photos.of_article(aid)[0]["kind"] == "stock"
    new_page = "https://www.pexels.com/photo/winter-walk-30055280/"
    inline = c.post(f"/api/articles/{aid}/inline-photos", headers=hdr,
                   data={"pexels": new_page, "ownership":"third_party", "credit":"Jeff Denlea"})
    assert inline.status_code == 200, inline.text
    assert calls == ["https://images.pexels.com/photos/6627401/pexels-photo-6627401.jpeg?auto=compress&cs=tinysrgb&w=2400",
                     "https://images.pexels.com/photos/30055280/pexels-photo-30055280.jpeg?auto=compress&cs=tinysrgb&w=2400"]
    with pytest.raises(Exception) as err:
        content._pexels_photo("https://pexels.com.evil.invalid/photo/a-123/")
    assert getattr(err.value, "status_code", None) == 400
    assert len(calls) == 2
