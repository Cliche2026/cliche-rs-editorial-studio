"""Owner 2026-12-25: photos on the networks are decided per photo, network and processing; „Osveži društvene mreže“ makes
new posts for a published text (or an older cliche.rs post) without touching it."""
import io
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from psycopg.types.json import Jsonb

from app import db
from app.adapters import wordpress
from app.agents import handlers as h
from app.main import app
from app.services import images, publishing, social_photos, social_refresh, storage

ALL = ["instagram", "facebook", "tiktok"]


def _jpg(color, w=1800, h_=1200):
    b = io.BytesIO()
    Image.new("RGB", (w, h_), color).save(b, "JPEG")
    return b.getvalue()


@pytest.fixture(autouse=True)
def quiet():
    old = db.all("select id, daily_task_limit from agents")
    start = db.val("select now()")
    db.exec("update agents set daily_task_limit = 0")
    yield
    for r in old:
        db.exec("update agents set daily_task_limit = %s where id = %s", [r["daily_task_limit"], r["id"]])
    db.exec("update agent_runs set created_at = created_at - interval '2 days' where created_at >= %s", [start])
    db.exec("update social_refreshes set status = 'neuspelo' where status in ('na_cekanju', 'u_toku')")


@pytest.fixture
def user():
    return db.one("select id, role::text role, name from app_users where role = 'owner' limit 1")


@pytest.fixture
def api(owner):
    from app.security import make_token
    c = TestClient(app)
    c.headers["Authorization"] = f"Bearer {make_token(owner)}"
    return c


@pytest.fixture
def canva(monkeypatch):
    """Canva live, with every call recorded instead of sent."""
    calls = []
    real = h.is_live
    monkeypatch.setattr(h, "is_live", lambda k: True if k == "canva" else real(k))
    monkeypatch.setattr(h.canva_masters, "reserve", lambda *a, **k: True)

    def fill(did, texts, media, title, **k):
        calls.append(did)
        b = io.BytesIO()
        Image.new("RGB", (k["width"], k["height"]), (1, 2, 3)).save(b, "PNG")
        return [b.getvalue()] * k.get("pages", 1), "DNOVI0000001"
    monkeypatch.setattr(h.canva_ad, "fill_master", fill)
    return calls


def _article(state="social_prep", kind="article", extra=None):
    cat = db.val("select id from categories where slug = 'lepota'")
    aid = str(db.val("insert into articles(kind, title, category_id, state) values (%s, 'Zimska nega', %s, 'writing') returning id", [kind, cat]))
    db.exec("""insert into article_versions(article_id, version_no, author_kind, headline, intro, body_md, slug, seo_title, meta_description, sources, extra)
               values (%s, 0, 'agent', %s, 'Uvod.', 'Tekst o nezi.', %s, 'SEO', 'Meta', '[]', %s)""", [aid, "Zimska nega " + aid[:4], "nega-" + aid[:8], Jsonb(extra or {})])
    for st in ("qc_review", "visuals", "social_prep"):
        db.exec("update articles set state = %s where id = %s", [st, aid])
    return aid


def _photo(aid, alt, color, *, fmt="web_inline", origin="source_image", third=True, page="https://brend.example.com/press"):
    data = _jpg(color)
    path, sha = storage.save(f"assets/{aid}/{alt.replace(' ', '-')}.jpg", data)
    db.exec("""insert into visual_assets(article_id, format, width, height, storage_path, mime, origin, credit, alt_text, content_hash, is_primary, third_party,
               source_page_url) values (%s,%s,1800,1200,%s,'image/jpeg',%s,'Foto: Brend',%s,%s,%s,%s,%s)""",
            [aid, fmt, path, origin, alt, sha, fmt == "web_featured", third, page if third else None])
    return sha


