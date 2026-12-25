"""Independent review of PR 47 (2026-12-25): her own words in a horoscope, the pictures of another theme, the cover she
chose on the networks, posts made before permissions, and the smaller findings."""
import io
from datetime import date

import pytest
from PIL import Image
from psycopg.types.json import Jsonb

from app import db
from app.agents import handlers as h, runtime
from app.services import photo_review, pipeline, publishing, social_photos, social_refresh, storage
from test_revision import _meta, _run, _state, _version
from test_social_refresh import _allow, _article, _inputs, _jpg, _photo, _posts, _publish, _refresh_now, canva, quiet, user  # noqa: F401


@pytest.fixture(autouse=True)
def runs_not_counted():
    """These many simulated runs neither meet nor use up the day's task limits."""
    start = db.val("select now()")
    old = db.all("select id, daily_task_limit from agents")
    db.exec("update agents set daily_task_limit = 0")
    yield
    for r in old:
        db.exec("update agents set daily_task_limit = %s where id = %s", [r["daily_task_limit"], r["id"]])
    db.exec("update agent_runs set created_at = created_at - interval '2 days' where created_at >= %s", [start])


def _candidate(aid, color=(200, 10, 10), stock=None):
    p, _ = storage.save(f"assets/{aid}/kandidat.jpg", _jpg(color))
    return str(db.val("""insert into photo_candidates(article_id, product, image_url, page_url, publisher, credit, license, full_path,
                         width, height, identity, stock) values (%s,'Restoran X',%s,%s,'X','Foto: X','l',%s,1800,1200,'tacan',%s) returning id""",
                      [aid, "https://x.example.com/a.jpg", "https://pixabay.com/photos/a-1/" if stock else "https://x.example.com/", p, stock]))


def _red(data):
    r, g, b = Image.open(io.BytesIO(data)).convert("RGB").getpixel((50, 50))
    return r > 180 and g < 40 and b < 40


def _agent(monkeypatch, change, seen=None):
    real = h.run_agent

    def run(key, **kw):
        r = real(key, **kw)
        if key != "horoscope":
            return r
        if seen is not None:
            seen.update(kw["task"]["revision"])
        return runtime.RunResult(r.run_id, change(r.output), r.simulated, 0, r.provider, r.model)
    monkeypatch.setattr(h, "run_agent", run)


def _horoscope(day, period="weekly"):
    aid = h.produce_horoscope(period, day, force=True)["article_id"]
    _run(aid)
    return aid


@pytest.mark.parametrize("period,day", [("weekly", date(2027, 3, 1)), ("monthly", date(2027, 3, 1))])
def test_her_own_words_in_a_horoscope_survive_a_revision(owner, monkeypatch, period, day):
    aid = _horoscope(day, period)
    v = _version(aid)
    bik = v["extra"]["signs"]["bik"]["general"]
    body = v["body_md"].replace(bik, "Bik je MOJA rečenica.") + "\n\nMOJ kraj."
    publishing.edit_article(aid, owner, {"body_md": body})
    publishing.request_revision(aid, owner, "Ovan je dosadan.")
    seen = {}
    _agent(monkeypatch, lambda o: {**o, "changed_parts": ["ovan"], "signs": {k: {**s, "general": "NOVO " + k} for k, s in o["signs"].items()}}, seen)
    h.revise_horoscope(aid)
    new = _version(aid)
    assert "NOVO ovan" in new["body_md"] and "NOVO bik" not in new["body_md"]
    assert "MOJA rečenica" in new["body_md"] and "MOJ kraj." in new["body_md"]
    # every word outside the changed sign is the same
    ovan = v["extra"]["signs"]["ovan"]["general"]
    assert new["body_md"] == body.replace(ovan, "NOVO ovan", 1)
    # the agent saw her text, and the cards made from the recorded signs carry it too
    assert "MOJA rečenica" in seen["previous"]["body_md"] and seen["previous"]["signs"]["bik"]["general"] == "Bik je MOJA rečenica."
    assert new["extra"]["signs"]["bik"]["general"] == "Bik je MOJA rečenica."


def test_text_as_written_is_read_back_exactly(owner):
    names = {s["key"]: s["name_sr"] for s in db.all("select key, name_sr from zodiac_signs")}
    for period in ("weekly", "monthly"):
        v = _version(h.produce_horoscope(period, date(2027, 4, 5), force=True)["article_id"])
        assert h._signs_as_written(v["extra"], v["body_md"], names, period == "weekly") == v["extra"]["signs"]
        assert h._revised_body(v["body_md"], v["extra"], v["extra"], set(), names, period == "weekly") == (v["body_md"], [])