def _publish(aid):
    """The article on the site, as after a real publication in test mode."""
    u = db.val("select id from app_users where role = 'owner' limit 1")
    db.exec("update articles set state = 'awaiting_approval' where id = %s and state <> 'awaiting_approval'", [aid])
    if not db.val("select 1 from visual_assets where article_id = %s and active and is_primary and format = 'web_featured'", [aid]):
        _photo(aid, "naslovna", (90, 90, 90), fmt="web_featured", origin="ai_generated", third=False)
    ids = [x["id"] for x in publishing.photos_needing_rights(aid)]
    publishing.approve_article(aid, {"id": u}, scheduled_for=datetime.now(timezone.utc) - timedelta(minutes=1), confirm_photo_ids=ids)
    publishing.process_due()
    assert db.val("select state::text from articles where id = %s", [aid]) == "published"


def _posts(where, val, state="awaiting_approval"):
    return {r["channel"]: r for r in db.all(f"select *, channel::text channel, state::text state from social_posts where {where} = %s and state = %s", [val, state])}


def _inputs(post):
    return db.all("""select a.*, a.render_report->'input' inp from unnest(%s::uuid[]) with ordinality u(id, ord) join visual_assets a on a.id = u.id
                     order by u.ord""", [post["asset_ids"]])


def _allow(aid, sha, user, platforms=ALL, **k):
    return social_photos.allow(social_photos.of_article(aid), sha, platforms, user, **{"evidence": "Mejl PR službe 20. 12.", "edit_allowed": True, **k})


def _refresh_now(rid):
    social_refresh.run_pending(limit=50)
    return db.one("select * from social_refreshes where id = %s", [rid])


# ------------------------------------------------------------------ permissions per photo and network
def test_brand_photo_needs_a_permission_for_exactly_that_network(user, canva):
    aid = _article()
    sha = _photo(aid, "krem", (200, 10, 10), fmt="web_featured")
    h.prepare_social(aid)
    first = _posts("article_id", aid)
    assert not any((x["inp"] or {}).get("photos") for p in first.values() for x in _inputs(p)) and not canva
    note = db.val("select meta->>'social_note' from articles where id = %s", [aid])
    assert "dozvola za Instagram" in note and "dozvola za TikTok" in note and "krem" in note
    with pytest.raises(publishing.ApprovalError, match="bez fotografije"):
        publishing.approve_social(str(first["facebook"]["id"]), user)

    _allow(aid, sha, user, ["instagram"])
    social_refresh.rebuild(user, article_id=aid)
    now = _posts("article_id", aid)
    ig, fb = _inputs(now["instagram_feed"])[0], _inputs(now["facebook"])[0]
    assert ig["inp"]["rights"] == [sha] and ig["third_party"] and "Brend" in ig["credit"]
    assert not fb["inp"]["photos"] and fb["render_report"]["photo_missing"]
    assert fb["inp"]["template"] == "ig_post"      # never a drawn stand-in picture
    assert now["instagram_feed"]["caption"].endswith("Foto: Brend")
    assert not canva and ig["origin"] == "template_render"      # Canva was not part of the permission
    publishing.approve_social(str(now["instagram_feed"]["id"]), user)
    publishing.approve_social(str(now["facebook"]["id"]), user, confirm_no_photo=True)


def test_permission_without_editing_is_not_enough_and_canva_only_when_allowed(user, canva):
    aid = _article()
    sha = _photo(aid, "krem", (201, 60, 10), fmt="web_featured")
    _allow(aid, sha, user, edit_allowed=False, canva_allowed=True)
    ok, no = social_photos.split(social_photos.of_article(aid), "instagram")
    assert not ok and "obradu" in no[0]["missing"]
    _allow(aid, sha, user, canva_allowed=True)
    h.prepare_social(aid)
    assert canva and _inputs(_posts("article_id", aid)["instagram_feed"])[0]["origin"] == "canva"


def test_posts_follow_the_article_cover_first_then_photos_in_text(user):
    aid = _article()
    cover = _photo(aid, "naslovna", (10, 100, 10), fmt="web_featured", origin="ai_generated", third=False)
    a = _photo(aid, "serum", (10, 10, 100), origin="ai_generated", third=False)
    b = _photo(aid, "krem", (100, 10, 100))
    _allow(aid, b, user)
    assert [x["sha"] for x in social_photos.of_article(aid)] == [cover, a, b]
    h.prepare_social(aid)
    posts = _posts("article_id", aid)
    path = {x["sha"]: x["path"] for x in social_photos.of_article(aid)}
    assert _inputs(posts["instagram_feed"])[0]["inp"]["photos"]["IMAGE"] == path[cover]
    assert _inputs(posts["instagram_carousel"])[0]["inp"]["photos"] == {"IMAGE": path[cover], "IMAGE2": path[a]}
    assert [x["inp"]["photos"].get("IMAGE") for x in _inputs(posts["tiktok"])] == [path[cover], path[a], None, path[b]]


def test_withdrawn_or_expired_permission_stops_the_post(user):
    aid = _article()
    sha = _photo(aid, "krem", (202, 110, 10), fmt="web_featured")
    _allow(aid, sha, user, valid_until=date.today() + timedelta(days=3))
    h.prepare_social(aid)
    posts = _posts("article_id", aid)
    with pytest.raises(publishing.ApprovalError, match="nema važeću dozvolu"):
        publishing.approve_social(str(posts["facebook"]["id"]), user, datetime.now(timezone.utc) + timedelta(days=10))
    publishing.approve_social(str(posts["facebook"]["id"]), user, datetime.now(timezone.utc) + timedelta(days=1))
    pid = db.val("select id from photo_permissions where content_hash = %s and platform = 'facebook' and revoked_at is null", [sha])
    assert social_photos.revoke(str(pid), user) == 1
    fb = db.one("select state::text state from social_posts where id = %s", [posts["facebook"]["id"]])
    assert fb["state"] == "rejected" and db.val("select state::text from publication_jobs where social_post_id = %s", [posts["facebook"]["id"]]) == "cancelled"
    assert db.val("select state::text from social_posts where id = %s", [posts["instagram_feed"]["id"]]) == "awaiting_approval"


def test_permission_is_checked_once_more_right_before_sending(user):
    aid = _article()
    sha = _photo(aid, "krem", (203, 160, 10), fmt="web_featured")
    _allow(aid, sha, user)
    h.prepare_social(aid)
    fb = str(_posts("article_id", aid)["facebook"]["id"])
    _publish(aid)
    publishing.approve_social(fb, user, datetime.now(timezone.utc) - timedelta(minutes=1))
    db.exec("update photo_permissions set valid_until = current_date - 1 where content_hash = %s", [sha])   # ran out meanwhile
    publishing.process_due()
    job = db.one("select state::text state, last_error from publication_jobs where social_post_id = %s", [fb])
    assert job["state"] == "failed" and "fotografija bez dozvole" in job["last_error"]


def test_rebuild_keeps_her_words_and_what_she_decided(user, monkeypatch):
    aid = _article()
    sha = _photo(aid, "krem", (20, 200, 10), fmt="web_featured")
    h.prepare_social(aid)
    posts = _posts("article_id", aid)
    publishing.edit_social(str(posts["instagram_feed"]["id"]), user, "Moj opis", ["moj"])
    publishing.reject_social(str(posts["tiktok"]["id"]), user)
    publishing.approve_social(str(posts["facebook"]["id"]), user, confirm_no_photo=True)
    _allow(aid, sha, user)
    monkeypatch.setattr(h, "run_agent", lambda *a, **k: pytest.fail("bez agenata"))
    social_refresh.rebuild(user, article_id=aid)
    social_refresh.rebuild(user, article_id=aid)
    now = _posts("article_id", aid)
    assert now["instagram_feed"]["caption"] == "Moj opis\n\nFoto: Brend" and now["instagram_feed"]["hashtags"] == ["moj"]
    assert "tiktok" not in now and "facebook" not in now
    assert db.val("select state::text from social_posts where id = %s", [posts["facebook"]["id"]]) == "approved"