def test_a_removed_sign_is_not_put_back(owner, monkeypatch):
    aid = _horoscope(date(2027, 3, 8))
    v = _version(aid)
    publishing.edit_article(aid, owner, {"body_md": v["body_md"].replace("### Ovan\n", "### Moj ovan\n")})
    publishing.request_revision(aid, owner, "Ovan je dosadan.")
    h.revise_horoscope(aid)
    assert "### Moj ovan" in _version(aid)["body_md"] and "Ovan" in _meta(aid)["stuck_reason"]


def _ski(o):
    return {**o, "theme": {"title": "Skijanje", "format": "spotlight", "site_topic": ""},
            "visuals": [{**x, "image_prompt": "SKI " + x["image_prompt"], "caption": "Ski"} for x in o["visuals"]],
            "changed_parts": ["theme", "spotlight"]}


def _pictures(aid):
    return {str(x["id"]) for x in db.all("""select id from visual_assets where article_id = %s and active and social_post_id is null""", [aid])}


def test_another_theme_gets_other_pictures(owner, monkeypatch):
    aid = _horoscope(date(2027, 3, 15))
    before = _pictures(aid)
    publishing.request_revision(aid, owner, "Promeni temu u skijanje.")
    _agent(monkeypatch, _ski)
    _run(aid)
    v = _version(aid)
    assert _state(aid) == "awaiting_approval" and len(before) == len(_pictures(aid)) and not before & _pictures(aid)
    assert "## Skijanje\n" in v["body_md"] and "Novo upoznavanje" not in v["body_md"] and v["body_md"].count("**Skijanje:**") == 12
    assert "visuals_stale" not in _meta(aid)


def test_her_cover_stays_when_the_theme_changes(owner, monkeypatch):
    aid = _horoscope(date(2027, 3, 22))
    cover = photo_review.use(aid, _candidate(aid, stock="pixabay"), owner, place="naslovna")["asset_id"]
    db.exec("update articles set state = 'awaiting_approval' where id = %s and state <> 'awaiting_approval'", [aid])
    publishing.request_revision(aid, owner, "Promeni temu u skijanje.")
    _agent(monkeypatch, _ski)
    _run(aid)
    covers = db.all("select id from visual_assets where article_id = %s and active and format = 'web_featured'", [aid])
    assert [str(x["id"]) for x in covers] == [cover] and _red(h.social_photo(aid)[0])


def test_text_only_revision_says_that_the_pictures_are_of_the_old_theme(owner, monkeypatch):
    aid = _horoscope(date(2027, 3, 29))
    before = _pictures(aid)
    publishing.request_revision(aid, owner, "Promeni temu u skijanje.", "text")
    _agent(monkeypatch, _ski)
    _run(aid)
    assert _pictures(aid) == before and "prethodne teme" in _meta(aid)["social_note"]


def test_remark_that_changed_nothing_is_said(owner, monkeypatch):
    aid = _horoscope(date(2027, 4, 12))
    v1 = _version(aid)
    publishing.request_revision(aid, owner, "Skrati sve.")
    _agent(monkeypatch, lambda o: {**o, "changed_parts": []})
    _run(aid)
    v2 = _version(aid)
    assert v1["body_md"] == v2["body_md"] and "nije promenjen" in _meta(aid)["stuck_reason"] and "ništa" in v2["change_note"]


@pytest.mark.parametrize("stock", [None, "pixabay"])
def test_the_cover_she_chose_goes_to_the_networks(user, stock):
    aid = _article("social_prep")
    _photo(aid, "stara", (1, 200, 1), fmt="web_featured", origin="ai_generated", third=False)
    h.save_social_photo(aid, _jpg((1, 200, 1)), "nina")
    db.exec("update articles set state = 'awaiting_approval' where id = %s", [aid])
    photo_review.use(aid, _candidate(aid, stock=stock), user, place="naslovna")
    assert "social_note" not in _meta(aid)   # no posts yet: nothing to make again
    first = social_photos.of_article(aid)[0]
    assert (first["where"], first["kind"], first["page_url"].split("/")[2]) == \
        ("naslovna", "stock" if stock else "third", "pixabay.com" if stock else "x.example.com")
    if not stock:   # the permission can be recorded, and until then the earlier photo does not stand in
        assert not social_photos.split(social_photos.of_article(aid), "instagram")[0]
        assert _allow(aid, first["sha"], user) > 0
    db.exec("update articles set state = 'social_prep' where id = %s", [aid])
    h.prepare_social(aid)
    data = storage.read(_inputs(_posts("article_id", aid)["instagram_feed"])[0]["inp"]["photos"]["IMAGE"])
    assert _red(data)


def test_a_replaced_cover_retires_the_earlier_social_photo(user):
    aid = _article()
    h.save_social_photo(aid, _jpg((1, 200, 1)), "nina")
    h.ready_cover(aid, _jpg((9, 9, 9), 1920, 1080), [{"brand": "Vichy", "product": "Minéral 89", "page_url": "https://www.vichy.rs/mineral-89"}],
                  "složeno od fotografije proizvoda")
    assert h.social_photo(aid) is None
    assert [x["kind"] for x in social_photos.of_article(aid)] == ["third"]


def test_library_photo_is_never_signed_as_cliche(user):
    aid = _article()
    h.save_social_photo(aid, _jpg((3, 3, 3)), "pixabay")
    x = social_photos.of_article(aid)[0]
    assert (x["kind"], x["credit"]) == ("stock", "Pixabay")


def test_post_made_before_permissions_needs_one(user):
    """Posts the button of PR 46 already made carry a brand's photo without saying whose permission it needs."""
    aid = _article()
    _photo(aid, "Naslovna brenda", (9, 9, 200), fmt="web_featured")
    h.prepare_social(aid)
    _publish(aid)
    sp = _posts("article_id", aid)["instagram_feed"]

    def old_asset(page):
        va = db.val("""insert into visual_assets(article_id, social_post_id, format, width, height, storage_path, mime, origin, credit, alt_text,
                       content_hash, third_party, source_page_url, render_report)
                       values (%s,%s,'ig_post',1080,1350,'x.png','image/png','canva','Foto: Brend','t','h',true,%s,%s) returning id""",
                    [aid, sp["id"], page, Jsonb({"input": {"template": "ig_post", "content": {}, "photos": {"IMAGE": "x"}, "local": False}})])
        return {"channel": "instagram_feed", "asset_ids": [str(va)]}
    assert "nije zabeležena" in social_photos.blocked_now(old_asset("https://brend.example.com/press"))[0]
    assert social_photos.blocked_now(old_asset("https://pixabay.com/photos/a-1/")) == []


@pytest.mark.parametrize("network", ["instagram", "tiktok"])
def test_revoked_permission_takes_the_reel_cover_of_a_refresh(user, network):
    aid = _article()
    sha = _photo(aid, "Brend", (5, 60, 5), fmt="web_featured")
    _publish(aid)
    _allow(aid, sha, user)
    rid = social_refresh.request(user, aid)["refresh_id"]
    assert ((_refresh_now(rid)["source"] or {}).get("extras") or {}).get("reel_cover")
    pid = db.val("select id from photo_permissions where content_hash = %s and platform = %s and revoked_at is null", [sha, network])
    social_photos.revoke(str(pid), user)
    assert not next(y for y in social_refresh.recent() if str(y["id"]) == rid)["reel_cover_url"]