def test_allowed_alternative_from_the_free_library_instead_of_an_empty_card(user, monkeypatch):
    aid = _article()
    _photo(aid, "krem", (120, 200, 10), fmt="web_featured")
    monkeypatch.setattr(h, "_research_enabled", lambda: True)
    monkeypatch.setattr(h, "_stocks", lambda: [("pixabay", "k")])
    monkeypatch.setattr(images, "stock_search", lambda *a: [
        {"kind": "image", "stock": "pixabay", "image_url": f"https://pixabay.com/f{i}.jpg", "preview_url": f"https://pixabay.com/p{i}.jpg",
         "page_url": f"https://pixabay.com/photos/zima-{i}/", "publisher": "Ana / Pixabay", "alt": "zima"} for i in (1, 2)])
    monkeypatch.setattr(images, "fetch_preview", lambda u: _jpg((5, 5, 5), 300, 200))
    monkeypatch.setattr(images, "download_image", lambda u: (_jpg((5, 5, int(u[-5]) * 40)), 1800, 1200))
    asked = []
    monkeypatch.setattr(h, "_pick", lambda slots, by_id, *a, **k: asked.append(slots) or {"mreze-1": "m1", "mreze-2": "m2"})
    h.prepare_social(aid)
    posts = _posts("article_id", aid)
    one = _inputs(posts["instagram_feed"])[0]
    assert "Pixabay" in one["credit"] and "fotografija atmosfere" in one["render_report"]["photo_note"] and "photo_missing" not in one["render_report"]
    assert "instagram_carousel" in posts and "Bez prepoznatljivog proizvoda" in asked[0][0]["want"]
    h.prepare_social(aid)
    assert len(asked) == 1      # the same headline never pays for a second look


# ------------------------------------------------------------------ „Osveži društvene mreže“
def _snapshot(aid):
    return (db.one("select title, state::text, current_version_id, updated_at, meta, design_spec from articles where id = %s", [aid]),
            db.all("select * from article_versions where article_id = %s", [aid]),
            db.all("select id, active, content_hash from visual_assets where article_id = %s and social_post_id is null order by id", [aid]),
            db.all("select * from publications where content_key = %s", [aid]), db.all("select * from approvals where article_id = %s and content_type = 'article'", [aid]))


def test_refresh_of_a_published_article_changes_nothing_on_it(user, api, monkeypatch):
    aid = _article()
    _photo(aid, "naslovna", (10, 120, 10), fmt="web_featured", origin="ai_generated", third=False)
    h.prepare_social(aid)
    old = _posts("article_id", aid)
    _publish(aid)
    publishing.approve_social(str(old["facebook"]["id"]), user, datetime.now(timezone.utc) - timedelta(minutes=1))
    publishing.process_due()
    publishing.approve_social(str(old["tiktok"]["id"]), user)
    gone_out = db.one("select * from social_posts where id = %s", [old["facebook"]["id"]])
    assert gone_out["state"] == "published"
    before = _snapshot(aid)
    monkeypatch.setattr(wordpress, "publish", lambda *a, **k: pytest.fail("sajt se ne menja"))

    est = api.get(f"/api/social-refresh/estimate?article_id={aid}").json()
    assert est["max_eur"] >= 0 and est["last"] is None
    rid = api.post("/api/social-refresh", json={"article_id": aid, "comment": "praznično"}).json()["refresh_id"]
    again = api.post("/api/social-refresh", json={"article_id": aid})
    assert again.status_code == 409 and "već u toku" in again.json()["detail"]
    r = _refresh_now(rid)
    assert r["status"] == "gotovo" and r["topicality"].startswith("Tema je i dalje aktuelna")
    assert _snapshot(aid) == before
    new = _posts("refresh_id", rid)
    assert {"instagram_feed", "instagram_story", "facebook", "tiktok"} <= set(new)
    assert new["facebook"]["link_url"] == db.val("select external_url from publications where content_key = %s", [aid])
    assert db.one("select * from social_posts where id = %s", [old["facebook"]["id"]]) == gone_out
    assert db.val("select state::text from social_posts where id = %s", [old["tiktok"]["id"]]) == "approved" and "zakazane objave nisu menjane" in r["note"]
    assert db.val("select state::text from social_posts where id = %s", [old["instagram_feed"]["id"]]) == "rejected"   # an earlier draft, kept as history
    task = db.val("select input->'task'->'osvezavanje' from agent_runs where id = %s", [r["run_id"]])
    assert task["primedba_urednice"] == "praznično" and task["ranije_objave"]
    assert any(x["id"] == rid for x in api.get("/api/social-refresh").json())
    publishing.approve_social(str(new["facebook"]["id"]), user, datetime.now(timezone.utc) - timedelta(minutes=1))
    publishing.process_due()
    assert db.val("select state::text from social_posts where id = %s", [new["facebook"]["id"]]) == "published"
    assert _snapshot(aid) == before


def test_refresh_refuses_unpublished_texts_and_past_horoscopes(user):
    aid = _article()
    with pytest.raises(publishing.ApprovalError, match="objavljene"):
        social_refresh.request(user, aid)
    assert social_refresh._horoscope_over({"period": "weekly", "date": "2026-01-05"})
    assert not social_refresh._horoscope_over({"period": "monthly", "date": (date.today() + timedelta(days=1)).isoformat()})


def test_failed_refresh_keeps_earlier_drafts_and_stops_after_three(user, monkeypatch):
    aid = _article()
    h.prepare_social(aid)
    _publish(aid)
    old = _posts("article_id", aid)
    rid = social_refresh.request(user, aid)["refresh_id"]
    real, n = h._render_asset, []

    def broken(*a, **k):
        n.append(1)
        if len(n) % 2 == 0:
            raise RuntimeError("crtač ne radi")
        return real(*a, **k)
    monkeypatch.setattr(h, "_render_asset", broken)
    for _ in range(4):
        r = _refresh_now(rid)
    assert r["status"] == "neuspelo" and r["attempts"] == 3 and "crtač" in r["error"]
    assert set(_posts("article_id", aid)) == set(old) and {x["id"] for x in _posts("article_id", aid).values()} == {x["id"] for x in old.values()}
    assert db.val("select count(*) from agent_runs where input->'task'->'osvezavanje'->>'id' = %s", [rid]) == 1   # paid once
    social_refresh.request(user, aid)   # and she may try again


WP = {"id": 7001, "link": "https://cliche.rs/muski-kaput/", "date": "2025-11-02T10:00:00", "title": {"rendered": "Muški kaput &#8211; vodič"},
      "excerpt": {"rendered": "<p>Kako izabrati.</p>"},
      "content": {"rendered": """<p>Prvi pasus.</p><script>x()</script><h2>Kroj</h2><p>Drugi.</p>
        <img src="https://cliche.rs/wp-content/uploads/b-300x200.jpg" srcset="https://cliche.rs/wp-content/uploads/b.jpg 1800w" alt="Kaput">
        <img src="https://tudji.example.com/c.jpg" alt="tuđa">"""},
      "_embedded": {"wp:featuredmedia": [{"media_type": "image", "source_url": "https://cliche.rs/wp-content/uploads/a.jpg", "alt_text": "Naslovna"}]}}


@pytest.fixture
def archive_post(monkeypatch):
    calls = []

    class R:
        status_code = 200

        def json(self):
            return WP

    class C:
        def __init__(self, *a, **k): ...
        def __enter__(self): return self
        def __exit__(self, *a): ...
        def get(self, url, **k):
            calls.append(url)
            return R()
    monkeypatch.setattr(wordpress.httpx, "Client", C)     # only GET exists here: anything else would fail
    real = wordpress.integration
    monkeypatch.setattr(wordpress, "integration", lambda k: {**real(k), "mode": "live"} if k == "wp_archive" else real(k))
    monkeypatch.setattr(images, "download_image", lambda u: (_jpg((60, 60, 160) if u.endswith("a.jpg") else (160, 60, 60)), 1800, 1200))
    db.exec("delete from social_posts where refresh_id in (select id from social_refreshes where wp_post_id = 7001) and state = 'draft'")
    db.exec("""insert into wp_archive(wp_post_id, title, slug, url, categories, published_at)
               values (7001, 'Muški kaput – vodič', 'muski-kaput', 'https://cliche.rs/muski-kaput/', '{Moda}', '2025-11-02') on conflict (wp_post_id) do nothing""")
    yield calls
    db.exec("delete from wp_archive where wp_post_id = 7001")