def test_repeated_refresh_never_pays_teodora_twice(user, monkeypatch):
    aid = _article()
    h.prepare_social(aid)
    _publish(aid)
    rid = social_refresh.request(user, aid)["refresh_id"]
    real = h._render_asset
    monkeypatch.setattr(h, "_render_asset", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    _refresh_now(rid)
    db.exec("update social_posts set caption = 'Nov opis' where id = %s", [_posts("article_id", aid)["facebook"]["id"]])
    monkeypatch.setattr(h, "_render_asset", real)
    assert _refresh_now(rid)["status"] == "gotovo"
    assert db.val("select count(*) from agent_runs where input->'task'->'osvezavanje'->>'id' = %s", [rid]) == 1


@pytest.mark.parametrize("state", ["qc_review", "visuals", "social_prep"])
def test_revision_waits_until_the_running_step_is_over(user, state):
    aid = _article("qc_review") if state == "qc_review" else _article()
    if _state(aid) != state:
        db.exec("alter table articles disable trigger user")
        db.exec("update articles set state = %s where id = %s", [state, aid])
        db.exec("alter table articles enable trigger user")
    with pipeline.production_lock() as ok:   # a step is running
        assert ok
        with pytest.raises(publishing.ApprovalError, match="upravo radi"):
            publishing.request_revision(aid, user, "Primedba")
        assert _state(aid) == state and not _meta(aid).get("revision")
    publishing.request_revision(aid, user, "Primedba")   # between the steps she may
    assert _state(aid) == "revision"


def test_archive_reads_every_page(monkeypatch):
    from app.adapters import wordpress
    pages = []

    class R:
        status_code = 200

        def __init__(self, rows): self.rows = rows
        def json(self): return self.rows

    class C:
        def __init__(self, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False

        def get(self, url, params=None):
            if url.endswith("/categories"):
                return R([])
            pages.append(params["page"])
            return R([{"id": 0}] * (100 if params["page"] < 7 else 40))
    monkeypatch.setattr(wordpress, "integration", lambda k: {"mode": "live", "config": {}})
    monkeypatch.setattr(wordpress.httpx, "Client", C)
    monkeypatch.setattr(wordpress, "md_strip", lambda x: "x")
    monkeypatch.setattr(wordpress.db, "exec", lambda *a, **k: 1)
    monkeypatch.setattr(R, "json", lambda self: [{"id": 0, "title": {"rendered": ""}, "slug": "", "link": "", "categories": [],
                                                  "excerpt": {"rendered": ""}, "date": None}] * len(self.rows))
    assert wordpress.import_archive()["imported"] == 640 and pages == list(range(1, 8))


def test_new_visuals_of_pr_48_to_50_follow_the_permission_of_each_network(user, canva, monkeypatch):
    aid = _article()
    a, b = _photo(aid, "Naslovna", (5, 60, 5), fmt="web_featured"), _photo(aid, "Sala", (90, 6, 6))
    _allow(aid, a, user, ["instagram", "facebook"], canva_allowed=True)
    _allow(aid, b, user, ["tiktok"], canva_allowed=True)
    h.prepare_social(aid)
    posts = _posts("article_id", aid)
    assert _inputs(posts["facebook"])[0]["inp"]["rights"] == [a] and _inputs(posts["facebook"])[0]["inp"]["template"] == "ig_post"
    assert [x["inp"]["rights"] for x in _inputs(posts["tiktok"])] == [[b]]
    # „Osveži po novom Canva šablonu“ for Facebook and TikTok uses the same rule
    for channel, sha in (("facebook", a), ("tiktok", b)):
        ids = h.refresh_social_visuals(str(posts[channel]["id"]), user_id=user["id"])["asset_ids"]
        assert [db.val("select render_report->'input'->'rights' from visual_assets where id = %s", [i]) for i in ids] == [[sha]]
    for p in db.all("select id from photo_permissions where content_hash = %s and revoked_at is null", [b]):
        social_photos.revoke(str(p["id"]), user)
    monkeypatch.setattr(h, "_teodora_simulated", lambda: False)   # as in production: no black text cards
    h.prepare_social(aid)
    tiktok = _posts("article_id", aid)["tiktok"]
    assert tiktok["asset_ids"] == []
    with pytest.raises(publishing.ApprovalError, match="nema nijednu sliku"):
        publishing.approve_social(str(tiktok["id"]), user, confirm_no_photo=True)


def test_every_tiktok_card_carries_its_own_photo_and_the_carousel_quotes_the_article(user):
    aid = _article()
    for i, c in enumerate([(5, 60, 5), (90, 6, 6), (6, 6, 90)]):
        _photo(aid, f"F{i}", c, fmt="web_inline" if i else "web_featured", origin="ai_generated", third=False)
    h.prepare_social(aid)
    posts = _posts("article_id", aid)
    cards = [x["inp"] for x in _inputs(posts["tiktok"])]
    assert [x["content"]["photo_only"] for x in cards] == [False, True, True] and len({x["photos"]["IMAGE"] for x in cards}) == 3
    assert posts["instagram_carousel"]["slides"][1] == {"title": "", "text": "Uvod."}
    headline = _version(aid)["headline"]
    assert all(x["inp"]["content"]["title"] == headline for ch in ("instagram_feed", "instagram_story", "facebook") for x in _inputs(posts[ch]))