def test_older_post_from_the_archive_gets_new_posts_without_republishing(user, api, archive_post):
    assert [x["wp_post_id"] for x in api.get("/api/social-refresh/archive?q=kaput").json()][:1] == [7001]
    articles = db.val("select count(*) from articles")
    rid = api.post("/api/social-refresh", json={"wp_post_id": 7001}).json()["refresh_id"]
    r = _refresh_now(rid)
    assert r["status"] == "gotovo", r["error"]
    assert archive_post == ["https://cliche.rs/wp-json/wp/v2/posts/7001"] and db.val("select count(*) from articles") == articles
    assert r["source"]["title"] == "Muški kaput – vodič" and "x()" not in r["source"]["text"] and "Drugi." in r["source"]["text"]
    assert [p["url"].rsplit("/", 1)[1] for p in r["source"]["photos"]] == ["a.jpg", "b.jpg"]      # never another site's photo
    posts = _posts("refresh_id", rid)
    assert posts["facebook"]["article_id"] is None and posts["facebook"]["link_url"] == WP["link"]
    assert all(x["render_report"]["photo_missing"] for x in _inputs(posts["facebook"]))           # unknown origin: nothing without her word
    listed = [x for x in api.get("/api/social?state=awaiting_approval").json() if x["refresh_id"] == rid]
    assert listed and listed[0]["article_title"] == "Muški kaput – vodič"
    assert api.get("/api/overview").status_code == 200

    shown = api.get(f"/api/social-photos?refresh_id={rid}").json()
    assert [x["networks"]["instagram"]["allowed"] for x in shown] == [False, False]
    for x in shown:
        ok = api.post("/api/social-photos/permission", json={"refresh_id": rid, "photo": x["hash"], "platforms": ALL, "evidence": "Moja fotografija",
                                                             "edit_allowed": True, "canva_allowed": True})
        assert ok.status_code == 200, ok.text
    assert api.post("/api/social-photos/rebuild", json={"refresh_id": rid}).status_code == 200
    posts = _posts("refresh_id", rid)
    assert "instagram_carousel" in posts and _inputs(posts["facebook"])[0]["inp"]["photos"]
    one = api.post(f"/api/visual-assets/{posts['instagram_feed']['asset_ids'][0]}/regenerate", json={"title": "Kraći naslov"})
    assert one.status_code == 200, one.text
    fb = str(posts["facebook"]["id"])
    publishing.approve_social(fb, user, datetime.now(timezone.utc) - timedelta(minutes=1))
    publishing.process_due()
    assert db.val("select state::text from social_posts where id = %s", [fb]) == "published"


def test_permission_needs_evidence_and_a_photo_of_that_text(api, user):
    aid = _article()
    sha = _photo(aid, "krem", (240, 240, 10), fmt="web_featured")
    body = {"article_id": aid, "photo": sha, "platforms": ["instagram"], "edit_allowed": True}
    assert api.post("/api/social-photos/permission", json={**body, "evidence": "da"}).status_code == 409
    assert api.post("/api/social-photos/permission", json={**body, "evidence": "Mejl PR-a", "photo": "0" * 64}).status_code == 404
    assert api.post("/api/social-photos/permission", json={**body, "evidence": "Mejl PR-a", "platforms": ["x"]}).status_code == 409
    assert api.post("/api/social-photos/permission", json={**body, "evidence": "Mejl PR-a"}).status_code == 200
    assert api.post("/api/social-photos/rebuild", json={"article_id": aid}).status_code == 409   # still being made


def test_product_text_never_gets_a_stand_in(user, monkeypatch):
    aid = _article(extra={"products": [{"brand": "Brendić", "name": "Krem Alfa", "url": "https://brendic.example.com/alfa"}]})
    _photo(aid, "krem alfa", (90, 200, 90), fmt="web_featured")
    monkeypatch.setattr(h, "_research_enabled", lambda: True)
    monkeypatch.setattr(h, "_stocks", lambda: [("pixabay", "k")])
    monkeypatch.setattr(images, "stock_search", lambda *a: pytest.fail("bez zamene za proizvod"))
    h.prepare_social(aid)
    assert _inputs(_posts("article_id", aid)["facebook"])[0]["render_report"]["photo_missing"]
